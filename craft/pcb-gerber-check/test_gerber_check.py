"""Tests for pcb-gerber-check: parsers, file classification, every gate, netlist comparison, and CLI exit codes.

Every pack is synthetic and built in a temp directory; nothing here reads another repository.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from shapely.geometry import Point

from excellon_parse import parse_drill_format, parse_excellon
from gerber_check import check_gerbers, classify_file
from gerber_parse import CHORD_TOL_MM, parse_gerber

HDR = "%FSLAX46Y46*%\n%MOMM*%\n%LPD*%\nG01*\nG75*\n"
SQUARE_REGION = "G36*\nX0Y0D02*\nX10000000Y0D01*\nX10000000Y10000000D01*\nX0Y10000000D01*\nX0Y0D01*\nG37*\n"
KICAD_ROUNDRECT = (
    "%AMRoundRect*\n0 Rectangle with rounded corners*\n0 $1 Rounding radius*\n"
    "4,1,4,$2,$3,$4,$5,$6,$7,$8,$9,$2,$3,0*\n"
    "1,1,$1+$1,$2,$3*\n1,1,$1+$1,$4,$5*\n1,1,$1+$1,$6,$7*\n1,1,$1+$1,$8,$9*\n"
    "20,1,$1+$1,$2,$3,$4,$5,0*\n20,1,$1+$1,$4,$5,$6,$7,0*\n20,1,$1+$1,$6,$7,$8,$9,0*\n20,1,$1+$1,$8,$9,$2,$3,0*%\n"
)


def mm(v: float) -> str:
    """Format a mm coordinate as an RS-274X 4.6 integer."""
    return str(int(round(v * 1_000_000)))


def gbr(body: str, header: str = HDR, end: str = "M02*\n") -> str:
    return header + body + end


def geom(body: str, **kw):
    res = parse_gerber(gbr(body, **kw))
    assert res["unsupported"] == [], res["unsupported"]
    return res["geom"]


def issues(text: str) -> list[str]:
    return [u["reason"] for u in parse_gerber(text)["unsupported"]]


class TestGerberFormats(unittest.TestCase):
    def test_zero_suppression_and_units(self) -> None:
        r = 0.508  # 0.04 in circle
        cases = {
            "leading zeros omitted, inch 2.4": "%FSLAX24Y24*%\n%MOIN*%\n%LPD*%\n%ADD10C,0.0400*%\nD10*\nX10000Y5000D03*\nM02*\n",
            "trailing zeros omitted, inch 2.4": "%FSTAX24Y24*%\n%MOIN*%\n%LPD*%\n%ADD10C,0.0400*%\nD10*\nX01Y005D03*\nM02*\n",
            "mm 2.6": "%FSLAX26Y26*%\n%MOMM*%\n%LPD*%\n%ADD10C,1.016*%\nD10*\nX25400000Y12700000D03*\nM02*\n",
            "mm 3.5": "%FSLAX35Y35*%\n%MOMM*%\n%LPD*%\n%ADD10C,1.016*%\nD10*\nX2540000Y1270000D03*\nM02*\n",
            "G70 inch": "%FSLAX24Y24*%\nG70*\n%LPD*%\n%ADD10C,0.0400*%\nD10*\nX10000Y5000D03*\nM02*\n",
        }
        for name, text in cases.items():
            with self.subTest(name):
                res = parse_gerber(text)
                self.assertEqual(res["unsupported"], [])
                b = res["geom"].bounds
                for got, want in zip(b, (25.4 - r, 12.7 - r, 25.4 + r, 12.7 + r)):
                    self.assertAlmostEqual(got, want, places=3)

    def test_negative_and_incremental_coordinates(self) -> None:
        g = geom("%ADD10C,1.0*%\nD10*\nX-25400000Y-12700000D03*\n")
        self.assertAlmostEqual(g.centroid.x, -25.4, places=4)
        self.assertAlmostEqual(g.centroid.y, -12.7, places=4)
        g = geom("%ADD10C,1.0*%\nG91*\nD10*\nX5000000Y5000000D03*\nX5000000Y0D03*\n")
        self.assertEqual(tuple(round(v, 3) for v in g.bounds), (4.5, 4.5, 10.5, 5.5))


class TestGerberArcs(unittest.TestCase):
    QUARTER = (math.pi / 2 * 10) * 0.2 + math.pi * 0.01

    def test_arc_direction(self) -> None:
        ccw = geom("%ADD10C,0.2*%\nD10*\nX10000000Y0D02*\nG03X0Y10000000I-10000000J0D01*\n")
        self.assertAlmostEqual(ccw.area, self.QUARTER, delta=0.002)
        self.assertTrue(ccw.covers(Point(7.071, 7.071)))
        self.assertFalse(ccw.covers(Point(-7.071, -7.071)))
        cw_long = geom("%ADD10C,0.2*%\nD10*\nX10000000Y0D02*\nG02X0Y10000000I-10000000J0D01*\n")
        self.assertTrue(cw_long.covers(Point(-7.071, -7.071)))
        self.assertFalse(cw_long.covers(Point(7.071, 7.071)))
        self.assertAlmostEqual(cw_long.area, 3 * self.QUARTER, delta=0.07)

    def test_full_circle_single_quadrant_and_single_digit_codes(self) -> None:
        full = geom("%ADD10C,0.2*%\nD10*\nX10000000Y0D02*\nG02X10000000Y0I-10000000J0D01*\n")
        self.assertAlmostEqual(full.area, 2 * math.pi * 10 * 0.2, delta=0.01)
        g74 = geom("%ADD10C,0.2*%\nD10*\nX10000000Y0D02*\nG03X0Y10000000I10000000J0D01*\n", header=HDR.replace("G75*", "G74*"))
        self.assertAlmostEqual(g74.area, self.QUARTER, delta=0.002)
        short = geom("%ADD10C,0.2*%\nD10*\nX10000000Y0D2*\nG3X0Y10000000I-10000000J0D1*\n")
        self.assertAlmostEqual(short.area, self.QUARTER, delta=0.002)
        self.assertTrue(short.covers(Point(7.071, 7.071)))

    def test_chords_follow_radius_within_tolerance(self) -> None:
        for radius in (3.0, 20.0, 40.0):
            with self.subTest(radius=radius):
                g = geom(f"%ADD10C,0.2*%\nD10*\nX{mm(radius)}Y0D02*\nG03X0Y{mm(radius)}I-{mm(radius)}J0D01*\n")
                for deg in (1.3, 5.0, 44.0, 88.7):
                    a = math.radians(deg)
                    outer, inner = radius + 0.1, radius - 0.1
                    slack = 2 * CHORD_TOL_MM + 1e-4
                    self.assertTrue(g.covers(Point((outer - slack) * math.cos(a), (outer - slack) * math.sin(a))))
                    self.assertFalse(g.covers(Point((outer + slack) * math.cos(a), (outer + slack) * math.sin(a))))
                    self.assertFalse(g.covers(Point((inner - slack) * math.cos(a), (inner - slack) * math.sin(a))))

    def test_bad_arcs_are_reported(self) -> None:
        self.assertIn("zero radius", " ".join(issues(gbr("%ADD10C,0.2*%\nD10*\nX0Y0D02*\nG03X5000000Y0D01*\n"))))
        self.assertIn("off the circle", " ".join(issues(gbr("%ADD10C,0.2*%\nD10*\nX10000000Y0D02*\nG03X0Y12000000I-10000000J0D01*\n"))))
        self.assertIn("linear move", " ".join(issues(gbr("%ADD10C,0.2*%\nD10*\nX0Y0D02*\nX5000000Y0I100J0D01*\n"))))


class TestGerberRegions(unittest.TestCase):
    def test_simple_region_and_cut_in_hole(self) -> None:
        self.assertAlmostEqual(geom(SQUARE_REGION).area, 100.0, places=6)
        cut_in = (
            "G36*\nX0Y0D02*\nX10000000Y0D01*\nX10000000Y10000000D01*\nX0Y10000000D01*\nX0Y5000000D01*\nX4000000Y5000000D01*\n"
            "X4000000Y6000000D01*\nX6000000Y6000000D01*\nX6000000Y4000000D01*\nX4000000Y4000000D01*\nX4000000Y5000000D01*\n"
            "X0Y5000000D01*\nX0Y0D01*\nG37*\n"
        )
        g = geom(cut_in)
        self.assertAlmostEqual(g.area, 96.0, places=6)
        self.assertFalse(g.covers(Point(5, 5)))
        self.assertTrue(g.covers(Point(2, 5.2)))

    def test_arc_region_and_multiple_contours(self) -> None:
        disc = geom("G36*\nX5000000Y0D02*\nG03X5000000Y0I-5000000J0D01*\nG37*\n")
        self.assertAlmostEqual(disc.area, math.pi * 25, delta=0.02)
        two = geom("G36*\nX0Y0D02*\nX1000000Y0D01*\nX1000000Y1000000D01*\nX0Y1000000D01*\nX0Y0D01*\nX5000000Y0D02*\nX6000000Y0D01*\nX6000000Y1000000D01*\nX5000000Y1000000D01*\nX5000000Y0D01*\nG37*\n")
        self.assertAlmostEqual(two.area, 2.0, places=6)

    def test_broken_regions_are_reported(self) -> None:
        open_contour = "G36*\nX0Y0D02*\nX10000000Y0D01*\nX10000000Y10000000D01*\nX0Y10000000D01*\nG37*\n"
        self.assertIn("not closed", " ".join(issues(gbr(open_contour))))
        bow_tie = "G36*\nX0Y0D02*\nX10000000Y10000000D01*\nX10000000Y0D01*\nX0Y10000000D01*\nX0Y0D01*\nG37*\n"
        self.assertIn("self-intersecting", " ".join(issues(gbr(bow_tie))))
        self.assertIn("never closed", " ".join(issues(gbr("G36*\nX0Y0D02*\nX10000000Y0D01*\nX10000000Y10000000D01*\nX0Y0D01*\n"))))
        self.assertIn("flash inside a region", " ".join(issues(gbr("%ADD10C,1.0*%\nD10*\nG36*\nX0Y0D02*\nX5000000Y0D03*\nG37*\n"))))


class TestGerberPolarityAndRepeat(unittest.TestCase):
    def test_clear_polarity_cuts_earlier_dark_only(self) -> None:
        g = geom(
            "%ADD10C,4.0*%\n%ADD11C,0.2*%\n" + SQUARE_REGION + "%LPC*%\nD10*\nX5000000Y5000000D03*\n%LPD*%\nD11*\nX3000000Y5000000D02*\nX7000000Y5000000D01*\n"
        )
        self.assertAlmostEqual(g.area, 100 - math.pi * 4 + 0.8, delta=0.02)
        self.assertTrue(g.covers(Point(5, 5)))
        self.assertFalse(g.covers(Point(5, 6)))

    def test_step_and_repeat_copies_the_block(self) -> None:
        g = geom("%ADD10R,1.0X1.0*%\nD10*\n%SRX3Y2I5.0J4.0*%\nX0Y0D03*\n%SR*%\nX20000000Y0D03*\n")
        self.assertAlmostEqual(g.area, 7.0, places=6)
        self.assertEqual(tuple(round(v, 3) for v in g.bounds), (-0.5, -0.5, 20.5, 4.5))
        for x, y in ((0, 0), (5, 0), (10, 0), (0, 4), (5, 4), (10, 4), (20, 0)):
            self.assertTrue(g.covers(Point(x, y)), (x, y))
        self.assertFalse(g.covers(Point(15, 0)))

    def test_step_and_repeat_carries_clear_polarity_per_copy(self) -> None:
        g = geom("%ADD10R,2.0X2.0*%\n%ADD11C,1.0*%\n%SRX2Y1I5.0J0*%\nD10*\nX0Y0D03*\n%LPC*%\nD11*\nX0Y0D03*\n%LPD*%\n%SR*%\n")
        self.assertAlmostEqual(g.area, 2 * (4.0 - math.pi * 0.25), delta=0.005)
        self.assertFalse(g.covers(Point(5, 0)))


class TestGerberApertures(unittest.TestCase):
    def test_standard_apertures(self) -> None:
        self.assertAlmostEqual(geom("%ADD10O,2.0X1.0*%\nD10*\nX0Y0D03*\n").area, 1 + math.pi * 0.25, delta=0.002)
        hexagon = geom("%ADD10P,2.0X6X30*%\nD10*\nX0Y0D03*\n")
        self.assertAlmostEqual(hexagon.area, 1.5 * math.sqrt(3), places=4)
        self.assertEqual(tuple(round(v, 3) for v in hexagon.bounds), (-0.866, -1.0, 0.866, 1.0))
        ring = geom("%ADD10C,2.0X1.0*%\nD10*\nX0Y0D03*\n")
        self.assertAlmostEqual(ring.area, math.pi * 0.75, delta=0.003)
        self.assertFalse(ring.covers(Point(0, 0)))
        self.assertAlmostEqual(geom("%ADD10R,1.0X0.5*%\nD10*\nX0Y0D02*\nX10000000Y0D01*\n").area, 5.5, places=6)

    def test_macros(self) -> None:
        pad = geom(KICAD_ROUNDRECT + "%ADD10RoundRect,0.250000X-0.450000X0.262500X0.450000X0.262500X0.450000X-0.262500X-0.450000X-0.262500X0*%\nD10*\nX0Y0D03*\n")
        self.assertAlmostEqual(pad.area, 1.4 * 1.025 - (4 - math.pi) * 0.0625, delta=0.002)
        turned = geom("%AMROT*\n21,1,2.0,1.0,3.0,0,90*%\n%ADD10ROT*%\nD10*\nX0Y0D03*\n")
        self.assertEqual(tuple(round(v, 3) for v in turned.bounds), (-0.5, 2.0, 0.5, 4.0))
        chamfer = geom("%AMFreePoly0*\n4,1,6,0.5,-0.25,0.25,-0.5,-0.5,-0.5,-0.5,0.5,0.5,0.5,0.5,-0.25,0.5,-0.25,$1*%\n%ADD10FreePoly0,90.000000*%\nD10*\nX0Y0D03*\n")
        self.assertTrue(chamfer.covers(Point(0.45, -0.45)))
        self.assertFalse(chamfer.covers(Point(0.45, 0.45)))
        donut = geom("%AMDONUT*\n1,1,2.0,0,0*\n1,0,1.0,0,0*%\n%ADD10DONUT*%\nD10*\nX0Y0D03*\n")
        self.assertAlmostEqual(donut.area, math.pi * 0.75, delta=0.003)
        maths = geom("%AMV*\n$3=$1x0.5*\n21,1,$3,$2/2,0,0,0*%\n%ADD10V,2.0X1.0*%\nD10*\nX0Y0D03*\n")
        self.assertEqual(tuple(round(v, 3) for v in maths.bounds), (-0.5, -0.25, 0.5, 0.25))
        old_line = geom("%AMVL*\n2,1,0.5,0,0,2,0,0*%\n%ADD10VL*%\nD10*\nX0Y0D03*\n")
        new_line = geom("%AMVL*\n20,1,0.5,0,0,2,0,0*%\n%ADD10VL*%\nD10*\nX0Y0D03*\n")
        self.assertAlmostEqual(old_line.area, 1.0, places=6)
        self.assertTrue(old_line.equals(new_line))

    def test_thermal_primitive(self) -> None:
        g = geom("%AMTH*\n7,0,0,2.0,1.2,0.3,0*%\n%ADD10TH*%\nD10*\nX0Y0D03*\n")
        self.assertTrue(g.covers(Point(0.8, 0.5)))
        self.assertFalse(g.covers(Point(0.8, 0.0)))
        self.assertFalse(g.covers(Point(0.0, 0.0)))
        self.assertAlmostEqual(g.area, math.pi * (1 - 0.36) - 4 * 0.3 * 0.4, delta=0.03)

    def test_operations_without_coordinates_and_modal_moves(self) -> None:
        flash = geom("%ADD10C,1.0*%\nD10*\nX5000000Y5000000D02*\nD03*\n")
        self.assertEqual(tuple(round(v, 3) for v in flash.bounds), (4.5, 4.5, 5.5, 5.5))
        modal = geom("%ADD10C,0.2*%\nD10*\nX0Y0D02*\nX1000000Y0D01*\nX1000000Y1000000*\n")
        self.assertTrue(modal.covers(Point(1.0, 0.5)))
        split = geom("%ADD10C,1.0*%\nD10*\nX0\nY0D03*\n")
        self.assertAlmostEqual(split.area, math.pi * 0.25, delta=0.002)


class TestGerberUnsupportedIsLoud(unittest.TestCase):
    """Anything the parser cannot honour must appear in `unsupported` with a line number."""

    FLASH = "%ADD10R,2.0X1.0*%\nD10*\nX0Y0D03*\n"
    CASES = {
        "block aperture": (gbr("%ADD11C,1.0*%\n%ABD12*%\nD11*\nX0Y0D03*\n%AB*%\nD12*\nX10000000Y0D03*\n"), "block apertures"),
        "load rotation": (gbr("%ADD10R,2.0X1.0*%\n%LR90.0*%\nD10*\nX0Y0D03*\n"), "load rotation"),
        "load scaling": (gbr("%ADD10R,2.0X1.0*%\n%LS0.5*%\nD10*\nX0Y0D03*\n"), "load scaling"),
        "load mirroring": (gbr("%ADD10R,2.0X1.0*%\n%LMX*%\nD10*\nX0Y0D03*\n"), "load mirroring"),
        "negative image": ("%FSLAX46Y46*%\n%MOMM*%\n%IPNEG*%\n%LPD*%\n" + FLASH + "M02*\n", "negative image"),
        "negative file polarity": ("%TF.FilePolarity,Negative*%\n" + gbr(FLASH), "negative-polarity"),
        "image mirror": ("%FSLAX46Y46*%\n%MOMM*%\n%MIA1B0*%\n" + FLASH + "M02*\n", "%MI%"),
        "image offset": ("%FSLAX46Y46*%\n%MOMM*%\n%OFA1.0B2.0*%\n" + FLASH + "M02*\n", "%OF%"),
        "scale factor": ("%FSLAX46Y46*%\n%MOMM*%\n%SFA2.0B2.0*%\n" + FLASH + "M02*\n", "%SF%"),
        "moire primitive": (gbr("%AMMO*\n6,0,0,2.0,0.2,0.3,2,0.1,2.5,0*%\n%ADD10MO*%\nD10*\nX0Y0D03*\n"), "primitive 6"),
        "unreadable macro": (gbr("%AMBAD*\n21,1,$1@2,1,0,0,0*%\n%ADD10BAD,1.0*%\nD10*\nX0Y0D03*\n"), "could not be evaluated"),
        "undefined aperture": (gbr("%ADD10C,1.0*%\nD15*\nX0Y0D03*\n"), "never defined"),
        "undefined macro": (gbr("%ADD10NOPE,1.0*%\nD10*\nX0Y0D03*\n"), "undefined macro"),
        "no aperture selected": (gbr("X0Y0D03*\n"), "no aperture selected"),
        "legacy format statement": ("%FSLAN2G2X24Y24D2M2*%\n%MOIN*%\n%LPD*%\n%ADD10C,0.04*%\nD10*\nX10000Y5000D03*\nM02*\n", "format statement"),
        "no format statement": ("%MOMM*%\n%LPD*%\n%ADD10C,1.0*%\nD10*\nX1000000Y0D03*\nM02*\n", "%FS%"),
        "no unit statement": ("%FSLAX46Y46*%\n%LPD*%\n%ADD10C,1.0*%\nD10*\nX1000000Y0D03*\nM02*\n", "unit statement"),
        "unknown extended command": (gbr("%ZZ99*%\n" + FLASH), "unknown extended command"),
        "unknown G-code": (gbr("G12*\n" + FLASH), "G12"),
        "unrecognised command": (gbr("%ADD10C,1.0*%\nD10*\nY0X0D03*\n"), "unrecognised command"),
        "rectangular aperture hole": (gbr("%ADD10C,2.0X0.5X0.5*%\nD10*\nX0Y0D03*\n"), "rectangular aperture hole"),
        "missing end of file": (HDR + FLASH, "no M02"),
        "truncated mid-command": (HDR + FLASH + "X5000000Y0D0", "incomplete command"),
        "data after end of file": (gbr(FLASH) + "X5000000Y0D03*\n", "after the M02"),
        "coordinate overflows the format": (gbr("%ADD10C,1.0*%\nD10*\nX107000000Y-10500005000000D03*\n"), "digits the format statement allows"),
        "bad repeat step": (gbr("%ADD10C,1.0*%\nD10*\n%SRX2Y1I1..5J0*%\nX0Y0D03*\n%SR*%\n"), "malformed step-and-repeat"),
        "bad aperture number": (gbr("%ADD10C,1.0.0*%\nD10*\nX0Y0D03*\n"), "not numbers"),
        "stray text": (gbr("%ADD10C,1.0*%\nD10*\nX0Y0D03*\n").replace("D10*\n", "D10*\n%\n"), ""),
    }

    def test_each_unsupported_construct_is_reported(self) -> None:
        for name, (text, needle) in self.CASES.items():
            with self.subTest(name):
                res = parse_gerber(text)
                self.assertGreater(res["unsupported_count"], 0)
                self.assertTrue(all(u["line"] >= 1 and u["command"] for u in res["unsupported"]))
                self.assertIn(needle, " | ".join(u["reason"] for u in res["unsupported"]))

    def test_neutral_legacy_statements_and_attributes_are_accepted(self) -> None:
        text = (
            "%TF.GenerationSoftware,test*%\n%TF.FileFunction,Copper,L1,Top*%\n%TF.FilePolarity,Positive*%\n%FSLAX46Y46*%\n%MOMM*%\n%IPPOS*%\n"
            "%ASAXBY*%\n%MIA0B0*%\n%OFA0B0*%\n%SFA1.0B1.0*%\n%IR0*%\n%LN copper*%\n%LMN*%\n%LR0*%\n%LS1.0*%\n%SRX1Y1I0J0*%\n%LPD*%\n"
            "G04 a comment*\nG54D10*\n%ADD10C,1.0*%\n%TO.N,GND*%\nG55X0Y0D03*\n%TD*%\nM02*\n"
        )
        res = parse_gerber(text)
        self.assertEqual(res["unsupported"], [])
        self.assertEqual(res["file_function"], "Copper,L1,Top")
        self.assertAlmostEqual(res["geom"].area, math.pi * 0.25, delta=0.002)
        self.assertEqual(parse_gerber(text.replace("M02*\n", "M00*\nM02*\n"))["unsupported"], [])


def drl(body: str, header: str = "METRIC\nT1C0.300\n") -> str:
    return "M48\n" + header + "%\n" + body + "M30\n"


def hits_of(text: str, **kw):
    res = parse_excellon(text, **kw)
    assert res["unsupported"] == [], res["unsupported"]
    return [
        (round(h.x, 3), round(h.y, 3), round(h.diameter_mm, 3), h.plated) + ((round(h.x2, 3), round(h.y2, 3)) if h.is_slot else ())
        for h in res["hits"]
    ]


def drill_issues(text: str, **kw) -> str:
    return " | ".join(u["reason"] for u in parse_excellon(text, **kw)["unsupported"])


class TestExcellon(unittest.TestCase):
    def test_coordinate_formats(self) -> None:
        self.assertEqual(hits_of(drl("T1\nX5.000Y-5.000\n")), [(5.0, -5.0, 0.3, True)])
        self.assertEqual(hits_of(drl("T1\nX5000Y12500\n", "METRIC,TZ,000.000\nT1C0.300\n")), [(5.0, 12.5, 0.3, True)])
        self.assertEqual(hits_of(drl("T1\nX005Y0125\n", "METRIC,LZ,000.000\nT1C0.300\n")), [(5.0, 12.5, 0.3, True)])
        self.assertEqual(hits_of(drl("T1\nX0005Y00125\n", "METRIC,LZ,0000.00\nT1C0.300\n")), [(5.0, 12.5, 0.3, True)])
        self.assertEqual(hits_of(drl("T1\nX19685Y-19685\n", "INCH,TZ,00.0000\nT1C0.0118\n")), [(50.0, -50.0, 0.3, True)])
        self.assertEqual(hits_of(drl("T1\nX0197Y005\n", "INCH,LZ,00.0000\nT1C0.0118\n")), [(50.038, 12.7, 0.3, True)])
        self.assertEqual(hits_of(drl("T1\nX196850Y50000\n", ";FILE_FORMAT=2:5\nINCH,TZ\nT1C0.0118\n")), [(50.0, 12.7, 0.3, True)])
        kicad = drl("T1\nX5000Y12500\n", "; FORMAT={3:3/ absolute / metric / suppress leading zeros}\nFMAT,2\nMETRIC,TZ\nT1C0.300\n")
        self.assertEqual(hits_of(kicad), [(5.0, 12.5, 0.3, True)])

    def test_undeclared_integer_format_is_reported_until_confirmed(self) -> None:
        text = drl("T1\nX19685Y19685\n", "INCH,TZ\nT1C0.0118\n")
        self.assertIn("--drill-format", drill_issues(text))
        self.assertEqual(hits_of(text, drill_format=parse_drill_format("2:5")), [(5.0, 5.0, 0.3, True)])
        self.assertEqual(hits_of(text, drill_format=parse_drill_format("2:4:tz")), [(50.0, 50.0, 0.3, True)])
        self.assertIn("zero suppression", drill_issues(drl("T1\nX5000Y5000\n", "METRIC,000.000\nT1C0.300\n")))
        with self.assertRaises(ValueError):
            parse_drill_format("banana")

    def test_unit_switches_and_incremental_mode(self) -> None:
        self.assertEqual(hits_of(drl("M71\nT1\nX5.0Y5.0\n", "INCH\nT1C0.0118\n")), [(5.0, 5.0, 0.3, True)])
        self.assertEqual(hits_of(drl("M72\nT1\nX1.0Y1.0\n")), [(25.4, 25.4, 0.3, True)])
        self.assertEqual(hits_of(drl("T1\nX1.0Y1.0\nX1.0Y0.0\n", "METRIC\nICI,ON\nT1C0.300\n")), [(1.0, 1.0, 0.3, True), (2.0, 1.0, 0.3, True)])
        self.assertIn("unit declaration", drill_issues("M48\nT1C0.3\n%\nT1\nX1.0Y1.0\nM30\n"))

    def test_plating_is_per_tool_and_structured(self) -> None:
        merged = drl(
            "T1\nX1.0Y1.0\nT2\nX9.0Y9.0\n",
            "METRIC\n; #@! TA.AperFunction,Plated,PTH,ViaDrill\nT1C0.300\n; #@! TA.AperFunction,NonPlated,NPTH,ComponentDrill\nT2C3.200\n",
        )
        res = parse_excellon(merged)
        self.assertEqual([(h.plated, h.function) for h in res["hits"]], [(True, "ViaDrill"), (False, "ComponentDrill")])
        flipped = drl(
            "T1\nX9.0Y9.0\nT2\nX1.0Y1.0\n",
            "METRIC\n; #@! TA.AperFunction,NonPlated,NPTH,ComponentDrill\nT1C3.200\n; #@! TA.AperFunction,Plated,PTH,ViaDrill\nT2C0.300\n",
        )
        self.assertEqual([h[3] for h in hits_of(flipped)], [False, True])
        self.assertEqual(hits_of(drl("T1\nX9.0Y9.0\n", ";TYPE=NON_PLATED\nMETRIC\nT1C3.200\n"), plated=True), [(9.0, 9.0, 3.2, False)])
        self.assertEqual(hits_of(drl("T1\nX9.0Y9.0\n", ";TYPE=PLATED\nMETRIC\nT1C3.200\n"), plated=False), [(9.0, 9.0, 3.2, True)])
        self.assertEqual(hits_of(drl("T1\nX9.0Y9.0\n", "; #@! TF.FileFunction,NonPlated,1,2,NPTH\nMETRIC\nT1C3.200\n")), [(9.0, 9.0, 3.2, False)])
        self.assertEqual(hits_of(drl("T1\nX9.0Y9.0\n", "; Holes are not plated\nMETRIC\nT1C3.200\n"), plated=False), [(9.0, 9.0, 3.2, False)])
        self.assertEqual(hits_of(drl("T1\nX9.0Y9.0\n", "; all holes plated through\nMETRIC\nT1C3.200\n"), plated=False), [(9.0, 9.0, 3.2, False)])

    def test_slots(self) -> None:
        self.assertEqual(hits_of(drl("T1\nX1.0Y2.0G85X3.0Y2.0\n")), [(1.0, 2.0, 0.3, True, 3.0, 2.0)])
        self.assertEqual(hits_of(drl("T1\nX1.0Y2.0\nG85X3.0Y2.0\n")), [(1.0, 2.0, 0.3, True, 3.0, 2.0)])
        routed = drl("T1\nG00X1.0Y2.0\nM15\nG01X3.0Y2.0\nM16\nG05\nX8.0Y8.0\n")
        self.assertEqual(hits_of(routed), [(1.0, 2.0, 0.3, True, 3.0, 2.0), (8.0, 8.0, 0.3, True)])
        two_legs = drl("T1\nG00X1.0Y2.0\nM15\nG01X3.0Y2.0\nX3.0Y4.0\nM16\nG05\n")
        self.assertEqual(hits_of(two_legs), [(1.0, 2.0, 0.3, True, 3.0, 2.0), (3.0, 2.0, 0.3, True, 3.0, 4.0)])
        plunge = drl("T1\nG00X1.0Y2.0\nM15\nM16\nG05\n")
        self.assertEqual(hits_of(plunge), [(1.0, 2.0, 0.3, True)])

    def test_tools_defined_in_the_body(self) -> None:
        self.assertEqual(hits_of("M48\nMETRIC\n%\nT01C0.300\nX1.0Y1.0\nT02C0.800\nX2.0Y1.0\nM30\n"), [(1.0, 1.0, 0.3, True), (2.0, 1.0, 0.8, True)])
        self.assertEqual(hits_of("METRIC\nT1C0.300\nT1\nX1.0Y1.0\nM30\n"), [(1.0, 1.0, 0.3, True)])
        self.assertEqual(hits_of(drl("T01\nX1.0Y1.0\n", "METRIC\nT01F00S00C0.300\n")), [(1.0, 1.0, 0.3, True)])

    def test_unrecognised_lines_are_reported(self) -> None:
        cases = {
            "repeat": (drl("T1\nX1.0Y1.0\nR03X1.0\n"), "unrecognised Excellon line"),
            "undefined tool": (drl("T7\nX1.0Y1.0\n"), "never given a diameter"),
            "hit without tool": (drl("X1.0Y1.0\n"), "no tool selected"),
            "routed arc": (drl("T1\nG00X1.0Y2.0\nM15\nG03X3.0Y2.0A1.0\nM16\nG05\n"), "unrecognised Excellon line"),
            "old format": (drl("T1\nX1.0Y1.0\n", "FMAT,1\nMETRIC\nT1C0.300\n"), "unrecognised Excellon line"),
            "unknown unit option": (drl("T1\nX1.0Y1.0\n", "METRIC,WHAT\nT1C0.300\n"), "unknown unit option"),
            "no end of program": ("M48\nMETRIC\nT1C0.300\n%\nT1\nX1.0Y1.0\n", "no M30"),
            "tool left down": (drl("T1\nG00X1.0Y2.0\nM15\nG01X3.0Y2.0\n"), "still down"),
            "bad slot": (drl("T1\nX1.0Y2.0G85\n"), "malformed G85"),
            "bad number": (drl("T1\nX1.0Y1.0\n", "METRIC\nT1C0.300.300\n"), "unrecognised Excellon line"),
            "tool select with coordinates": (drl("T1X1.0Y1.0\n"), "unrecognised Excellon line"),
            "too many digits": (drl("T1\nX50001234Y5000\n", "METRIC,TZ,000.000\nT1C0.300\n"), "more digits than the 3:3 format"),
        }
        for name, (text, needle) in cases.items():
            with self.subTest(name):
                res = parse_excellon(text)
                self.assertIn(needle, " | ".join(u["reason"] for u in res["unsupported"]))
                self.assertTrue(all(u["line"] >= 1 for u in res["unsupported"]))


GERBER_STUB = gbr("%ADD10C,1.0*%\nD10*\nX0Y0D03*\n")
DRILL_STUB = drl("T1\nX1.0Y1.0\n")


class TestClassification(unittest.TestCase):
    def test_layer_names(self) -> None:
        expected = {
            "proj-F_Cu.gbr": ("copper", "F_Cu"), "proj-B_Cu.gbr": ("copper", "B_Cu"), "proj-In1_Cu.gbr": ("copper", "In1_Cu"),
            "proj-In2_Cu.g3": ("copper", "In2_Cu"), "proj-Edge_Cuts.gm1": ("outline", "Edge_Cuts"), "F_Mask.gbr": ("mask", "F_Mask"),
            "B_Paste.gbr": ("paste", "B_Paste"), "F_SilkScreen.gbr": ("silk", "F_Silk"), "robot-F_Mask.gbr": ("mask", "F_Mask"),
            "BOARD.GTL": ("copper", "F_Cu"), "BOARD.GBL": ("copper", "B_Cu"), "BOARD.G1": ("copper", "In1_Cu"), "BOARD.GKO": ("outline", "Edge_Cuts"),
            "BOARD.GTS": ("mask", "F_Mask"), "BOARD.GBP": ("paste", "B_Paste"), "BOARD.GTO": ("silk", "F_Silk"),
            "board.cmp": ("copper", "F_Cu"), "board.sol": ("copper", "B_Cu"), "board.stc": ("mask", "F_Mask"), "board.crc": ("paste", "F_Paste"),
            "copper_top.gbr": ("copper", "F_Cu"), "copper_bottom.gbr": ("copper", "B_Cu"), "soldermask_top.gbr": ("mask", "F_Mask"),
            "solderpaste_top.gbr": ("paste", "F_Paste"), "silkscreen_bottom.gbr": ("silk", "B_Silk"), "profile.gbr": ("outline", "Edge_Cuts"),
            "Gerber_TopPasteMaskLayer.GTP": ("paste", "F_Paste"), "Gerber_BottomSolderMaskLayer.GBS": ("mask", "B_Mask"),
            "PasteTop.gbr": ("paste", "F_Paste"), "MaskTop.gbr": ("mask", "F_Mask"), "SilkTop.gbr": ("silk", "F_Silk"), "TopMask.gbr": ("mask", "F_Mask"),
            "Top.gbr": ("copper", "F_Cu"), "board-bottom.gbr": ("copper", "B_Cu"),
        }  # fmt: skip
        for name, want in expected.items():
            with self.subTest(name):
                info = classify_file(name, GERBER_STUB)
                self.assertEqual((info["category"], info["layer"]), want)
                self.assertIsNone(info["problem"])

    def test_x2_file_function_wins_over_the_name(self) -> None:
        cases = {
            "%TF.FileFunction,Copper,L1,Top*%\n": ("copper", "F_Cu"),
            "%TF.FileFunction,Copper,L2,Inr*%\n": ("copper", "In1_Cu"),
            "%TF.FileFunction,Copper,L4,Bot*%\n": ("copper", "B_Cu"),
            "G04 #@! TF.FileFunction,Copper,L3,Inr*\n": ("copper", "In2_Cu"),
            "%TF.FileFunction,Profile,NP*%\n": ("outline", "Edge_Cuts"),
            "%TF.FileFunction,Soldermask,Bot*%\n": ("mask", "B_Mask"),
            "%TF.FileFunction,Paste,Top*%\n": ("paste", "F_Paste"),
            "%TF.FileFunction,Legend,Top*%\n": ("silk", "F_Silk"),
        }
        for head, want in cases.items():
            with self.subTest(head.strip()):
                info = classify_file("soldermask_top.gbr", head + GERBER_STUB)
                self.assertEqual((info["category"], info["layer"]), want)

    def test_files_that_cannot_be_placed_are_refused(self) -> None:
        for name, head in (
            ("layer1.gbr", ""),
            ("mystery.gbr", ""),
            ("BOARD.GP1", ""),
            ("mask.gbr", ""),
            ("a.gbr", "%TF.FileFunction,Plated,1,2,PTH,Drill*%\n"),
            ("b.gbr", "%TF.FileFunction,Copper,L1*%\n"),
            ("c.gbr", "%TF.FileFunction,Wibble,Top*%\n"),
        ):
            with self.subTest(name):
                info = classify_file(name, head + GERBER_STUB)
                self.assertIsNone(info["category"])
                self.assertTrue(info["reason"])

    def test_non_fab_files_are_ignored(self) -> None:
        for name, content in (("bom.csv", "Designator,Value\nR1,10k\n"), ("README.txt", "hello"), ("proj-job.gbrjob", "{}"), (".DS_Store", "x")):
            with self.subTest(name):
                self.assertEqual(classify_file(name, content)["category"], "ignored")
        drawing = classify_file("fab.gbr", "%TF.FileFunction,FabricationDrawing*%\n" + GERBER_STUB)
        self.assertEqual(drawing["category"], "ignored")

    def test_drill_plating_from_name_and_header(self) -> None:
        cases = {
            ("proj-PTH.drl", DRILL_STUB): "PTH",
            ("proj-NPTH.drl", DRILL_STUB): "NPTH",
            ("drill_npth.drl", DRILL_STUB): "NPTH",
            ("BOARD-NonPlated.TXT", DRILL_STUB): "NPTH",
            ("BOARD-Plated.TXT", DRILL_STUB): "PTH",
            ("board.drd", DRILL_STUB): "PTH",
            ("holes.drl", "M48\n;TYPE=NON_PLATED\nMETRIC\nT1C3.2\n%\nT1\nX9.0Y9.0\nM30\n"): "NPTH",
            ("holes.xln", "M48\n; #@! TF.FileFunction,NonPlated,1,2,NPTH\nMETRIC\nT1C3.2\n%\nT1\nX9.0Y9.0\nM30\n"): "NPTH",
        }
        for (name, content), want in cases.items():
            with self.subTest(name):
                info = classify_file(name, content)
                self.assertEqual((info["category"], info["layer"], info["problem"]), ("drill", want, None))
        clash = classify_file("proj-NPTH.drl", "M48\n;TYPE=PLATED\nMETRIC\nT1C0.3\n%\nT1\nX1.0Y1.0\nM30\n")
        self.assertIn("disagree", clash["problem"])


def edge_file(width: float = 20.0, height: float = 10.0) -> str:
    return gbr(
        "%ADD10C,0.050000*%\nD10*\n"
        f"X0Y0D02*\nX{mm(width)}Y0D01*\nX{mm(width)}Y{mm(height)}D01*\nX0Y{mm(height)}D01*\nX0Y0D01*\n",
        header="%TF.FileFunction,Profile,NP*%\n" + HDR,
    )


def flashes(aperture: str, points: list[tuple[float, float]], dcode: int = 10) -> str:
    return f"%ADD{dcode}{aperture}*%\nD{dcode}*\n" + "".join(f"X{mm(x)}Y{mm(y)}D03*\n" for x, y in points)


def stroke(points: list[tuple[float, float]], width: float = 0.3, dcode: int = 20) -> str:
    body = f"%ADD{dcode}C,{width:.6f}*%\nD{dcode}*\nX{mm(points[0][0])}Y{mm(points[0][1])}D02*\n"
    return body + "".join(f"X{mm(x)}Y{mm(y)}D01*\n" for x, y in points[1:])


def write_pack(folder: str, files: dict[str, str]) -> str:
    os.makedirs(folder, exist_ok=True)
    for name, text in files.items():
        with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
            f.write(text)
    return folder


TWO_PADS = flashes("R,1.0X1.0", [(5, 5), (7, 5)])
VIA_BOARD = {  # 2-layer board: two top pads, a via pad pair joined by one plated hit
    "F_Cu.gbr": gbr(TWO_PADS + flashes("C,0.8", [(12, 5)], 11)),
    "B_Cu.gbr": gbr(flashes("C,0.8", [(12, 5)], 11)),
    "Edge_Cuts.gbr": edge_file(),
    "drill.drl": drl("T1\nX12.0Y5.0\n"),
}


class GateCase(unittest.TestCase):
    def check(self, files: dict[str, str], **kw) -> dict:
        with tempfile.TemporaryDirectory() as td:
            return check_gerbers(write_pack(td, files), **kw)

    def assertGate(self, rep: dict, name: str, status: str, *needles: str) -> None:
        self.assertIn(name, rep["gates"], sorted(rep["gates"]))
        g = rep["gates"][name]
        self.assertEqual(g["status"], status, json.dumps(g, indent=1))
        text = g["detail"] + " | " + " | ".join(g.get("items", []))
        for needle in needles:
            self.assertIn(needle, text)

    def assertOnlyFails(self, rep: dict, *names: str) -> None:
        failing = sorted(n for n, g in rep["gates"].items() if g["status"] == "FAIL")
        self.assertEqual(failing, sorted(names), json.dumps(rep["gates"], indent=1))
        self.assertEqual(rep["overall_status"], "FAIL" if names else "WARN")


class TestGates(GateCase):
    def test_clean_board_passes_every_geometry_gate_and_says_what_was_not_checked(self) -> None:
        rep = self.check(VIA_BOARD)
        self.assertOnlyFails(rep)
        self.assertGate(rep, "netlist", "WARN", "NOT CHECKED")
        self.assertFalse(rep["shorts_opens_checked"])
        self.assertEqual((rep["connected_copper_groups"], rep["total_copper_islands"]), (3, 4))
        self.assertNotIn("connected_nets", rep)
        self.assertNotIn("net", " ".join(k for k in rep["clearances"]).replace("netlist", ""))
        self.assertAlmostEqual(rep["clearances"]["min_inter_group_mm"], 1.0, places=3)
        self.assertAlmostEqual(rep["drills"]["min_via_annular"]["annular_mm"], 0.25, places=2)
        self.assertEqual(rep["board"]["width_mm"], 20.0)
        self.assertTrue(any("mask" in n for n in rep["not_checked"]))

    def test_unplaced_duplicate_and_contradictory_files_fail(self) -> None:
        rep = self.check({**VIA_BOARD, "layer2.gbr": gbr(TWO_PADS)})
        self.assertGate(rep, "files", "FAIL", "layer2.gbr")
        self.assertEqual(rep["unclassified_files"][0]["file"], "layer2.gbr")
        rep = self.check({**VIA_BOARD, "copper_top.gbr": gbr(TWO_PADS)})
        self.assertGate(rep, "files", "FAIL", "second file for layer F_Cu")
        rep = self.check({**VIA_BOARD, "proj-NPTH.drl": "M48\n;TYPE=PLATED\nMETRIC\nT1C0.3\n%\nT1\nX12.0Y5.0\nM30\n"})
        self.assertGate(rep, "files", "FAIL", "disagree about plating")

    def test_paste_file_named_like_copper_is_not_read_as_copper(self) -> None:
        tight = flashes("C,1.0", [(4.0, 5.0), (5.05, 5.0)])
        rep = self.check({"copper_top.gbr": gbr(tight), "solderpaste_top.gbr": gbr(flashes("C,0.9", [(4.0, 5.0), (5.05, 5.0)])), "profile.gbr": edge_file()})
        self.assertEqual(rep["layers"]["copper"], ["copper_top.gbr"])
        self.assertEqual(rep["layers"]["paste"], ["solderpaste_top.gbr"])
        self.assertGate(rep, "copper_clearance", "FAIL", "0.05")

    def test_unsupported_construct_fails_with_file_and_line(self) -> None:
        bad = gbr(TWO_PADS + "%ABD12*%\nD10*\nX0Y0D03*\n%AB*%\n")
        rep = self.check({**VIA_BOARD, "F_Cu.gbr": bad})
        self.assertGate(rep, "parse", "FAIL", "F_Cu.gbr:", "block apertures")
        self.assertEqual(rep["unsupported"][0]["file"], "F_Cu.gbr")
        self.assertGreater(rep["unsupported"][0]["line"], 5)
        rep = self.check({**VIA_BOARD, "drill.drl": drl("T1\nX12.0Y5.0\nR02X1.0\n")})
        self.assertGate(rep, "parse", "FAIL", "drill.drl:7", "unrecognised Excellon line")
        rep = self.check({**VIA_BOARD, "B_Cu.gbr": HDR + flashes("C,0.8", [(12, 5)], 11)})
        self.assertGate(rep, "parse", "FAIL", "B_Cu.gbr", "no M02")

    def test_missing_layers_fail(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rep = check_gerbers(td)
        self.assertOnlyFails(rep, "copper_layers", "outline")
        rep = self.check({"notes.txt": "nothing here", "bom.csv": "a,b\n"})
        self.assertOnlyFails(rep, "copper_layers", "outline")
        self.assertEqual(sorted(rep["layers"]["ignored"]), ["bom.csv", "notes.txt"])
        rep = self.check({k: v for k, v in VIA_BOARD.items() if k != "Edge_Cuts.gbr"})
        self.assertOnlyFails(rep, "outline")
        rep = self.check({k: v for k, v in VIA_BOARD.items() if k != "drill.drl"})
        self.assertOnlyFails(rep, "plated_drills")
        self.assertGate(rep, "plated_drills", "FAIL", "2 copper layers")

    def test_outline_must_be_a_closed_loop_and_cut_outs_are_holes(self) -> None:
        open_edge = gbr("%ADD10C,0.05*%\nD10*\nX0Y0D02*\nX20000000Y0D01*\nX20000000Y10000000D01*\nX0Y10000000D01*\nX0Y1000000D01*\n")
        rep = self.check({"F_Cu.gbr": gbr(TWO_PADS), "Edge_Cuts.gbr": open_edge})
        self.assertGate(rep, "outline", "FAIL", "closed loop")
        with_hole = edge_file().replace("M02*\n", "X12000000Y5000000D02*\nG03X12000000Y5000000I-2000000J0D01*\nG01*\nM02*\n")
        rep = self.check({"F_Cu.gbr": gbr(flashes("R,0.5X0.5", [(5, 5), (10, 5), (7.7, 5)])), "Edge_Cuts.gbr": with_hole})
        self.assertEqual(rep["board"]["cutouts"], 1)
        self.assertAlmostEqual(rep["board"]["area_mm2"], 200 - math.pi * 4, delta=0.05)
        self.assertGate(rep, "copper_inside_outline", "FAIL", "(10.0, 5.0)")
        self.assertGate(rep, "edge_clearance", "FAIL", "F_Cu", "7.95")
        slot_line = edge_file().replace("M02*\n", "X5000000Y2000000D02*\nX8000000Y2000000D01*\nM02*\n")
        rep = self.check({"F_Cu.gbr": gbr(TWO_PADS), "Edge_Cuts.gbr": slot_line})
        self.assertOnlyFails(rep, "outline")
        self.assertGate(rep, "outline", "FAIL", "20.00 x 10.00", "3.000 mm of outline strokes are not part of any closed loop")
        region_edge = gbr("G36*\nX0Y0D02*\nX20000000Y0D01*\nX20000000Y10000000D01*\nX0Y10000000D01*\nX0Y0D01*\nG37*\n")
        rep = self.check({"F_Cu.gbr": gbr(TWO_PADS), "Edge_Cuts.gbr": region_edge})
        self.assertGate(rep, "outline", "PASS", "20.00 x 10.00")

    def test_copper_off_the_board_fails(self) -> None:
        rep = self.check({"F_Cu.gbr": gbr(flashes("R,1.0X1.0", [(5, 5), (7, 5), (30, 5)])), "Edge_Cuts.gbr": edge_file()})
        self.assertOnlyFails(rep, "copper_inside_outline")
        self.assertGate(rep, "copper_inside_outline", "FAIL", "F_Cu (30.0, 5.0)")

    def test_clearance_violation_reports_layer_and_point(self) -> None:
        rep = self.check({"F_Cu.gbr": gbr(flashes("C,1.0", [(4.0, 5.0), (5.05, 5.0)])), "Edge_Cuts.gbr": edge_file()})
        self.assertOnlyFails(rep, "copper_clearance")
        self.assertGate(rep, "copper_clearance", "FAIL", "F_Cu (4.525, 5.0)")
        self.assertAlmostEqual(rep["clearances"]["min_inter_group_mm"], 0.05, places=3)
        self.assertFalse(rep["clearances"]["per_layer"]["F_Cu"]["violations"][0]["same_group"])
        ok = self.check({"F_Cu.gbr": gbr(flashes("C,1.0", [(4.0, 5.0), (5.05, 5.0)])), "Edge_Cuts.gbr": edge_file()}, min_clearance_mm=0.05)
        self.assertGate(ok, "copper_clearance", "PASS")

    def test_step_and_repeat_copies_are_checked(self) -> None:
        body = "%ADD10C,1.0*%\nD10*\n%SRX2Y1I1.05J0*%\nX4000000Y5000000D03*\n%SR*%\n"
        rep = self.check({"F_Cu.gbr": gbr(body), "Edge_Cuts.gbr": edge_file()})
        self.assertGate(rep, "copper_clearance", "FAIL", "0.05")

    def test_drill_gates(self) -> None:
        rep = self.check({**VIA_BOARD, "drill.drl": drl("T1\nX12.0Y5.0\nX16.0Y5.0\n")})
        self.assertOnlyFails(rep, "unpadded_pth")
        self.assertGate(rep, "unpadded_pth", "FAIL", "(16.0, 5.0)", "drill.drl")
        rep = self.check({**VIA_BOARD, "drill.drl": drl("T1\nX12.0Y5.0\nX120.0Y50.0\n")})
        self.assertOnlyFails(rep, "drills_inside_outline", "unpadded_pth")
        self.assertGate(rep, "drills_inside_outline", "FAIL", "(120.0, 50.0)")
        rep = self.check({**VIA_BOARD, "drill.drl": drl("T1\nX12.35Y5.0\n")})
        self.assertGate(rep, "drill_breakout", "FAIL", "(12.35, 5.0)")
        self.assertEqual(rep["gates"]["via_annular_ring"]["status"], "FAIL")
        rep = self.check({**VIA_BOARD, "drill.drl": drl("T1\nX12.0Y5.0\n", "METRIC\nT1C0.100\n")})
        self.assertOnlyFails(rep, "min_drill_diameter")

    def test_annular_ring_thresholds_differ_for_vias_and_component_holes(self) -> None:
        def board(pad: float, drill_mm: float) -> dict[str, str]:
            cu = gbr(TWO_PADS + flashes(f"C,{pad}", [(12, 5)], 11))
            return {"F_Cu.gbr": cu, "B_Cu.gbr": gbr(flashes(f"C,{pad}", [(12, 5)], 11)), "Edge_Cuts.gbr": edge_file(), "drill.drl": drl("T1\nX12.0Y5.0\n", f"METRIC\nT1C{drill_mm}\n")}

        via = self.check(board(0.54, 0.30))  # 0.12 ring on a via: above the 0.10 via floor
        self.assertOnlyFails(via)
        self.assertGate(via, "via_annular_ring", "PASS", "vias")
        self.assertAlmostEqual(via["drills"]["min_via_annular"]["annular_mm"], 0.12, places=3)
        hole = self.check(board(1.24, 1.00))  # 0.12 ring on a component hole: below the 0.13 floor
        self.assertOnlyFails(hole, "pth_annular_ring")
        self.assertGate(hole, "pth_annular_ring", "FAIL", "component holes", "(12.0, 5.0)")
        self.assertAlmostEqual(hole["drills"]["min_pth_annular"]["annular_mm"], 0.12, places=3)
        self.assertIn(hole["drills"]["min_pth_annular"]["layer"], ("F_Cu", "B_Cu"))
        self.assertEqual((hole["drills"]["vias"], hole["drills"]["component_holes"]), (0, 1))
        self.assertOnlyFails(self.check(board(0.46, 0.30)), "via_annular_ring")  # 0.08 ring
        self.assertOnlyFails(self.check(board(0.50, 0.30)))  # nominal 0.10 ring drawn as a polygon must not fail
        self.assertOnlyFails(self.check(board(1.24, 1.00), min_pth_annular_mm=0.12))
        self.assertOnlyFails(self.check(board(1.24, 1.00), via_max_drill_mm=1.0))

    def test_tagged_via_is_a_via_whatever_its_size(self) -> None:
        files = {
            **VIA_BOARD,
            "F_Cu.gbr": gbr(TWO_PADS + flashes("C,1.24", [(12, 5)], 11)),
            "B_Cu.gbr": gbr(flashes("C,1.24", [(12, 5)], 11)),
            "drill.drl": drl("T1\nX12.0Y5.0\n", "METRIC\n; #@! TA.AperFunction,Plated,PTH,ViaDrill\nT1C1.000\n"),
        }
        rep = self.check(files)
        self.assertOnlyFails(rep)
        self.assertEqual(rep["drills"]["vias"], 1)

    def test_plated_barrel_must_clear_unconnected_copper(self) -> None:
        files = {**VIA_BOARD, "B_Cu.gbr": gbr(flashes("R,1.0X1.0", [(12.7, 5.0)]))}  # barrel edge 0.05 mm from a bottom pad
        rep = self.check(files)
        self.assertOnlyFails(rep, "pth_barrel_clearance")
        self.assertGate(rep, "pth_barrel_clearance", "FAIL", "B_Cu (12.0, 5.0)", "0.05")

    def test_npth_and_edge_findings_carry_coordinates_and_layer(self) -> None:
        files = {
            "F_Cu.gbr": gbr(flashes("R,1.0X1.0", [(5, 5), (10, 5), (19.45, 5)])),
            "Edge_Cuts.gbr": edge_file(),
            "drill_npth.drl": drl("T1\nX11.05Y5.0\n", "METRIC\nT1C1.000\n"),
        }
        rep = self.check(files)
        self.assertOnlyFails(rep, "edge_clearance", "npth_clearance")
        self.assertGate(rep, "npth_clearance", "FAIL", "F_Cu hole (11.05, 5.0)", "0.05 mm to copper at (10.5, 5.0)")
        self.assertEqual(rep["drills"]["npth_violations"][0]["layer"], "F_Cu")
        self.assertGate(rep, "edge_clearance", "FAIL", "F_Cu (19.95,", "0.05")
        self.assertEqual(rep["clearances"]["edge_violations"][0]["layer"], "F_Cu")
        relaxed = self.check(files, min_npth_clearance_mm=0.05, min_edge_clearance_mm=0.05)
        self.assertOnlyFails(relaxed)
        touching = self.check({**files, "drill_npth.drl": drl("T1\nX10.0Y5.0\n", "METRIC\nT1C1.000\n")})
        self.assertGate(touching, "npth_clearance", "FAIL", "0.0 mm")

    def test_paste_off_copper_fails(self) -> None:
        rep = self.check({"F_Cu.gbr": gbr(TWO_PADS), "F_Paste.gbr": gbr(flashes("R,0.9X0.9", [(5, 5), (15, 5)])), "Edge_Cuts.gbr": edge_file()})
        self.assertOnlyFails(rep, "paste_to_pad")
        self.assertGate(rep, "paste_to_pad", "FAIL", "F_Paste (15.0, 5.0)")

    def test_merged_drill_file_keeps_plating_per_tool(self) -> None:
        merged = drl(
            "T1\nX12.0Y5.0\nT2\nX16.0Y5.0\n",
            "METRIC\n; #@! TA.AperFunction,Plated,PTH,ViaDrill\nT1C0.300\n; #@! TA.AperFunction,NonPlated,NPTH,ComponentDrill\nT2C1.000\n",
        )
        rep = self.check({**VIA_BOARD, "drill.drl": merged})
        self.assertOnlyFails(rep)
        self.assertEqual((rep["drills"]["pth"], rep["drills"]["npth"]), (1, 1))

    def test_nested_folders_are_read(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            write_pack(os.path.join(td, "gerber"), {k: v for k, v in VIA_BOARD.items() if k != "drill.drl"})
            write_pack(os.path.join(td, "drill"), {"drill.drl": VIA_BOARD["drill.drl"]})
            rep = check_gerbers(td)
        self.assertOnlyFails(rep)


KICAD_HEADER = (
    "%TF.GenerationSoftware,KiCad,Pcbnew,7.0.9*%\n%TF.CreationDate,2024-01-01T00:00:00+00:00*%\n%TF.SameCoordinates,Original*%\n"
    "%TF.FileFunction,{function}*%\n%TF.FilePolarity,Positive*%\n%FSLAX46Y46*%\n"
    "G04 Gerber Fmt 4.6, Leading zero omitted, Abs format (unit mm)*\n%MOMM*%\n%LPD*%\nG01*\nG04 APERTURE LIST*\n"
)
KICAD_MACROS = (
    "%AMRoundRect*\n0 Rectangle with rounded corners*\n0 $1 Rounding radius*\n0 $2 $3 $4 $5 $6 $7 $8 $9 X,Y pos of 4 corners*\n"
    "0 Add a 4 corners polygon primitive as box body*\n4,1,4,$2,$3,$4,$5,$6,$7,$8,$9,$2,$3,0*\n0 Add four circle primitives for the rounded corners*\n"
    "1,1,$1+$1,$2,$3*\n1,1,$1+$1,$4,$5*\n1,1,$1+$1,$6,$7*\n1,1,$1+$1,$8,$9*\n0 Add four rect primitives between the rounded corners*\n"
    "20,1,$1+$1,$2,$3,$4,$5,0*\n20,1,$1+$1,$4,$5,$6,$7,0*\n20,1,$1+$1,$6,$7,$8,$9,0*\n20,1,$1+$1,$8,$9,$2,$3,0*%\n"
    "%AMHorizOval*\n0 Thick line with rounded ends*\n0 $1 width*\n20,1,$1,$2,$3,$4,$5,0*\n1,1,$1,$2,$3*\n1,1,$1,$4,$5*%\n"
    "%AMRotRect*\n0 Rectangle, with rotation*\n21,1,$1,$2,0,0,$3*%\n"
)


def kicad_style_pack() -> dict[str, str]:
    """A 30 x 20 mm 2-layer board written the way KiCad writes Gerber X2 and Excellon (dialect from memory, not a KiCad export)."""
    f_cu = (
        KICAD_HEADER.format(function="Copper,L1,Top")
        + KICAD_MACROS
        + "%TA.AperFunction,SMDPad,CuDef*%\n%ADD10RoundRect,0.250000X-0.450000X0.262500X0.450000X0.262500X0.450000X-0.262500X-0.450000X-0.262500X0*%\n%TD*%\n"
        "%TA.AperFunction,SMDPad,CuDef*%\n%ADD11RotRect,1.000000X0.600000X45.000000*%\n%TD*%\n"
        "%TA.AperFunction,ViaPad*%\n%ADD12C,0.800000*%\n%TD*%\n%TA.AperFunction,ComponentPad*%\n%ADD13HorizOval,1.600000X-0.500000X0.000000X0.500000X0.000000X0*%\n%TD*%\n"
        "%TA.AperFunction,ComponentPad*%\n%ADD14C,1.700000*%\n%TD*%\n%TA.AperFunction,Conductor*%\n%ADD15C,0.250000*%\n%TD*%\nG04 APERTURE END LIST*\n"
        "D10*\n%TO.P,R1,1*%\n%TO.N,GND*%\nX105000000Y-105000000D03*\n%TD*%\n%TO.P,R1,2*%\n%TO.N,/SIG*%\nX107000000Y-105000000D03*\n%TD*%\n"
        "D11*\n%TO.N,/SIG*%\nX112000000Y-105000000D03*\n%TD*%\n"
        "D12*\nX102000000Y-105000000D03*\nD13*\nX118000000Y-110000000D03*\nD14*\nX124000000Y-110000000D03*\n"
        "D15*\n%TO.N,GND*%\nX105000000Y-105000000D02*\nX102000000Y-105000000D01*\n%TD*%\n%TO.N,/SIG*%\nX107000000Y-105000000D02*\nG75*\nG03*\nX112000000Y-105000000I2500000J0D01*\nG01*\n%TD*%\nM02*\n"
    )
    b_cu = (
        KICAD_HEADER.format(function="Copper,L2,Bot")
        + "%TA.AperFunction,ComponentPad*%\n%ADD10O,2.600000X1.600000*%\n%TD*%\n%TA.AperFunction,ComponentPad*%\n%ADD11C,1.700000*%\n%TD*%\nG04 APERTURE END LIST*\n"
        "G36*\nG01*\nX101000000Y-101000000D02*\nX114000000Y-101000000D01*\nX114000000Y-119000000D01*\nX101000000Y-119000000D01*\nX101000000Y-101000000D01*\nG37*\n"
        "D10*\nX118000000Y-110000000D03*\nD11*\nX124000000Y-110000000D03*\nM02*\n"
    )
    edge = (
        KICAD_HEADER.format(function="Profile,NP")
        + "%TA.AperFunction,Profile*%\n%ADD10C,0.100000*%\n%TD*%\nG04 APERTURE END LIST*\nD10*\n"
        "X102000000Y-100000000D02*\nX128000000Y-100000000D01*\nG75*\nG02*\nX130000000Y-102000000I0J-2000000D01*\nG01*\nX130000000Y-118000000D01*\n"
        "G02*\nX128000000Y-120000000I-2000000J0D01*\nG01*\nX102000000Y-120000000D01*\nG02*\nX100000000Y-118000000I0J2000000D01*\nG01*\nX100000000Y-102000000D01*\n"
        "G02*\nX102000000Y-100000000I2000000J0D01*\nG01*\nM02*\n"
    )
    paste = (
        KICAD_HEADER.format(function="Paste,Top")
        + KICAD_MACROS
        + "%ADD10RoundRect,0.225000X-0.425000X0.237500X0.425000X0.237500X0.425000X-0.237500X-0.425000X-0.237500X0*%\n%ADD11RotRect,0.900000X0.500000X45.000000*%\n"
        "D10*\nX105000000Y-105000000D03*\nX107000000Y-105000000D03*\nD11*\nX112000000Y-105000000D03*\nM02*\n"
    )
    drill_header = "M48\n; DRILL file {{KiCad 7.0.9}} date 2024-01-01\n; FORMAT={{-:-/ absolute / metric / decimal}}\n; #@! TF.GenerationSoftware,Kicad,Pcbnew,7.0.9\n; #@! TF.FileFunction,{kind}\nFMAT,2\nMETRIC\n"
    pth = (
        drill_header.format(kind="Plated,1,2,PTH")
        + "; #@! TA.AperFunction,Plated,PTH,ViaDrill\nT1C0.400\n; #@! TA.AperFunction,Plated,PTH,ComponentDrill\nT2C0.800\n; #@! TA.AperFunction,Plated,PTH,ComponentDrill\nT3C1.000\n%\nG90\nG05\n"
        "T1\nX102.0Y-105.0\nT2\nG00X117.5Y-110.0\nM15\nG01X118.5Y-110.0\nM16\nG05\nT3\nX124.0Y-110.0\nT0\nM30\n"
    )
    npth = drill_header.format(kind="NonPlated,1,2,NPTH") + "; #@! TA.AperFunction,NonPlated,NPTH,ComponentDrill\nT1C3.200\n%\nG90\nG05\nT1\nX125.0Y-104.0\nT0\nM30\n"
    return {
        "proj-F_Cu.gbr": f_cu, "proj-B_Cu.gbr": b_cu, "proj-Edge_Cuts.gbr": edge, "proj-F_Paste.gbr": paste,
        "proj-PTH.drl": pth, "proj-NPTH.drl": npth, "proj-job.gbrjob": '{"Header": {}}',
    }  # fmt: skip


TSCIRCUIT_PILL = (  # the exporter leaves the '*' off one comment line inside each macro
    "%AMVERTPILL*\n0 Vertical pill (stadium) shape macro*\n0 Parameters:*\n0 $1 = Total width*\n0 $2 = Total height*\n"
    "0 $3 = Circle diameter (equal to width)*\n0 $4 = Circle center offset\n0 21 = Center Line(Exposure, Width, Height, Center X, Center Y, Rotation)*\n"
    "21,1,$1,$2-$3,0.0,0.0,0.0*\n1,1,$3,0.0,0.0-$4*\n1,1,$3,0.0,$4*%\n"
)


class TestMainstreamDialects(GateCase):
    def test_kicad_style_pack_reads_cleanly(self) -> None:
        rep = self.check(kicad_style_pack())
        self.assertOnlyFails(rep)
        self.assertEqual(rep["unsupported"], [])
        self.assertEqual(rep["layers"]["ignored"], ["proj-job.gbrjob"])
        self.assertEqual((rep["board"]["width_mm"], rep["board"]["height_mm"]), (30.0, 20.0))
        self.assertAlmostEqual(rep["board"]["area_mm2"], 600 - (4 - math.pi) * 4, delta=0.01)
        dr = rep["drills"]
        self.assertEqual((dr["total"], dr["vias"], dr["component_holes"], dr["npth"], dr["slots"]), (4, 1, 2, 1, 1))
        self.assertAlmostEqual(dr["min_via_annular"]["annular_mm"], 0.2, places=2)
        self.assertAlmostEqual(dr["min_pth_annular"]["annular_mm"], 0.35, places=2)
        self.assertEqual(rep["connected_copper_groups"], 4)  # GND + pour, SIG, oval pad pair, round pad pair
        self.assertEqual(rep["paste"]["F_Paste"]["aperture_count"], 3)

    def test_slot_turned_against_its_pad_is_a_breakout(self) -> None:
        pack = kicad_style_pack()
        pack["proj-B_Cu.gbr"] = pack["proj-B_Cu.gbr"].replace("%ADD10O,2.600000X1.600000*%", "%ADD10O,1.600000X2.600000*%")
        rep = self.check(pack)
        self.assertOnlyFails(rep, "drill_breakout", "pth_annular_ring")
        self.assertGate(rep, "drill_breakout", "FAIL", "B_Cu (117.5, -110.0)")

    def test_tscircuit_macro_with_unterminated_comment_line(self) -> None:
        g = geom(TSCIRCUIT_PILL + "%ADD54VERTPILL,1.199998X1.799996X1.199998X0.299999*%\nD54*\nX0Y0D03*\n")
        self.assertEqual(tuple(round(v, 2) for v in g.bounds), (-0.6, -0.9, 0.6, 0.9))


def netlist_board(folder: str, *, bridge: bool = False, cut: bool = False, wrong_via: bool = False, drop_paste: bool = False) -> tuple[str, str]:
    """A 20 x 12 mm 2-layer board with nets A, B, GND (bottom pour), plus a module whose second ground pad is only joined internally."""
    pads = {  # label -> (x, y)
        "R1.pin1": (4, 4), "R1.pin2": (8, 4), "R2.pin1": (4, 8), "R2.pin2": (8, 8),
        "J1.pin1": (14, 4), "J1.pin2": (14, 8), "U1.GND1": (17, 3), "U1.GND2": (17, 9),
    }  # fmt: skip
    f_cu = flashes("R,1.0X1.0", list(pads.values())) + flashes("C,0.8", [(4, 6)], 11)
    f_cu += stroke([(4, 4), (4, 8)], dcode=20) + stroke([(8, 8), (14, 8)], dcode=21)
    if not cut:
        f_cu += stroke([(8, 4), (14, 4)], dcode=22)
    if bridge:
        f_cu += stroke([(11, 4), (11, 8)], dcode=23)
    pour = "G36*\nX1000000Y1000000D02*\nX19000000Y1000000D01*\nX19000000Y11000000D01*\nX1000000Y11000000D01*\nX1000000Y1000000D01*\nG37*\n"
    vias = [(4, 6), (17, 3)] + ([(14, 8)] if wrong_via else [])
    paste_at = [p for name, p in pads.items() if not (drop_paste and name == "J1.pin2")]
    pack = write_pack(
        os.path.join(folder, "pack"),
        {
            "F_Cu.gbr": gbr(f_cu, header="%TF.FileFunction,Copper,L1,Top*%\n" + HDR),
            "B_Cu.gbr": gbr(pour, header="%TF.FileFunction,Copper,L2,Bot*%\n" + HDR),
            "F_Paste.gbr": gbr(flashes("R,0.9X0.9", paste_at), header="%TF.FileFunction,Paste,Top*%\n" + HDR),
            "Edge_Cuts.gbr": edge_file(20.0, 12.0),
            "drill.drl": drl("T1\n" + "".join(f"X{x:.1f}Y{y:.1f}\n" for x, y in vias)),
            "bom.csv": "Designator\nR1\n",
        },
    )
    circuit: list[dict] = [{"type": "source_net", "source_net_id": "net_gnd", "name": "GND"}]
    for comp in ("R1", "R2", "J1", "U1"):
        circuit.append({"type": "source_component", "source_component_id": f"sc_{comp}", "name": comp})
        circuit.append({"type": "pcb_component", "pcb_component_id": f"pc_{comp}", "source_component_id": f"sc_{comp}"})
    for i, (label, (x, y)) in enumerate(pads.items()):
        comp, port = label.split(".")
        circuit.append({"type": "source_port", "source_port_id": f"sp_{label}", "name": port, "pin_number": i % 2 + 1, "source_component_id": f"sc_{comp}"})
        circuit.append({"type": "pcb_port", "pcb_port_id": f"pp_{label}", "source_port_id": f"sp_{label}", "pcb_component_id": f"pc_{comp}"})
        circuit.append({"type": "pcb_smtpad", "pcb_smtpad_id": f"pad_{label}", "shape": "rect", "x": x, "y": y, "width": 1.0, "height": 1.0, "layer": "top", "pcb_port_id": f"pp_{label}", "pcb_component_id": f"pc_{comp}"})
    circuit.append({"type": "pcb_smtpad", "pcb_smtpad_id": "fiducial", "shape": "circle", "x": 4, "y": 6, "radius": 0.4, "layer": "top"})
    traces = [(["sp_R1.pin2", "sp_J1.pin1"], []), (["sp_R2.pin2", "sp_J1.pin2"], []), (["sp_R1.pin1"], ["net_gnd"]), (["sp_R2.pin1"], ["net_gnd"]), (["sp_U1.GND1"], ["net_gnd"])]
    for i, (ports, nets) in enumerate(traces):
        circuit.append({"type": "source_trace", "source_trace_id": f"st_{i}", "connected_source_port_ids": ports, "connected_source_net_ids": nets})
    circuit.append({"type": "source_component_internal_connection", "source_component_id": "sc_U1", "source_port_ids": ["sp_U1.GND1", "sp_U1.GND2"]})
    path = os.path.join(folder, "board.circuit.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(circuit, f)
    return pack, path


class TestNetlist(GateCase):
    def run_board(self, **mutation) -> dict:
        with tempfile.TemporaryDirectory() as td:
            pack, circuit = netlist_board(td, **mutation)
            return check_gerbers(pack, netlist_path=circuit)

    def test_clean_board_passes_outright(self) -> None:
        rep = self.run_board()
        self.assertEqual(rep["overall_status"], "PASS", json.dumps(rep["gates"], indent=1))
        self.assertTrue(rep["shorts_opens_checked"])
        self.assertEqual(rep["connected_copper_groups"], 4)
        nl = rep["netlist"]
        self.assertEqual((nl["pads"], nl["nets"], nl["single_pad_nets"], nl["unported_pads"]), (9, 3, 1, 1))
        self.assertEqual((nl["shorts"], nl["opens"], nl["pads_without_copper"], nl["paste_missing"]), ([], [], [], []))
        self.assertEqual(nl["joined_only_inside_component"][0]["pads"][0]["pad"], "U1.GND2")
        self.assertEqual(nl["joined_only_inside_component"][0]["joined_to"], "GND")
        self.assertEqual(nl["paste_checked_pads"], 8)
        self.assertGate(rep, "netlist", "PASS", "0 short(s), 0 open(s)", "joined to their net only inside a component")

    def test_bridge_between_two_nets_is_a_short_with_pad_names(self) -> None:
        rep = self.run_board(bridge=True)
        self.assertOnlyFails(rep, "netlist")
        short = rep["netlist"]["shorts"][0]
        named = {p["pad"] for n in short["nets"] for p in n["pads"]}
        self.assertEqual(named, {"R1.pin2", "J1.pin1", "R2.pin2", "J1.pin2"})
        self.assertEqual({(p["x_mm"], p["y_mm"]) for n in short["nets"] for p in n["pads"]}, {(8.0, 4.0), (14.0, 4.0), (8.0, 8.0), (14.0, 8.0)})
        self.assertGate(rep, "netlist", "FAIL", "SHORT", "1 short(s), 0 open(s)")
        self.assertEqual(rep["connected_copper_groups"], 3)

    def test_cut_trace_is_an_open_with_both_pieces(self) -> None:
        rep = self.run_board(cut=True)
        self.assertOnlyFails(rep, "netlist")
        pieces = rep["netlist"]["opens"][0]["pieces"]
        self.assertEqual(sorted(p["pads"][0]["pad"] for p in pieces), ["J1.pin1", "R1.pin2"])
        self.assertGate(rep, "netlist", "FAIL", "OPEN", "2 separate copper pieces", "0 short(s), 1 open(s)")

    def test_via_into_the_wrong_plane_is_a_short_to_that_net(self) -> None:
        rep = self.run_board(wrong_via=True)
        self.assertOnlyFails(rep, "netlist")
        nets = {n["net"] for n in rep["netlist"]["shorts"][0]["nets"]}
        self.assertIn("GND", nets)
        self.assertEqual(len(nets), 2)
        self.assertGate(rep, "netlist", "FAIL", "SHORT", "GND", "J1.pin2")
        self.assertEqual(rep["gates"]["drill_breakout"]["status"], "PASS")

    def test_missing_paste_on_a_component_pad_fails(self) -> None:
        rep = self.run_board(drop_paste=True)
        self.assertOnlyFails(rep, "paste_coverage")
        self.assertGate(rep, "paste_coverage", "FAIL", "J1.pin2 at (14.0, 8.0)", "1 of 8")
        with tempfile.TemporaryDirectory() as td:
            pack, circuit = netlist_board(td, drop_paste=True)
            skipped = check_gerbers(pack, netlist_path=circuit, check_paste_coverage=False)
        self.assertGate(skipped, "paste_coverage", "WARN", "NOT CHECKED")
        self.assertEqual(skipped["overall_status"], "WARN")

    def test_pad_with_no_copper_and_unreadable_netlists_fail(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pack, circuit = netlist_board(td)
            with open(circuit, encoding="utf-8") as f:
                data = json.load(f)
            for e in data:
                if e.get("pcb_smtpad_id") == "pad_J1.pin2":
                    e["x"], e["y"] = 17.0, 6.0
            with open(circuit, "w", encoding="utf-8") as f:
                json.dump(data, f)
            rep = check_gerbers(pack, netlist_path=circuit)
            self.assertGate(rep, "netlist", "FAIL", "NO COPPER under J1.pin2 at (17.0, 6.0)")
            with open(circuit, "w", encoding="utf-8") as f:
                f.write('{"not": "a circuit"}')
            self.assertGate(check_gerbers(pack, netlist_path=circuit), "netlist", "FAIL", "could not be read")
            self.assertGate(check_gerbers(pack, netlist_path=os.path.join(td, "missing.json")), "netlist", "FAIL", "could not be read")


class TestCli(unittest.TestCase):
    def run_cli(self, *args: str) -> subprocess.CompletedProcess:
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        return subprocess.run([sys.executable, os.path.join(HERE, "gerber_check.py"), *args], capture_output=True, text=True, env=env)

    def test_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pack, circuit = netlist_board(td)
            full = self.run_cli(pack, "--netlist", circuit)
            self.assertEqual(full.returncode, 0, full.stdout + full.stderr)
            self.assertIn("PCB GERBER CHECK: PASS", full.stdout)
            self.assertIn("Connected copper groups: 4", full.stdout)

            plain = self.run_cli(pack)
            self.assertEqual(plain.returncode, 3)
            self.assertIn("PCB GERBER CHECK: WARN", plain.stdout)
            self.assertIn("Shorts and opens: NOT CHECKED", plain.stdout)
            self.assertNotIn(" nets", plain.stdout.replace("netlist", ""))
            self.assertEqual(self.run_cli(pack, "--fail-on-warn").returncode, 1)

            bridged, circuit2 = netlist_board(os.path.join(td, "bridged"), bridge=True)
            self.assertEqual(self.run_cli(bridged).returncode, 3)
            shorted = self.run_cli(bridged, "--netlist", circuit2)
            self.assertEqual(shorted.returncode, 1)
            self.assertIn("SHORT", shorted.stdout)

            os.remove(os.path.join(pack, "Edge_Cuts.gbr"))
            self.assertEqual(self.run_cli(pack, "--netlist", circuit).returncode, 1)
            self.assertEqual(self.run_cli(os.path.join(td, "nowhere")).returncode, 2)
            self.assertEqual(self.run_cli(bridged, "--drill-format", "banana").returncode, 2)

    def test_zip_input_json_output_and_render(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pack, circuit = netlist_board(td)
            archive = os.path.join(td, "board.gerbers.zip")
            with zipfile.ZipFile(archive, "w") as zf:
                for fn in os.listdir(pack):
                    zf.write(os.path.join(pack, fn), arcname=fn)
            png, svg = os.path.join(td, "out", "overview.png"), os.path.join(td, "overview.svg")
            res = self.run_cli(archive, "--netlist", circuit, "--json", "--render", png)
            self.assertEqual(res.returncode, 0, res.stderr)
            data = json.loads(res.stdout)
            self.assertEqual(data["overall_status"], "PASS")
            self.assertEqual(data["connected_copper_groups"], 4)
            self.assertEqual(data["layers"]["ignored"], ["bom.csv"])
            self.assertGreater(os.path.getsize(png), 1000)
            self.assertEqual(self.run_cli(archive, "--render", svg).returncode, 3)
            with open(svg, encoding="utf-8") as f:
                self.assertIn("<svg", f.read())

    def test_wrapper_reports_a_missing_venv(self) -> None:
        env = {**os.environ, "HARNESS_GERBER_VENV": os.path.join(tempfile.gettempdir(), "no-such-gerber-venv")}
        env.pop("HARNESS_GERBER_PYTHON", None)
        res = subprocess.run([os.path.join(HERE, "gerber-check"), "x"], capture_output=True, text=True, env=env)
        self.assertEqual(res.returncode, 127)
        self.assertIn("setup.sh", res.stderr)


if __name__ == "__main__":
    unittest.main()
