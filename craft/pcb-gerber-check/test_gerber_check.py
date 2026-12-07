"""Automated unit and integration tests for the EDA-agnostic PCB Gerber verifier."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile

from PIL import Image

GERBER_DIR = os.path.dirname(os.path.abspath(__file__))
CLI_BIN = os.path.join(GERBER_DIR, "gerber-check")
if GERBER_DIR not in sys.path:
    sys.path.insert(0, GERBER_DIR)

from gerber_check import check_gerbers, parse_excellon, parse_gerber

HSM_LEAK_ZIP = os.path.expanduser("~/Developer/homesodamachine/hardware/pcb/leak-stick/out/leak-stick.gerbers.zip")
HSM_PCBA_ZIP = os.path.expanduser("~/Developer/homesodamachine/hardware/pcb/pcba/out/pcba.gerbers.zip")


def _mm(v: float) -> str:
    """Format mm coordinate into RS-274X 4.6 integer format."""
    return str(int(round(v * 1_000_000)))


def _make_board_bundle(
    out_dir: str,
    *,
    f_cu_body: str,
    b_cu_body: str = "",
    f_paste_body: str = "",
    drill_body: str = "",
    npth_body: str = "",
    width_mm: float = 20.0,
    height_mm: float = 10.0,
) -> str:
    hdr = "%FSLAX46Y46*%\n%MOMM*%\nG01*\n%LPD*%\nG75*\n"
    edge = (
        "%TF.FileFunction,Profile,NP*%\n"
        + hdr
        + "%ADD10C,0.050000*%\nD10*\n"
        + f"X{_mm(0)}Y{_mm(0)}D02*\n"
        + f"X{_mm(width_mm)}Y{_mm(0)}D01*\n"
        + f"X{_mm(width_mm)}Y{_mm(height_mm)}D01*\n"
        + f"X{_mm(0)}Y{_mm(height_mm)}D01*\n"
        + f"X{_mm(0)}Y{_mm(0)}D01*\nM02*\n"
    )
    with open(os.path.join(out_dir, "Edge_Cuts.gbr"), "w", encoding="utf-8") as f:
        f.write(edge)
    with open(os.path.join(out_dir, "F_Cu.gbr"), "w", encoding="utf-8") as f:
        f.write("%TF.FileFunction,Copper,L1,Top*%\n" + hdr + f_cu_body + "\nM02*\n")
    if b_cu_body:
        with open(os.path.join(out_dir, "B_Cu.gbr"), "w", encoding="utf-8") as f:
            f.write("%TF.FileFunction,Copper,L2,Bot*%\n" + hdr + b_cu_body + "\nM02*\n")
    if f_paste_body:
        with open(os.path.join(out_dir, "F_Paste.gbr"), "w", encoding="utf-8") as f:
            f.write("%TF.FileFunction,Paste,Top*%\n" + hdr + f_paste_body + "\nM02*\n")
    if drill_body:
        with open(os.path.join(out_dir, "drill.drl"), "w", encoding="utf-8") as f:
            f.write("M48\nMETRIC\n" + drill_body + "\nM30\n")
    if npth_body:
        with open(os.path.join(out_dir, "drill_npth.drl"), "w", encoding="utf-8") as f:
            f.write("M48\n; NonPlated NPTH\nMETRIC\n" + npth_body + "\nM30\n")
    return out_dir


class TestSyntheticGerbers(unittest.TestCase):
    def test_clean_two_net_board_passes(self) -> None:
        # Two 1.0x1.0 mm pads on F_Cu centered at (5,5) and (7,5) -> 1.0 mm gap; PTH at (5,5) connects F_Cu to B_Cu pad.
        f_cu = (
            "%ADD10R,1.000000X1.000000*%\n"
            "%ADD11C,0.800000*%\n"
            f"D10*\nX{_mm(5)}Y{_mm(5)}D03*\nX{_mm(7)}Y{_mm(5)}D03*\n"
        )
        b_cu = (
            "%ADD11C,0.800000*%\n"
            f"D11*\nX{_mm(5)}Y{_mm(5)}D03*\n"
        )
        paste = (
            "%ADD10R,0.900000X0.900000*%\n"
            f"D10*\nX{_mm(5)}Y{_mm(5)}D03*\nX{_mm(7)}Y{_mm(5)}D03*\n"
        )
        drl = "T1C0.300\n%\nT1\nX5.000Y5.000\n"
        with tempfile.TemporaryDirectory() as td:
            _make_board_bundle(td, f_cu_body=f_cu, b_cu_body=b_cu, f_paste_body=paste, drill_body=drl)
            png_out = os.path.join(td, "overview.png")
            svg_out = os.path.join(td, "overview.svg")
            rep = check_gerbers(td, min_clearance_mm=0.127, render_path=png_out)
            self.assertEqual(rep["overall_status"], "PASS", json.dumps(rep["gates"], indent=2))
            self.assertEqual(rep["board"]["width_mm"], 20.0)
            self.assertEqual(rep["board"]["height_mm"], 10.0)
            # 3 islands total (2 on F_Cu + 1 on B_Cu), PTH merges (5,5) top+bottom -> 2 connected nets!
            self.assertEqual(rep["total_copper_islands"], 3)
            self.assertEqual(rep["connected_nets"], 2)
            self.assertAlmostEqual(rep["clearances"]["min_inter_net_mm"], 1.0, places=3)
            # Annular ring on B_Cu (0.8mm circle pad around 0.3mm drill) = 0.25 mm
            self.assertAlmostEqual(rep["drills"]["min_annular_ring_mm"], 0.25, places=2)
            self.assertEqual(rep["paste"]["F_Paste"]["outside_copper_count"], 0)
            with Image.open(png_out) as im:
                self.assertGreater(im.size[0], 400)
            check_gerbers(td, render_path=svg_out)
            with open(svg_out, encoding="utf-8") as f:
                self.assertIn("<svg", f.read())

    def test_deliberate_clearance_violation_fails_with_exact_coords(self) -> None:
        # Two 1.0 mm circular pads centered at x=4.0 and x=5.05 -> unique tightest 0.05 mm gap at (4.525, 5.0)
        f_cu = (
            "%ADD10C,1.000000*%\n"
            f"D10*\nX{_mm(4.0)}Y{_mm(5.0)}D03*\nX{_mm(5.05)}Y{_mm(5.0)}D03*\n"
        )
        with tempfile.TemporaryDirectory() as td:
            _make_board_bundle(td, f_cu_body=f_cu)
            rep = check_gerbers(td, min_clearance_mm=0.127)
            self.assertEqual(rep["overall_status"], "FAIL")
            self.assertEqual(rep["gates"]["copper_clearance"]["status"], "FAIL")
            self.assertAlmostEqual(rep["clearances"]["min_inter_net_mm"], 0.05, places=3)
            tp = rep["clearances"]["per_layer"]["F_Cu"]["tightest_point_mm"]
            self.assertAlmostEqual(tp["x_mm"], 4.525, places=3)
            self.assertAlmostEqual(tp["y_mm"], 5.0, places=3)

    def test_copper_bridge_merges_nets_and_reduces_island_count(self) -> None:
        # Same two pads as clean board, bridged by a 0.25 mm trace -> collapses 2 nets down to 1!
        f_cu = (
            "%ADD10R,1.000000X1.000000*%\n"
            "%ADD12C,0.250000*%\n"
            f"D10*\nX{_mm(5.0)}Y{_mm(5.0)}D03*\nX{_mm(7.0)}Y{_mm(5.0)}D03*\n"
            f"D12*\nX{_mm(5.0)}Y{_mm(5.0)}D02*\nX{_mm(7.0)}Y{_mm(5.0)}D01*\n"
        )
        with tempfile.TemporaryDirectory() as td:
            _make_board_bundle(td, f_cu_body=f_cu)
            rep = check_gerbers(td, min_clearance_mm=0.127)
            self.assertEqual(rep["connected_nets"], 1)
            self.assertEqual(rep["total_copper_islands"], 1)

    def test_clear_polarity_lpc_cutout_isolates_pad_from_pour(self) -> None:
        # Dark copper pour (2..18 x 2..8), clear-polarity 2.0x2.0 mm cutout at (10,5), dark 1.0x1.0 mm pad at (10,5).
        # Exact clearance between pad and pour = (2.0 - 1.0) / 2 = 0.50 mm, and 2 distinct nets!
        f_cu = (
            "%ADD10R,16.000000X6.000000*%\n"
            "%ADD11R,2.000000X2.000000*%\n"
            "%ADD12R,1.000000X1.000000*%\n"
            "%LPD*%\n"
            f"D10*\nX{_mm(10.0)}Y{_mm(5.0)}D03*\n"
            "%LPC*%\n"
            f"D11*\nX{_mm(10.0)}Y{_mm(5.0)}D03*\n"
            "%LPD*%\n"
            f"D12*\nX{_mm(10.0)}Y{_mm(5.0)}D03*\n"
        )
        with tempfile.TemporaryDirectory() as td:
            _make_board_bundle(td, f_cu_body=f_cu)
            rep = check_gerbers(td, min_clearance_mm=0.127)
            self.assertEqual(rep["overall_status"], "PASS")
            self.assertEqual(rep["connected_nets"], 2)
            self.assertAlmostEqual(rep["clearances"]["min_inter_net_mm"], 0.5, places=3)

    def test_arcs_obrounds_macros_inches_and_g85_slots(self) -> None:
        # Inch file with obround, polygon, macro, and circular arc G03
        gbr = (
            "%FSLAX24Y24*%\n%MOIN*%\n%LPD*%\nG75*\n"
            "%AMTESTPILL*\n0 comment line*\n21,1,$1,$2,0,0,0*\n1,1,$2,-$1/2,0*\n1,1,$2,$1/2,0*%\n"
            "%ADD10O,0.1000X0.0500*%\n"
            "%ADD11P,0.0800X6X0*%\n"
            "%ADD12TESTPILL,0.1000X0.0400*%\n"
            "%ADD13C,0.0100*%\n"
            "D10*\nX0100Y0100D03*\n"
            "D11*\nX0300Y0100D03*\n"
            "D12*\nX0500Y0100D03*\n"
            "D13*\nX0100Y0300D02*\nG03*\nX0200Y0400I0100J0000D01*\nG01*\n"
            "M02*\n"
        )
        parsed = parse_gerber(gbr)
        self.assertFalse(parsed["geom"].is_empty)
        self.assertGreater(parsed["geom"].area, 5.0)  # in mm^2

        # Excellon with both inline and continuation G85 slots
        drl = "M48\nMETRIC\nT1C0.800\n%\nT1\nX1.0Y2.0\nG85X3.0Y2.0\nX5.0Y2.0G85X7.0Y2.0\nM30\n"
        hits = parse_excellon(drl)
        self.assertEqual(len(hits), 2)
        self.assertTrue(all(h.is_slot for h in hits))
        self.assertAlmostEqual(hits[0].x, 1.0)
        self.assertAlmostEqual(hits[0].x2, 3.0)
        self.assertAlmostEqual(hits[1].x, 5.0)
        self.assertAlmostEqual(hits[1].x2, 7.0)

    def test_paste_outside_copper_and_npth_collision_flagged(self) -> None:
        f_cu = f"%ADD10R,1.000000X1.000000*%\nD10*\nX{_mm(5.0)}Y{_mm(5.0)}D03*\n"
        paste = f"%ADD10R,0.800000X0.800000*%\nD10*\nX{_mm(15.0)}Y{_mm(5.0)}D03*\n"  # floating paste!
        npth = "T1C0.600\n%\nT1\nX5.000Y5.000\n"  # NPTH straight through copper pad!
        with tempfile.TemporaryDirectory() as td:
            _make_board_bundle(td, f_cu_body=f_cu, f_paste_body=paste, npth_body=npth)
            rep = check_gerbers(td)
            self.assertEqual(rep["overall_status"], "FAIL")
            self.assertEqual(rep["gates"]["npth_clearance"]["status"], "FAIL")
            self.assertEqual(rep["gates"]["paste_to_pad"]["status"], "WARN")
            self.assertEqual(rep["paste"]["F_Paste"]["outside_copper_count"], 1)

    def test_zip_archive_and_cli_exit_codes(self) -> None:
        f_cu = (
            "%ADD10R,1.000000X1.000000*%\n"
            f"D10*\nX{_mm(5.0)}Y{_mm(5.0)}D03*\nX{_mm(7.0)}Y{_mm(5.0)}D03*\n"
        )
        with tempfile.TemporaryDirectory() as td:
            board_dir = os.path.join(td, "src")
            os.makedirs(board_dir)
            _make_board_bundle(board_dir, f_cu_body=f_cu)
            zp = os.path.join(td, "board.gerbers.zip")
            with zipfile.ZipFile(zp, "w") as zf:
                for fn in os.listdir(board_dir):
                    zf.write(os.path.join(board_dir, fn), arcname=fn)
            res = subprocess.run([CLI_BIN, zp, "--json"], capture_output=True, text=True, check=True)
            data = json.loads(res.stdout)
            self.assertEqual(data["overall_status"], "PASS")
            self.assertEqual(data["connected_nets"], 2)


class TestRealProductionGerbers(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(HSM_LEAK_ZIP), "Local 2-layer production Gerber zip not present")
    def test_real_two_layer_board_smoke(self) -> None:
        rep = check_gerbers(HSM_LEAK_ZIP, min_clearance_mm=0.127)
        self.assertEqual(rep["overall_status"], "PASS")
        self.assertEqual(rep["copper_layers"], ["F_Cu", "B_Cu"])
        self.assertGreater(rep["connected_nets"], 5)
        self.assertGreaterEqual(rep["clearances"]["min_inter_net_mm"], 0.127)
        self.assertEqual(rep["paste"]["F_Paste"]["outside_copper_count"], 0)

    @unittest.skipUnless(os.path.exists(HSM_PCBA_ZIP), "Local 4-layer production Gerber zip not present")
    def test_real_four_layer_board_smoke(self) -> None:
        rep = check_gerbers(HSM_PCBA_ZIP, min_clearance_mm=0.127)
        self.assertIn(rep["overall_status"], ("PASS", "WARN"))
        self.assertEqual(rep["copper_layers"], ["F_Cu", "In1_Cu", "In2_Cu", "B_Cu"])
        self.assertGreater(rep["connected_nets"], 50)
        self.assertGreaterEqual(rep["clearances"]["min_inter_net_mm"], 0.127)
        self.assertEqual(rep["drills"]["slots"], 4)
        self.assertEqual(rep["drills"]["annular_breakouts"], [])
        self.assertEqual(rep["paste"]["F_Paste"]["outside_copper_count"], 0)


if __name__ == "__main__":
    unittest.main()
