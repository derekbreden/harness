#!/usr/bin/env python3
"""Tests for visual-proof: rendered pixels at known coordinates, exact diff counts, and every gate."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

MODULE_DIR = Path(__file__).resolve().parent
CLI = MODULE_DIR / "visual-proof"
sys.path.insert(0, str(MODULE_DIR))

import visual_proof as vp  # noqa: E402

GENERIC_CMYK = Path("/System/Library/ColorSync/Profiles/Generic CMYK Profile.icc")


def build_minimal_pdf(pages: list[tuple[tuple[float, float], bytes, bool]]) -> bytes:
    """Build a valid minimal PDF 1.4 with optional unembedded Helvetica font per page."""
    objs: list[bytes] = []
    # Obj 1: Catalog, Obj 2: Pages, Obj 3: unembedded Helvetica font
    objs.append(b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n")
    page_obj_ids = [4 + 2 * i for i in range(len(pages))]
    kids = " ".join(f"{pid} 0 R" for pid in page_obj_ids).encode()
    objs.append(b"2 0 obj << /Type /Pages /Kids [" + kids + f"] /Count {len(pages)} >> endobj\n".encode())
    objs.append(b"3 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n")

    for i, ((w_pt, h_pt), stream, use_font) in enumerate(pages):
        pid = 4 + 2 * i
        cid = pid + 1
        res = b"/Resources << /Font << /F1 3 0 R >> >>" if use_font else b"/Resources << >>"
        objs.append(
            f"{pid} 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 {w_pt} {h_pt}] "
            f"/CropBox [0 0 {w_pt} {h_pt}] ".encode()
            + res
            + f" /Contents {cid} 0 R >> endobj\n".encode()
        )
        objs.append(
            f"{cid} 0 obj << /Length {len(stream)} >>\nstream\n".encode()
            + stream
            + b"\nendstream\nendobj\n"
        )

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for o in objs:
        offsets.append(len(out))
        out.extend(o)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode())
    out.extend(
        f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    )
    return bytes(out)


def flat_page(rgb: str, size: float = 630.0) -> tuple[tuple[float, float], bytes, bool]:
    return ((size, size), f"{rgb} rg 0 0 {size:g} {size:g} re f".encode(), False)


def make_synthetic_card(w: int, h: int, bg: tuple[int, int, int], fg: tuple[int, int, int]) -> Image.Image:
    im = Image.new("RGB", (w, h), bg)
    d = ImageDraw.Draw(im)
    d.rectangle((w // 6, h // 5, w * 5 // 6, h * 4 // 5), fill=fg)
    d.ellipse((w // 3, h // 3, w * 2 // 3, h * 2 // 3), fill=(250, 250, 250))
    return im


def is_red(px: tuple[int, ...]) -> bool:
    return px[0] > 200 and px[1] < 120 and px[2] < 120


def is_amber(px: tuple[int, ...]) -> bool:
    return px[0] > 200 and 110 < px[1] < 210 and px[2] < 110


def is_green(px: tuple[int, ...]) -> bool:
    return px[1] > 150 and px[1] - px[0] > 60 and px[1] - px[2] > 40


def is_magenta_tint(px: tuple[int, ...]) -> bool:
    return px[0] - px[1] > 20 and px[2] - px[1] > 8


class CliCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="test_vp_")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([str(CLI), *args], capture_output=True, text=True, check=False)

    def assert_one_line_error(self, res: subprocess.CompletedProcess[str], needle: str) -> None:
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertNotIn("Traceback", res.stderr)
        self.assertIn(needle, res.stderr)
        self.assertTrue(res.stderr.strip().splitlines()[-1].startswith("visual-proof:"), res.stderr)


# ---------------------------------------------------------------------------
# Overlay geometry: pixels at known coordinates
# ---------------------------------------------------------------------------
class OverlayGeometryTests(unittest.TestCase):
    def test_yt_thumb_pill_zone_sits_bottom_right(self):
        out = vp.overlay_yt_thumb(Image.new("RGB", (1280, 720), (128, 128, 128)))
        # Zone is x 986..1248, y 569..691 on a 1280x720 thumbnail.
        inside = out.getpixel((1000, 580))
        self.assertGreater(inside[0] - inside[1], 30, f"pill zone not tinted red at (1000,580): {inside}")
        for clear in ((100, 100), (900, 630), (1000, 500), (1262, 630), (1000, 705)):
            self.assertEqual(out.getpixel(clear), (128, 128, 128), f"overlay leaked outside the pill zone at {clear}")

    def test_yt_banner_safe_box_is_1546_by_423(self):
        out = vp.overlay_yt_banner(Image.new("RGB", (2560, 1440), (128, 128, 128)))
        # Green safe box: x 507..2053, y 508..932 (outline grows inward).
        for edge in ((510, 720), (2050, 720), (1280, 511), (1280, 929)):
            self.assertTrue(is_green(out.getpixel(edge)), f"no green safe-box edge at {edge}: {out.getpixel(edge)}")
        for not_edge in ((83, 720), (2477, 720), (400, 720), (1280, 400), (1280, 720)):
            self.assertFalse(is_green(out.getpixel(not_edge)), f"unexpected green at {not_edge}: {out.getpixel(not_edge)}")

    def render_overlay(self, size: tuple[int, int], page: int, layout: str | None = None, bleed: float = 0.125) -> Image.Image:
        return vp.render_pdf_geometry_overlay(
            Image.new("RGB", size, (255, 255, 255)),
            page=page,
            total_pages=4,
            dpi=100,
            bleed_in=bleed,
            safe_in=0.5,
            gutter_in=0.625,
            binding_side="auto",
            sliver_info={"has_sliver": False},
            layout=layout,
        )

    def test_pdf_overlay_trim_safe_and_gutter_positions(self):
        # 8.75in page at 100 dpi: bleed 12 px, safe 50 px, gutter 62 px; 30 px legend bar on top.
        bar = 30
        odd = self.render_overlay((875, 875), page=1)
        self.assertEqual(odd.size, (875, 875 + bar))
        for edge in ((12, bar + 400), (862, bar + 400), (400, bar + 12), (400, bar + 862)):
            self.assertTrue(is_red(odd.getpixel(edge)), f"trim line is not 0.125in inside the page edge at {edge}")
        self.assertFalse(is_red(odd.getpixel((30, bar + 400))))
        self.assertTrue(is_amber(odd.getpixel((66, bar + 62))), "safe line is not bleed + 0.5in inside the page edge")
        self.assertFalse(is_amber(odd.getpixel((66, bar + 30))), "safe line drawn too close to the edge")
        # Odd page binds on the left: gutter band covers x 12..74.
        self.assertTrue(is_magenta_tint(odd.getpixel((40, bar + 400))), "odd page has no gutter band on its left")
        self.assertEqual(odd.getpixel((835, bar + 400)), (255, 255, 255), "odd page has a gutter band on its right")
        even = self.render_overlay((875, 875), page=2)
        self.assertTrue(is_magenta_tint(even.getpixel((835, bar + 400))), "even page has no gutter band on its right")
        self.assertEqual(even.getpixel((40, bar + 400)), (255, 255, 255), "even page has a gutter band on its left")

    def test_pdf_overlay_spread_gutter_is_full_width_each_side_of_fold(self):
        bar = 30
        spread = self.render_overlay((1725, 875), page=2, layout="spread")
        cx = 1725 // 2
        for dx in (-55, -20, 20, 55):
            self.assertTrue(is_magenta_tint(spread.getpixel((cx + dx, bar + 400))), f"gutter band missing {dx}px from the fold")
        for dx in (-70, 70):
            self.assertEqual(spread.getpixel((cx + dx, bar + 400)), (255, 255, 255), f"gutter band too wide at {dx}px")

    def test_pdf_overlay_without_bleed_draws_no_trim_line(self):
        bar = 30
        trimmed = self.render_overlay((850, 850), page=1, bleed=0.0)
        self.assertFalse(is_red(trimmed.getpixel((12, bar + 400))), "trim line drawn on a page that has no bleed")
        self.assertTrue(is_amber(trimmed.getpixel((54, bar + 50))), "safe line is not 0.5in inside the trimmed page edge")


# ---------------------------------------------------------------------------
# Loader, transparency, squint, thumbnail, heat panel
# ---------------------------------------------------------------------------
class ImagePipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="test_vp_")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def transparent_icon(self, glyph: tuple[int, int, int] = (0, 0, 0)) -> Image.Image:
        icon = Image.new("RGBA", (360, 360), (*glyph, 0))
        ImageDraw.Draw(icon).ellipse((90, 90, 270, 270), fill=(*glyph, 255))
        return icon

    def test_loader_keeps_alpha_and_honours_exif_orientation(self):
        rgba_path = self.root / "icon.png"
        self.transparent_icon().save(rgba_path)
        self.assertEqual(vp.open_image(rgba_path).mode, "RGBA")

        opaque_path = self.root / "opaque.png"
        Image.new("RGBA", (40, 30), (10, 20, 30, 255)).save(opaque_path)
        self.assertEqual(vp.open_image(opaque_path).mode, "RGB")

        rotated = self.root / "rot6.jpg"
        exif = Image.Exif()
        exif[0x0112] = 6
        Image.new("RGB", (600, 400), (200, 200, 200)).save(rotated, exif=exif)
        self.assertEqual(vp.open_image(rotated).size, (400, 600))

        corrupt = self.root / "corrupt.png"
        corrupt.write_text("not an image")
        with self.assertRaises(vp.ProofError):
            vp.open_image(corrupt)

    def test_flatten_shows_transparency_as_checkerboard(self):
        flat = vp.flatten(self.transparent_icon())
        self.assertEqual(flat.mode, "RGB")
        self.assertEqual(flat.getpixel((180, 180)), (0, 0, 0))
        corner = {flat.getpixel((x, y)) for x in range(0, 32, 4) for y in range(0, 32, 4)}
        self.assertEqual(corner, {(vp.CHECKER_LIGHT,) * 3, (vp.CHECKER_DARK,) * 3})
        self.assertEqual(vp.flatten(self.transparent_icon(), vp.MID_GRAY).getpixel((4, 4)), vp.MID_GRAY)

    def test_icon_ladder_pastes_through_alpha_on_light_and_dark(self):
        sheet = vp.render_icon_ladder_sheet([("icon", self.transparent_icon())])
        # 180 px icon sits at (44, 92) on the light strip and (512, 92) on the dark strip.
        self.assertEqual(sheet.getpixel((44 + 3, 92 + 3)), (248, 250, 252), "transparent corner is not the light strip")
        self.assertEqual(sheet.getpixel((512 + 3, 92 + 3)), (15, 17, 22), "transparent corner is not the dark strip")
        self.assertEqual(sheet.getpixel((44 + 90, 92 + 90)), (0, 0, 0))
        self.assertEqual(sheet.getpixel((512 + 90, 92 + 90)), (0, 0, 0))

    def test_circle_mask_keeps_transparency(self):
        sheet = vp.render_circle_mask_sheet([("icon", self.transparent_icon().resize((200, 200)))])
        # Circles sit at (28, 70) on the light half-card and (252, 70) on the dark one: the centre is
        # the glyph, and the transparent ring inside the circle shows the card behind it.
        self.assertEqual(sheet.getpixel((28 + 100, 70 + 100)), (0, 0, 0))
        self.assertEqual(sheet.getpixel((28 + 100, 70 + 12)), (248, 250, 252))
        self.assertEqual(sheet.getpixel((252 + 100, 70 + 12)), (15, 17, 22))

    def test_squint_blur_is_proportional_to_short_side(self):
        def edge_width(w: int, h: int) -> tuple[int, float, int]:
            gray = Image.new("L", (w, h), 0)
            ImageDraw.Draw(gray).rectangle((w // 2, 0, w, h), fill=255)
            blurred, p05, p95, radius = vp.squint_tile(gray, 0.7, None)
            row = np.asarray(blurred)[blurred.height // 2]
            self.assertLess(p05, 5)
            self.assertGreater(p95, 250)
            return int(np.count_nonzero((row > 20) & (row < 235))), radius, blurred.width

        soft_small, radius_small, _ = edge_width(1200, 800)
        soft_large, radius_large, work_w = edge_width(3000, 2000)
        self.assertAlmostEqual(radius_small, 5.6, places=2)
        self.assertAlmostEqual(radius_large, 14.0, places=2)
        self.assertGreaterEqual(soft_small, 6, "squint edge is not blurred")
        self.assertEqual(work_w, 960)
        # Same fraction of the frame is soft whatever the source resolution.
        self.assertAlmostEqual(soft_large / 960, soft_small / 960, delta=0.004)
        _, _, _, fixed = vp.squint_tile(Image.new("L", (1200, 800), 0), 0.7, 3.0)
        self.assertEqual(fixed, 3.0)

    def test_thumbnail_is_exactly_150_wide(self):
        self.assertEqual(vp.make_thumb(Image.new("RGB", (1280, 720), (9, 9, 9))).size, (150, 84))
        self.assertEqual(vp.make_thumb(self.transparent_icon()).size, (150, 150))

    def test_heat_panel_max_pools_and_amplifies(self):
        mag = np.zeros((1500, 2000), dtype=np.int16)
        mag[700, 900] = 50
        panel = np.asarray(vp.heat_panel(mag, Image.new("RGB", (420, 315), (128, 128, 128)), (420, 315), 5.0, 0))
        hot = (panel[:, :, 0] > 200) & (panel[:, :, 1] < 110)
        self.assertGreaterEqual(int(hot.sum()), 4, "one changed pixel is not visible in the heat panel")
        self.assertLessEqual(int(hot.sum()), 25)
        ys, xs = np.nonzero(hot)
        self.assertAlmostEqual(float(xs.mean()), 900 * 420 / 2000, delta=3)
        self.assertAlmostEqual(float(ys.mean()), 700 * 315 / 1500, delta=3)
        # delta 50 at 5x is near the top of the palette; delta 5 at 5x is still in the cool end.
        mag[700, 900] = 5
        cool = np.asarray(vp.heat_panel(mag, Image.new("RGB", (420, 315), (128, 128, 128)), (420, 315), 5.0, 0))
        self.assertEqual(int(((cool[:, :, 0] > 200) & (cool[:, :, 1] < 110)).sum()), 0)
        self.assertGreater(int((cool[:, :, 2] > 200).sum()), 0)

    def test_diff_arrays_counts_exactly_and_compares_alpha(self):
        base = Image.new("RGB", (2000, 1500), (40, 50, 60))
        one = base.copy()
        one.putpixel((900, 700), (40, 95, 60))
        mag, m = vp.diff_arrays(base, one)
        self.assertEqual((m["changed_pixels"], m["total_pixels"], m["max_delta"]), (1, 3_000_000, 45.0))
        self.assertGreater(vp.changed_pct_exact(m), 0)

        rgba = Image.new("RGBA", (40, 30), (200, 10, 10, 255))
        hole = rgba.copy()
        for x in range(10, 20):
            for y in range(10, 20):
                hole.putpixel((x, y), (200, 10, 10, 0))
        _, m = vp.diff_arrays(rgba, hole)
        self.assertEqual(m["changed_pixels"], 100)
        self.assertEqual(m["max_alpha_delta"], 255.0)

        # Black that turns transparent changes nothing but alpha, and still counts.
        black = Image.new("RGBA", (40, 30), (0, 0, 0, 255))
        black.putpixel((0, 0), (0, 0, 0, 0))
        black_hole = black.copy()
        for x in range(10, 20):
            black_hole.putpixel((x, 5), (0, 0, 0, 0))
        _, m = vp.diff_arrays(black, black_hole)
        self.assertEqual((m["changed_pixels"], m["max_alpha_delta"]), (10, 255.0))

        # Colour hidden under fully transparent pixels is not a change.
        hidden = hole.copy()
        for x in range(10, 20):
            for y in range(10, 20):
                hidden.putpixel((x, y), (5, 250, 90, 0))
        _, m = vp.diff_arrays(hole, hidden)
        self.assertEqual(m["changed_pixels"], 0)

        _, m = vp.diff_arrays(Image.new("RGB", (40, 30), (9, 9, 9)), Image.new("RGB", (50, 30), (9, 9, 9)))
        self.assertTrue(m["size_mismatch"])
        self.assertEqual(m["changed_pixels"], 10 * 30)


# ---------------------------------------------------------------------------
# sheet / crops
# ---------------------------------------------------------------------------
class SheetAndCropsTests(CliCase):
    def test_sheet_all_outputs_overlays_and_pdf_input(self):
        img1 = self.root / "hero.png"
        img2 = self.root / "flat.png"
        make_synthetic_card(640, 360, (20, 30, 50), (220, 90, 40)).save(img1)
        Image.new("RGB", (640, 360), (128, 128, 128)).save(img2)

        # Also include a 1-page PDF to verify mixed image + PDF input handling
        pdf_path = self.root / "card.pdf"
        pdf_path.write_bytes(build_minimal_pdf([((200, 120), b"0.1 0.4 0.8 rg 0 0 200 120 re f", False)]))

        out_dir = self.root / "sheet_out"
        res = self.run_cli(
            "sheet",
            str(img1),
            str(img2),
            str(pdf_path),
            "-o",
            str(out_dir),
            "--yt-thumb",
            "--yt-banner",
            "--circle-mask",
            "--icon-ladder",
            "--dpi",
            "72",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["count"], 3)
        for key in ("contact", "squint", "thumb150", "circle_mask", "icon_ladder"):
            p = Path(data["outputs"][key])
            self.assertTrue(p.is_file(), f"missing {key}: {p}")
            with Image.open(p) as im:
                self.assertGreater(im.width, 100)
                self.assertGreater(im.height, 80)

        self.assertTrue((out_dir / "sheet.json").is_file())
        # Hero has a wide tonal range; flat gray has none
        spreads = {item["label"]: item["value_spread"] for item in data["items"]}
        self.assertGreater(spreads["hero.png"], 40.0)
        self.assertAlmostEqual(spreads["flat.png"], 0.0, places=1)
        # Three 150 px thumbs in one row: 14 + 3 * (150 + 16 + 14)
        with Image.open(out_dir / "thumb150.png") as thumbs:
            self.assertEqual(thumbs.width, 554)

        # Explicit gate must exit 2 while still emitting outputs
        gate_out = self.root / "sheet_gate"
        res_gate = self.run_cli("sheet", str(img2), "-o", str(gate_out), "--fail-low-contrast", "40")
        self.assertEqual(res_gate.returncode, 2)
        self.assertTrue((gate_out / "squint.png").is_file())

    def test_sheet_transparent_art_directory_and_skipped_files(self):
        art = self.root / "art"
        art.mkdir()
        icon = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
        ImageDraw.Draw(icon).ellipse((80, 80, 320, 320), fill=(0, 0, 0, 255))
        icon.save(art / "glyph.png")
        (art / "NOTES.md").write_text("not an image")
        (art / ".DS_Store").write_text("hidden")

        res = self.run_cli("sheet", str(art), "-o", str(self.root / "out"), "--fail-low-contrast", "40")
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        item = data["items"][0]
        self.assertTrue(item["has_alpha"])
        # A black glyph on transparency is not "flat": it is measured against mid-gray.
        self.assertGreater(item["value_spread"], 100)
        self.assertEqual([Path(s).name for s in data["skipped_inputs"]], ["NOTES.md"])
        self.assertIn("skipped 1 unsupported file(s): NOTES.md", res.stderr)
        # Contact tile shows the checkerboard where the art is transparent (tile starts at 22,66).
        with Image.open(self.root / "out" / "contact.png") as contact:
            corner = {contact.getpixel((22 + x, 66 + y)) for x in range(2, 40, 4) for y in range(2, 40, 4)}
        self.assertEqual(corner, {(vp.CHECKER_LIGHT,) * 3, (vp.CHECKER_DARK,) * 3})

    def test_sheet_releases_inputs_instead_of_holding_them(self):
        time_bin = Path("/usr/bin/time")
        if not time_bin.is_file():
            self.skipTest("/usr/bin/time not available")
        rng = np.random.default_rng(5)

        def peak_mb(count: int) -> float:
            folder = self.root / f"frames{count}"
            folder.mkdir()
            for i in range(count):
                block = rng.integers(0, 255, (150, 200, 3), dtype=np.uint8).repeat(8, 0).repeat(8, 1)
                Image.fromarray(block).save(folder / f"f_{i:03d}.jpg", quality=85)
            res = subprocess.run(
                [str(time_bin), "-l", str(CLI), "sheet", str(folder), "-o", str(self.root / f"out{count}")],
                capture_output=True,
                text=True,
                check=False,
            )
            match = re.search(r"(\d+)\s+maximum resident set size", res.stderr)
            if res.returncode != 0 or not match:
                self.skipTest("could not read peak memory from /usr/bin/time -l")
            return int(match.group(1)) / 1_048_576

        small, large = peak_mb(4), peak_mb(20)
        # Holding 16 more 1600x1200 images at full size costs 90 MB or more; cell-sized tiles cost about 30.
        self.assertLess(large - small, 60, f"peak memory grew {large - small:.0f} MB for 16 extra images")

    def test_crops_grid_roi_gutter_and_blank_gate(self):
        src = self.root / "detail.png"
        im = Image.new("RGB", (900, 600), (245, 245, 245))
        d = ImageDraw.Draw(im)
        for x in range(0, 900, 30):
            d.line([(x, 0), (x, 600)], fill=(40, 80, 160), width=2)
        d.rectangle((430, 0, 470, 600), fill=(200, 50, 50))
        # Deliberately blank corner patch for blank-gate check
        d.rectangle((0, 0, 120, 120), fill=(255, 255, 255))
        im.save(src)

        out_grid = self.root / "loupe_grid.png"
        json_grid = self.root / "loupe_grid.json"
        res = self.run_cli(
            "crops",
            str(src),
            "-o",
            str(out_grid),
            "--grid",
            "2x2",
            "--crop-size",
            "160",
            "--json",
            str(json_grid),
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(json_grid.read_text(encoding="utf-8"))
        self.assertEqual(data["crop_count"], 4)
        for c in data["crops"]:
            self.assertEqual(c["native_size"], [160, 160])
        self.assertTrue(out_grid.is_file())

        # ROI + gutter combined
        out_gut = self.root / "loupe_gutter.png"
        res2 = self.run_cli(
            "crops",
            str(src),
            "-o",
            str(out_gut),
            "--gutter",
            "--roi",
            "center:350,200,200,150",
            "--crop-size",
            "140",
        )
        self.assertEqual(res2.returncode, 0, res2.stderr)
        data2 = json.loads(res2.stdout)
        # 1 explicit ROI + 5 gutter/edge strips = 6 crops
        self.assertEqual(data2["crop_count"], 6)
        self.assertEqual(data2["crops"][0]["label"], "center")
        self.assertEqual(data2["crops"][0]["box"], [350, 200, 200, 150])
        self.assertEqual(data2["crops"][0]["native_size"], [200, 150])
        self.assertTrue(out_gut.is_file())

        # Blank crop gate trips on pure-white (0,0,100,100) ROI
        out_blank = self.root / "loupe_blank.png"
        res3 = self.run_cli("crops", str(src), "-o", str(out_blank), "--roi", "corner:0,0,100,100", "--fail-blank")
        self.assertEqual(res3.returncode, 2)
        self.assertTrue(out_blank.is_file())

    def test_crops_rejects_out_of_range_roi_and_bad_output(self):
        src = self.root / "detail.png"
        Image.new("RGB", (900, 600), (245, 245, 245)).save(src)
        for roi in ("far:5000,4000,300,200", "edge:800,500,200,200", "neg:-5,0,50,50"):
            res = self.run_cli("crops", str(src), "-o", str(self.root / "x.png"), "--roi", roi)
            self.assert_one_line_error(res, "lies outside the 900x600 image")
        self.assert_one_line_error(self.run_cli("crops", str(src), "-o", str(self.root / "noext")), "needs an image extension")

    def test_bad_inputs_are_one_line_errors(self):
        corrupt = self.root / "corrupt.png"
        corrupt.write_text("not an image")
        self.assert_one_line_error(self.run_cli("sheet", str(corrupt), "-o", str(self.root / "o")), "cannot read image")
        self.assert_one_line_error(self.run_cli("sheet", str(self.root / "nope.png"), "-o", str(self.root / "o")), "does not exist")
        # A usage error is exit 1, never the gate code 2.
        res = self.run_cli("sheet", str(corrupt))
        self.assertEqual(res.returncode, 1)
        self.assertIn("visual-proof:", res.stderr)
        # An output directory that cannot be created is reported the same way.
        good = self.root / "good.png"
        Image.new("RGB", (64, 48), (90, 120, 150)).save(good)
        occupied = self.root / "occupied"
        occupied.write_text("a file, not a directory")
        self.assert_one_line_error(self.run_cli("sheet", str(good), "-o", str(occupied)), "File exists")

    def test_symlink_wrapper_invocation(self):
        link = self.root / "visual-proof-link"
        link.symlink_to(CLI)
        img = self.root / "sample.png"
        make_synthetic_card(320, 180, (10, 10, 10), (200, 200, 200)).save(img)
        out_dir = self.root / "link_out"
        res = subprocess.run([str(link), "sheet", str(img), "-o", str(out_dir)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue((out_dir / "contact.png").is_file())


# ---------------------------------------------------------------------------
# diff
# ---------------------------------------------------------------------------
class DiffTests(CliCase):
    def test_diff_pair_metrics_and_gates(self):
        before = self.root / "before.png"
        after = self.root / "after.png"
        base = Image.new("RGB", (200, 100), (40, 50, 60))
        base.save(before)

        mod = base.copy()
        # Change exact 10% of pixels (20x100 = 2000 out of 20000) by +50 on R channel
        ImageDraw.Draw(mod).rectangle((0, 0, 19, 99), fill=(90, 50, 60))
        mod.save(after)

        out_png = self.root / "diff.png"
        out_json = self.root / "diff.json"
        res = self.run_cli("diff", str(before), str(after), "-o", str(out_png), "--json", str(out_json))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(out_png.is_file())
        m = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(m["changed_pixels"], 2000)
        self.assertAlmostEqual(m["changed_pct"], 10.0, places=2)
        self.assertAlmostEqual(m["max_delta"], 50.0, places=2)
        # mean_abs_delta across 3 channels: 0.10 * (50 + 0 + 0) / 3 = 1.6667
        self.assertAlmostEqual(m["mean_abs_delta"], 50.0 / 30.0, places=2)

        # Gate checks: exceed changed_pct -> exit 2; identical + --fail-if-identical -> exit 2
        res_fail = self.run_cli("diff", str(before), str(after), "-o", str(self.root / "d2.png"), "--fail-max-changed-pct", "5")
        self.assertEqual(res_fail.returncode, 2)
        res_same = self.run_cli("diff", str(before), str(before), "-o", str(self.root / "d3.png"), "--fail-if-identical")
        self.assertEqual(res_same.returncode, 2)
        self.assert_one_line_error(self.run_cli("diff", str(before), str(after), "-o", str(self.root / "noext")), "needs an image extension")

    def test_one_changed_pixel_in_a_large_image_is_counted_gated_and_drawn(self):
        before = self.root / "big.png"
        after = self.root / "big_one_px.png"
        base = Image.new("RGB", (2000, 1500), (40, 50, 60))
        base.save(before)
        one = base.copy()
        one.putpixel((900, 700), (40, 95, 60))
        one.save(after)

        out_png = self.root / "one.png"
        res = self.run_cli("diff", str(before), str(after), "-o", str(out_png), "--fail-if-identical")
        self.assertEqual(res.returncode, 0, "one changed pixel was reported as identical")
        m = json.loads(res.stdout)
        self.assertEqual(m["changed_pixels"], 1)
        self.assertEqual(m["max_delta"], 45.0)

        with Image.open(out_png) as row:
            self.assertEqual(row.getpixel((2, 10)), vp.ACCENT_AMBER, "status stripe is not amber for a changed image")
            arr = np.asarray(row.convert("RGB"))
        heat = arr[:, 2 * (arr.shape[1] // 3) :, :]
        self.assertGreaterEqual(int(((heat[:, :, 0] > 200) & (heat[:, :, 1] < 110)).sum()), 4, "changed pixel not drawn in the heat panel")

        for flag in (("--fail-max-changed-pct", "0"), ("--fail-max-delta", "0")):
            gated = self.run_cli("diff", str(before), str(after), "-o", str(self.root / "g.png"), *flag)
            self.assertEqual(gated.returncode, 2, f"{flag} did not trip on one changed pixel")
        same = self.run_cli("diff", str(before), str(before), "-o", str(self.root / "same.png"), "--fail-max-changed-pct", "0")
        self.assertEqual(same.returncode, 0)
        with Image.open(self.root / "same.png") as row:
            self.assertEqual(row.getpixel((2, 10)), vp.ACCENT_GREEN)

    def test_alpha_only_change_is_a_change(self):
        solid = self.root / "solid.png"
        holed = self.root / "holed.png"
        im = Image.new("RGBA", (120, 80), (200, 30, 30, 255))
        ImageDraw.Draw(im).rectangle((0, 0, 9, 9), fill=(200, 30, 30, 0))
        im.save(solid)
        ImageDraw.Draw(im).rectangle((40, 20, 79, 59), fill=(200, 30, 30, 0))
        im.save(holed)
        res = self.run_cli("diff", str(solid), str(holed), "-o", str(self.root / "a.png"), "--fail-if-identical")
        self.assertEqual(res.returncode, 0, res.stderr)
        m = json.loads(res.stdout)
        self.assertEqual(m["changed_pixels"], 40 * 40)
        self.assertEqual(m["max_alpha_delta"], 255.0)

    def test_pdf_diff_covers_every_page_and_page_count(self):
        a = self.root / "a.pdf"
        b = self.root / "b_page2.pdf"
        c = self.root / "c_two_pages.pdf"
        a.write_bytes(build_minimal_pdf([flat_page("0.2 0.3 0.5"), flat_page("0.6 0.5 0.2"), flat_page("0.1 0.4 0.3")]))
        b.write_bytes(build_minimal_pdf([flat_page("0.2 0.3 0.5"), flat_page("0.9 0.1 0.1"), flat_page("0.1 0.4 0.3")]))
        c.write_bytes(build_minimal_pdf([flat_page("0.2 0.3 0.5"), flat_page("0.6 0.5 0.2")]))

        res = self.run_cli("diff", str(a), str(b), "-o", str(self.root / "pages.png"), "--dpi", "50", "--fail-max-changed-pct", "0")
        self.assertEqual(res.returncode, 2, "a change on page 2 passed a zero-change budget")
        data = json.loads(res.stdout)
        self.assertEqual((data["mode"], data["matched_count"], data["differing_count"]), ("pages", 3, 1))
        self.assertEqual([p["changed_pixels"] > 0 for p in data["pairs"]], [False, True, False])
        self.assertTrue((self.root / "pages.png").is_file())

        same = self.run_cli("diff", str(a), str(a), "-o", str(self.root / "same.png"), "--dpi", "50", "--fail-max-changed-pct", "0")
        self.assertEqual(same.returncode, 0, same.stderr)
        only_first = self.run_cli("diff", str(a), str(b), "-o", str(self.root / "p1.png"), "--dpi", "50", "--page", "1", "--fail-max-changed-pct", "0")
        self.assertEqual(only_first.returncode, 0, only_first.stderr)
        self.assertEqual(json.loads(only_first.stdout)["mode"], "pair")

        short = self.run_cli("diff", str(a), str(c), "-o", str(self.root / "short.png"), "--dpi", "50")
        self.assertEqual(short.returncode, 2, "a dropped page did not fail the diff")
        self.assertIn("page-count-mismatch:3!=2", json.loads(short.stdout)["failed_gates"])
        allowed = self.run_cli("diff", str(a), str(c), "-o", str(self.root / "short2.png"), "--dpi", "50", "--allow-unmatched")
        self.assertEqual(allowed.returncode, 0, allowed.stderr)

        out_dir = self.root / "per_page"
        per_page = self.run_cli("diff", str(a), str(b), "-o", str(out_dir), "--dpi", "50")
        self.assertEqual(per_page.returncode, 0, per_page.stderr)
        for name in ("diff_page_1.png", "diff_page_2.png", "diff_page_3.png", "diff_summary.png", "diff.json"):
            self.assertTrue((out_dir / name).is_file(), name)

    def test_directory_diff_fails_on_missing_or_extra_files(self):
        base = Image.new("RGB", (200, 100), (40, 50, 60))
        mod = base.copy()
        ImageDraw.Draw(mod).rectangle((0, 0, 19, 99), fill=(90, 50, 60))
        d_before = self.root / "dir_b"
        d_after = self.root / "dir_a"
        d_before.mkdir()
        d_after.mkdir()
        base.save(d_before / "page1.png")
        base.save(d_after / "page1.png")
        base.save(d_before / "page2.png")
        mod.save(d_after / "page2.png")
        base.save(d_after / "extra.png")

        dir_sheet = self.root / "dir_diff.png"
        res_dir = self.run_cli("diff", str(d_before), str(d_after), "-o", str(dir_sheet))
        self.assertEqual(res_dir.returncode, 2, "an extra file did not fail the directory diff")
        dm = json.loads(res_dir.stdout)
        self.assertEqual(dm["mode"], "directory")
        self.assertEqual(dm["matched_count"], 2)
        self.assertEqual(dm["only_in_after"], ["extra.png"])
        self.assertIn("unmatched-files:-0/+1", dm["failed_gates"])
        self.assertAlmostEqual(dm["changed_pct"], 5.0, places=2)
        self.assertEqual(dm["changed_pixels"], 2000)
        self.assertTrue(dir_sheet.is_file())

        allowed = self.run_cli("diff", str(d_before), str(d_after), "-o", str(self.root / "ok.png"), "--allow-unmatched")
        self.assertEqual(allowed.returncode, 0, allowed.stderr)
        (d_after / "extra.png").unlink()
        base.save(d_after / "page2.png")
        identical = self.run_cli("diff", str(d_before), str(d_after), "-o", str(self.root / "same.png"), "--fail-if-identical")
        self.assertEqual(identical.returncode, 2)


# ---------------------------------------------------------------------------
# sequence
# ---------------------------------------------------------------------------
def scene(i: int, total: int, moving: bool = True) -> Image.Image:
    """A box drifting smoothly across a ruled background (supersampled, so motion is sub-pixel)."""
    ss = 4
    w, h = 160, 120
    im = Image.new("RGB", (w * ss, h * ss), (52, 60, 74))
    d = ImageDraw.Draw(im)
    for k in range(0, w, 20):
        d.line([(k * ss, 0), (k * ss, h * ss)], fill=(70, 80, 96), width=ss)
    x = 10 + (i * 110 / (total - 1) if moving else 55)
    d.rectangle((x * ss, 45 * ss, (x + 30) * ss, 75 * ss), fill=(230, 170, 60))
    d.ellipse(((x + 6) * ss, 51 * ss, (x + 24) * ss, 69 * ss), fill=(250, 240, 220))
    return im.resize((w, h), Image.Resampling.LANCZOS)


class SequenceTests(CliCase):
    def write_frames(self, name: str, frames: list[Image.Image]) -> Path:
        folder = self.root / name
        folder.mkdir()
        for i, frame in enumerate(frames):
            frame.save(folder / f"frame_{i:03d}.png")
        return folder

    def run_sequence(self, source: Path, *extra: str) -> tuple[int, dict]:
        res = self.run_cli("sequence", str(source), "-o", str(self.root / f"out_{source.name}"), "--fail-pops", *extra)
        self.assertIn(res.returncode, (0, 2), res.stderr)
        return res.returncode, json.loads(res.stdout)

    def test_single_bad_frames_are_pops(self):
        total = 30
        for label, intruder in (("bright", (255, 255, 255)), ("black", (0, 0, 0))):
            frames = [scene(i, total) for i in range(total)]
            frames[14] = Image.new("RGB", (160, 120), intruder)
            rc, data = self.run_sequence(self.write_frames(label, frames))
            self.assertEqual(rc, 2, f"{label} frame did not trip --fail-pops")
            self.assertEqual([(p["frame_index"], p["length"]) for p in data["pops"]], [(14, 1)])
            self.assertIn("pops-detected:1", data["failed_gates"])

        # A faint whole-frame flicker and a small local flicker in a still shot are pops too.
        frames = [scene(i, total) for i in range(total)]
        frames[14] = Image.fromarray(np.clip(np.asarray(frames[14]).astype(int) + 6, 0, 255).astype(np.uint8))
        rc, data = self.run_sequence(self.write_frames("flicker", frames))
        self.assertEqual((rc, [p["frame_index"] for p in data["pops"]]), (2, [14]))

        frames = [scene(i, total, moving=False) for i in range(total)]
        ImageDraw.Draw(frames[14]).rectangle((120, 10, 139, 29), fill=(110, 118, 132))
        rc, data = self.run_sequence(self.write_frames("patch", frames))
        self.assertEqual((rc, [p["frame_index"] for p in data["pops"]]), (2, [14]))

        # Two bad frames in a row still revert within two frames.
        frames = [scene(i, total) for i in range(total)]
        frames[14] = frames[15] = Image.new("RGB", (160, 120), (255, 255, 255))
        rc, data = self.run_sequence(self.write_frames("double", frames))
        self.assertEqual((rc, [(p["frame_index"], p["length"]) for p in data["pops"]]), (2, [(14, 2)]))

    def test_cuts_fades_and_settling_animation_are_not_pops(self):
        total = 30
        other = Image.new("RGB", (160, 120), (190, 200, 170))
        ImageDraw.Draw(other).polygon([(20, 100), (80, 20), (140, 100)], fill=(60, 110, 90))
        last = np.asarray(scene(17, total, moving=False)).astype(float)
        cases = {
            "smooth": [scene(i, total) for i in range(total)],
            "still": [scene(i, total, moving=False) for i in range(total)],
            "cut": [scene(i, total) for i in range(15)] + [other.copy() for _ in range(15)],
            "fade": [scene(i, total, moving=False) for i in range(18)]
            + [Image.fromarray((last * (1 - (k + 1) / 12)).astype(np.uint8)) for k in range(12)],
        }
        # A bubble pops in, overshoots, and settles over four frames, then holds.
        settle = []
        for i in range(total):
            frame = scene(i, total, moving=False)
            radius = {10: 6, 11: 14, 12: 11}.get(i, 12 if i > 12 else 0)
            if radius:
                ImageDraw.Draw(frame).ellipse((120 - radius, 25 - radius, 120 + radius, 25 + radius), fill=(245, 245, 235))
            settle.append(frame)
        cases["settle"] = settle
        # A page-turn shadow sweeps across a still shot, 40 px a frame.
        wipe = []
        for i in range(total):
            frame = scene(i, total, moving=False)
            if 10 <= i <= 13:
                x = 10 + 40 * (i - 10)
                ImageDraw.Draw(frame).rectangle((x, 0, x + 11, 119), fill=(20, 24, 30))
            wipe.append(frame)
        cases["wipe"] = wipe
        # A caption appears, and stays, while the box keeps drifting. That one step is about twice
        # the steady motion, as a dropped frame would be, but it is new content in one corner.
        reveal = []
        for i in range(total):
            frame = scene(i, total)
            if i >= 15:
                ImageDraw.Draw(frame).rectangle((8, 98, 27, 107), fill=(240, 240, 232))
            reveal.append(frame)
        cases["reveal"] = reveal

        for label, frames in cases.items():
            rc, data = self.run_sequence(self.write_frames(label, frames))
            self.assertEqual((rc, data["pop_count"], data["stutter_count"]), (0, 0, 0), f"{label}: {data['pops']} {data['stutters']}")
        _, cut = self.run_sequence(self.write_frames("cut_again", cases["cut"]))
        self.assertEqual(cut["change_count"], 1)
        self.assertEqual(cut["top_changes"][0]["pair_index"], 14)

    def test_dropped_frame_is_a_stutter(self):
        total = 30
        frames = [scene(i, total) for i in range(total)]
        del frames[14]
        rc, data = self.run_sequence(self.write_frames("dropped", frames))
        self.assertEqual(rc, 2, "dropped frame did not trip --fail-pops")
        self.assertEqual((data["pop_count"], [s["pair_index"] for s in data["stutters"]]), (0, [13]))
        self.assertAlmostEqual(data["stutters"][0]["step_ratio"], 2.0, delta=0.25)
        self.assertIn("stutters-detected:1", data["failed_gates"])

        # A repeated frame followed by a double step is the same defect.
        frames = [scene(i, total) for i in range(total)]
        frames[14] = frames[13].copy()
        rc, data = self.run_sequence(self.write_frames("repeated", frames))
        self.assertEqual((rc, [(s["pair_index"], s["after_repeated_frame"]) for s in data["stutters"]]), (2, [(14, True)]))

        ok = self.run_cli("sequence", str(self.root / "dropped"), "-o", str(self.root / "max"), "--fail-max-pops", "1")
        self.assertEqual(ok.returncode, 0, ok.stderr)

    def test_frame_rate_parsing(self):
        self.assertEqual(vp.parse_frame_rate("30/1\n"), 30.0)
        self.assertEqual(vp.parse_frame_rate("30/1,\n"), 30.0)
        self.assertAlmostEqual(vp.parse_frame_rate("30000/1001"), 29.97, places=2)
        self.assertIsNone(vp.parse_frame_rate("0/0"))
        self.assertIsNone(vp.parse_frame_rate(""))

    def test_stdout_is_a_summary_and_json_keeps_every_transition(self):
        total = 40
        frames = [scene(i, total) for i in range(total)]
        frames[20] = Image.new("RGB", (160, 120), (255, 255, 255))
        folder = self.write_frames("summary", frames)
        (folder / "notes.txt").write_text("not a frame")
        out_dir = self.root / "summary_out"
        res = self.run_cli("sequence", str(folder), "-o", str(out_dir))
        self.assertEqual(res.returncode, 0, res.stderr)
        summary = json.loads(res.stdout)
        self.assertNotIn("transitions", summary)
        self.assertLess(len(res.stdout.splitlines()), 60, "stdout is not a short summary")
        self.assertEqual((summary["frame_count"], summary["pair_count"], summary["pop_count"]), (40, 39, 1))
        self.assertIn("skipped 1 unsupported file(s): notes.txt", res.stderr)

        full = json.loads((out_dir / "sequence.json").read_text(encoding="utf-8"))
        self.assertEqual(len(full["transitions"]), 39)
        self.assertEqual([t["event"] for t in full["transitions"]].count("pop"), 2)
        self.assertEqual(Path(summary["outputs"]["json"]), (out_dir / "sequence.json").resolve())
        with Image.open(out_dir / "pops.png") as sheet:
            # First proof row is the pop: red stripe at the left of its header (below title + sparkline).
            self.assertEqual(sheet.getpixel((12 + 2, 44 + 12 + 160 + 12 + 10)), vp.ACCENT_RED)

    def test_video_is_analysed_scaled_down_without_frame_files(self):
        frames_dir = self.root / "mp4_src"
        frames_dir.mkdir()
        for i in range(12):
            v = 220 if i == 5 else 40
            Image.new("RGB", (1280, 720), (v, v, v)).save(frames_dir / f"f_{i:03d}.png")
        mp4_path = self.root / "clip.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-framerate",
                "10",
                "-i",
                str(frames_dir / "f_%03d.png"),
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(mp4_path),
            ],
            check=True,
        )
        # Record every ffmpeg call the tool makes: frames must be piped, never written as image files.
        real_ffmpeg = shutil.which("ffmpeg")
        shim_dir = self.root / "shim"
        shim_dir.mkdir()
        log = self.root / "ffmpeg_calls.log"
        shim = shim_dir / "ffmpeg"
        shim.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\nexec "{real_ffmpeg}" "$@"\n')
        shim.chmod(0o755)
        res = subprocess.run(
            [str(CLI), "sequence", str(mp4_path), "-o", str(self.root / "mp4_out"), "--fail-pops"],
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "PATH": f"{shim_dir}{os.pathsep}{os.environ['PATH']}"},
        )
        self.assertEqual(res.returncode, 2, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["source_kind"], "video")
        self.assertEqual(data["analysis_size"], [640, 360])
        self.assertEqual(data["fps"], 10.0)
        self.assertEqual([(p["frame_index"], p["time_s"]) for p in data["pops"]], [(5, 0.5)])
        self.assertTrue((self.root / "mp4_out" / "pops.png").is_file())
        calls = log.read_text().splitlines()
        self.assertTrue(any("rawvideo" in c and "scale=" in c for c in calls), calls)
        self.assertFalse(any("%0" in c or c.rstrip().endswith(".png") for c in calls), f"frames were written to disk: {calls}")

        native = self.run_cli("sequence", str(mp4_path), "-o", str(self.root / "native"), "--analysis-size", "0")
        self.assertEqual(json.loads(native.stdout)["analysis_size"], [1280, 720])
        self.assert_one_line_error(self.run_cli("sequence", str(self.root / "missing.mp4"), "-o", str(self.root / "x")), "does not exist")


# ---------------------------------------------------------------------------
# cadence
# ---------------------------------------------------------------------------
def cadence_frame(t: float) -> Image.Image:
    """320x180 at time t: news at 1s and 2s, a slow whole-frame drift from 3s, a ticking caption from 6.5s."""
    ss = 4
    w, h = 320, 180
    drift = max(0.0, t - 3.0) * 4.0  # 4 px/s: 2 px per half second, inside the shift allowance
    im = Image.new("RGB", (w * ss, h * ss), (40, 46, 58))
    d = ImageDraw.Draw(im)
    for k in range(-40, w + 40, 16):
        x = (k + drift) * ss
        d.line([(x, 0), (x, h * ss)], fill=(66, 74, 92), width=2 * ss)
    if t >= 1.0:
        d.rectangle(((30 + drift) * ss, 40 * ss, (110 + drift) * ss, 100 * ss), fill=(235, 170, 60))
    if t >= 2.0:
        d.ellipse(((190 + drift) * ss, 40 * ss, (260 + drift) * ss, 110 * ss), fill=(90, 200, 230))
    if t >= 6.5:
        tick = int((t - 6.5) / 0.3)
        d.rectangle((0, 150 * ss, w * ss, h * ss), fill=(20, 20, 24))
        for j in range(6):
            if (tick + j) % 3:
                d.rectangle(((20 + 48 * j) * ss, 156 * ss, (56 + 48 * j) * ss, 174 * ss), fill=(250, 250, 250))
    return im.resize((w, h), Image.Resampling.LANCZOS)


class CadenceTests(CliCase):
    def make_clip(self) -> Path:
        frames_dir = self.root / "cad_src"
        frames_dir.mkdir()
        for i in range(80):
            cadence_frame(i / 10).save(frames_dir / f"f_{i:03d}.png")
        clip = self.root / "cadence.mp4"
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-framerate", "10", "-i", str(frames_dir / "f_%03d.png"),
             "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", str(clip)],
            check=True,
        )
        return clip

    def test_new_shapes_are_news_and_drift_is_not(self):
        clip = self.make_clip()
        out = self.root / "cad_masked"
        res = self.run_cli("cadence", str(clip), "-o", str(out), "--mask", "0,0.8,1,0.2", "--fail-gap", "4")
        self.assertEqual(res.returncode, 2, res.stderr)
        data = json.loads(res.stdout)
        full = json.loads((out / "cadence.json").read_text(encoding="utf-8"))
        self.assertEqual([round(e) for e in full["events_s"]], [1, 2], full["events_s"])
        self.assertAlmostEqual(data["longest_gap_s"], 5.5, delta=0.3)
        self.assertGreaterEqual(data["top_gaps"][0]["start_s"], 2.3)
        self.assertEqual(data["failed_gates"], [f"gap-exceeds:{data['longest_gap_s']:g}>4"])
        self.assertLess(data["longest_frozen_s"], 1.2)
        self.assertTrue((out / "cadence.png").is_file())

    def test_unmasked_caption_ticks_count_and_window_limits_the_span(self):
        clip = self.make_clip()
        res = self.run_cli("cadence", str(clip), "-o", str(self.root / "cad_open"), "--fail-gap", "4.5")
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertGreater(data["event_count"], 2)
        self.assertAlmostEqual(data["longest_gap_s"], 4.0, delta=0.3)

        window = self.run_cli("cadence", str(clip), "-o", str(self.root / "cad_win"), "--start", "3", "--end", "6")
        self.assertEqual(window.returncode, 0, window.stderr)
        win = json.loads(window.stdout)
        self.assertEqual(win["window_s"][0], 3.0)
        self.assertLessEqual(win["window_s"][1], 6.2)
        self.assertEqual(win["event_count"], 0)

    def test_bad_mask_and_non_video_are_one_line_errors(self):
        img = self.root / "still.png"
        Image.new("RGB", (64, 36), (10, 10, 10)).save(img)
        self.assert_one_line_error(self.run_cli("cadence", str(img), "-o", str(self.root / "x")), "cadence expects a video file")
        self.assert_one_line_error(
            self.run_cli("cadence", str(img), "-o", str(self.root / "x"), "--mask", "0,0.9,1,0.5"),
            "mask must lie inside the frame",
        )


# ---------------------------------------------------------------------------
# pdf
# ---------------------------------------------------------------------------
class PdfTests(CliCase):
    def run_pdf(self, pdf: Path, *extra: str) -> tuple[subprocess.CompletedProcess[str], dict]:
        res = self.run_cli("pdf", str(pdf), "-o", str(self.root / f"out_{pdf.stem}_{len(extra)}"), "--dpi", "72", *extra)
        return res, (json.loads(res.stdout) if res.stdout.strip() else {})

    def test_pdf_geometry_fonts_bleed_sliver_and_cmyk_tac(self):
        # Page size: 6.25 x 9.25 in (450 x 666 pt) -> 6x9 trim with 0.125" (9 pt) bleed on all 4 sides
        w_pt, h_pt = 450.0, 666.0
        # Page 1: Full-bleed dark blue background (NO bleed sliver) + normal K text + unembedded Helvetica font
        p1_stream = (
            b"0.6 0.3 0.0 0.2 k 0 0 450 666 re f\n"
            b"0 0 0 1 k BT /F1 18 Tf 72 580 Td (Page One Clean Bleed) Tj ET\n"
        )
        # Page 2: Artwork stops at trim box (9..441, 9..657) -> BLEED WHITE-SLIVER on all 4 edges!
        #         Plus a rich-black 320% CMYK block (0.8 0.8 0.8 0.8 k) triggering >240% and >280% TAC!
        p2_stream = (
            b"1 1 1 rg 0 0 450 666 re f\n"
            b"0.2 0.2 0.3 rg 9 9 432 648 re f\n"
            b"0.8 0.8 0.8 0.8 k 120 200 200 200 re f\n"
        )
        # Page 3: Ordinary white-margin text page (white inside trim & white bleed -> NO false-positive sliver)
        p3_stream = (
            b"1 1 1 rg 0 0 450 666 re f\n"
            b"0 0 0 1 k BT /F1 14 Tf 90 500 Td (Back Cover Copy) Tj ET\n"
        )

        pdf_path = self.root / "press_test.pdf"
        pdf_path.write_bytes(
            build_minimal_pdf(
                [
                    ((w_pt, h_pt), p1_stream, True),
                    ((w_pt, h_pt), p2_stream, False),
                    ((w_pt, h_pt), p3_stream, True),
                ]
            )
        )

        out_dir = self.root / "pdf_out"
        res = self.run_cli(
            "pdf",
            str(pdf_path),
            "-o",
            str(out_dir),
            "--trim",
            "6x9",
            "--bleed",
            "0.125",
            "--safe",
            "0.50",
            "--gutter",
            "0.625",
            "--dpi",
            "96",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertTrue((out_dir / "geometry.png").is_file())
        self.assertTrue((out_dir / "tac.png").is_file())
        self.assertTrue((out_dir / "pdf_proof.json").is_file())
        for pg in (1, 2, 3):
            self.assertTrue((out_dir / f"page-{pg:03d}-geometry.png").is_file())
            self.assertTrue((out_dir / f"page-{pg:03d}-tac.png").is_file())

        # Unembedded Helvetica detected
        self.assertGreaterEqual(data["summary"]["unembedded_font_count"], 1)
        self.assertEqual(data["unembedded_fonts"][0]["name"], "Helvetica")

        # Bleed sliver detected ONLY on page 2 (not clean bleed page 1, not white text page 3!)
        self.assertEqual(data["summary"]["sliver_pages"], [2])
        self.assertEqual(data["summary"]["bleed_fail_pages"], [2])
        self.assertEqual([p["bleed"]["verdict"] for p in data["pages"]], ["PASS", "FAIL", "PASS"])
        p2_edges = set(data["pages"][1]["bleed_slivers"]["flagged_edges"])
        self.assertEqual(p2_edges, {"top", "bottom", "left", "right"})

        # The PDF paints with k operators, so its TAC is a real measurement: ~320% on page 2
        self.assertTrue(data["summary"]["tac_measured"])
        self.assertEqual(data["summary"]["tac_method"], "pdf-cmyk")
        self.assertIn("k/K fill or stroke operator", data["summary"]["cmyk_evidence"])
        self.assertGreater(data["pages"][1]["tac"]["max_tac_pct"], 300.0)
        self.assertGreater(data["pages"][1]["tac"]["pct_over_240"], 5.0)
        self.assertGreater(data["pages"][1]["tac"]["pct_over_280"], 5.0)
        self.assertEqual(data["summary"]["pages_over_280"], [2])

        # Verify all 3 explicit PDF fail gates trip with exit code 2
        for flag_args in (
            ["--fail-unembedded-fonts"],
            ["--fail-bleed", "--trim", "6x9"],
            ["--fail-bleed-sliver", "--trim", "6x9"],
            ["--fail-tac", "280"],
        ):
            with self.subTest(flag_args=flag_args):
                g_out = self.root / ("pdf_gate_" + flag_args[0].lstrip("-"))
                r = self.run_cli("pdf", str(pdf_path), "-o", str(g_out), "--dpi", "72", *flag_args)
                self.assertEqual(r.returncode, 2)
                self.assertTrue((g_out / "tac.png").is_file())

    def test_rgb_only_pdf_never_reports_ink_coverage_as_measured(self):
        darks = self.root / "rgb_darks.pdf"
        darks.write_bytes(build_minimal_pdf([((630, 630), b"0 0 0 rg 0 0 630 630 re f\n0.05 0.05 0.2 rg 60 60 200 200 re f", False)]))
        stale_dir = self.root / "out_rgb_darks_0"
        stale_dir.mkdir()
        (stale_dir / "tac.png").write_bytes(b"stale")

        res, data = self.run_pdf(darks)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(data["summary"]["tac_measured"])
        self.assertIsNone(data["summary"]["max_tac_pct"])
        self.assertEqual(data["summary"]["cmyk_evidence"], [])
        self.assertEqual(data["pages"][0]["tac"], {"measured": False})
        self.assertNotIn("tac", data["outputs"])
        self.assertFalse((stale_dir / "tac.png").exists(), "a stale tac.png survived an unmeasured run")
        self.assertFalse((stale_dir / "page-001-tac.png").exists())

        # --fail-tac on an unmeasurable PDF is a usage error, never a pass.
        gated = self.run_cli("pdf", str(darks), "-o", str(self.root / "gated"), "--dpi", "72", "--fail-tac", "280")
        self.assert_one_line_error(gated, "--fail-tac cannot be evaluated")
        self.assertIn("--cmyk-profile", gated.stderr)

        if not GENERIC_CMYK.is_file():
            self.skipTest("no system CMYK profile to estimate with")
        profiled = self.run_cli("pdf", str(darks), "-o", str(self.root / "profiled"), "--dpi", "72", "--cmyk-profile", str(GENERIC_CMYK), "--fail-tac", "280")
        self.assertEqual(profiled.returncode, 2, profiled.stderr)
        pdata = json.loads(profiled.stdout)
        self.assertEqual(pdata["summary"]["tac_method"], "icc-profile")
        self.assertGreater(pdata["summary"]["max_tac_pct"], 280.0)
        self.assertTrue((self.root / "profiled" / "tac.png").is_file())

    def test_cmyk_evidence_detection(self):
        rgb = self.root / "rgb.pdf"
        rgb.write_bytes(build_minimal_pdf([flat_page("0.1 0.2 0.3")]))
        self.assertEqual(vp.pdf_cmyk_evidence(rgb), [])
        cmyk = self.root / "cmyk.pdf"
        cmyk.write_bytes(build_minimal_pdf([((630, 630), b"0.8 0.8 0.8 0.8 k 0 0 630 630 re f", False)]))
        self.assertEqual(vp.pdf_cmyk_evidence(cmyk), ["k/K fill or stroke operator"])
        named = self.root / "named.pdf"
        named.write_bytes(build_minimal_pdf([((630, 630), b"/DeviceCMYK cs 0.1 0.2 0.3 0.4 sc 0 0 630 630 re f", False)]))
        self.assertEqual(vp.pdf_cmyk_evidence(named), ["/DeviceCMYK colour space"])

    def test_bleed_verdict_needs_trim_and_catches_missing_bleed(self):
        no_bleed = self.root / "no_bleed.pdf"
        no_bleed.write_bytes(build_minimal_pdf([flat_page("0.15 0.2 0.45", 612.0)]))
        full_bleed = self.root / "full_bleed.pdf"
        full_bleed.write_bytes(build_minimal_pdf([flat_page("0.15 0.2 0.45", 630.0)]))
        spread = self.root / "spread.pdf"
        spread.write_bytes(build_minimal_pdf([((1224.0, 612.0), b"0.15 0.2 0.45 rg 0 0 1224 612 re f", False)]))

        # Without --trim nothing is claimed about bleed.
        res, data = self.run_pdf(no_bleed)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(data["summary"]["bleed_verdict"], "NOT_VERIFIED")
        self.assertEqual(data["pages"][0]["bleed"]["verdict"], "NOT_VERIFIED")
        self.assert_one_line_error(self.run_cli("pdf", str(no_bleed), "-o", str(self.root / "u"), "--fail-bleed"), "--fail-bleed needs --trim")

        # A page exported at trim size has no bleed at all: FAIL.
        res, data = self.run_pdf(no_bleed, "--trim", "8.5x8.5", "--fail-bleed")
        self.assertEqual(res.returncode, 2, "a PDF with no bleed passed the bleed gate")
        self.assertEqual(data["pages"][0]["bleed"]["verdict"], "FAIL")
        self.assertIn("needs 8.750x8.750in", data["pages"][0]["bleed"]["reasons"][0])
        self.assertEqual(data["failed_gates"], ["bleed-fail-pages:[1]"])

        res, data = self.run_pdf(full_bleed, "--trim", "8.5x8.5", "--fail-bleed", "--pages", "1")
        self.assertEqual((res.returncode, data["pages"][0]["bleed"]["verdict"], data["pages"][0]["bleed"]["layout"]), (0, "PASS", "single"))

        # Trimmed reader PDFs are checked with --bleed 0; a facing spread is twice the trim width.
        res, data = self.run_pdf(no_bleed, "--trim", "8.5x8.5", "--bleed", "0", "--fail-bleed", "--safe", "0.5")
        self.assertEqual((res.returncode, data["pages"][0]["bleed"]["verdict"]), (0, "PASS"))
        res, data = self.run_pdf(spread, "--trim", "8.5x8.5", "--bleed", "0", "--fail-bleed")
        self.assertEqual((res.returncode, data["pages"][0]["bleed"]["layout"]), (0, "spread"))

        self.assert_one_line_error(self.run_cli("pdf", str(full_bleed), "-o", str(self.root / "t"), "--trim", "letter"), "invalid --trim")
        self.assert_one_line_error(self.run_cli("pdf", str(full_bleed), "-o", str(self.root / "p"), "--pages", "a-b"), "invalid --pages")
        gone = self.run_cli("pdf", str(full_bleed), "-o", str(self.root / "b"), "--barcode-back")
        self.assertEqual(gone.returncode, 1)
        self.assertIn("unrecognized arguments: --barcode-back", gone.stderr)

    def test_walk_grid_single_and_independent_compare(self):
        shot = self.root / "screen.png"
        Image.new("RGB", (600, 400), (24, 68, 54)).save(shot)

        grid_out = self.root / "grid.png"
        res = self.run_cli("walk", str(shot), "--grid-only", "-o", str(grid_out))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(grid_out.is_file())
        self.assertEqual(json.loads(res.stdout)["mode"], "grid")

        walk_a = self.root / "manager.json"
        walk_a.write_text(
            json.dumps(
                {
                    "author": "Manager",
                    "title": "Pitch",
                    "items": [
                        {"box": [10, 10, 100, 40], "status": "red", "label": "1-tap exit"},
                        {"box": [200, 100, 200, 80], "status": "green", "label": "Bid buttons"},
                    ],
                }
            ),
            encoding="utf-8",
        )
        walk_b = self.root / "reviewer.json"
        walk_b.write_text(
            json.dumps(
                {
                    "author": "Reviewer",
                    "coords": "norm1000",
                    "items": [
                        {"box": [15, 25, 160, 100], "status": "red", "label": "1-tap exit"},
                        {"box": [330, 250, 160, 180], "status": "green", "label": "Legal bids"},
                        {"box": [510, 250, 160, 180], "status": "red", "label": "Gold pulls eye"},
                        {"box": [50, 500, 200, 200], "status": "red", "label": "No video slot", "absent": True},
                    ],
                }
            ),
            encoding="utf-8",
        )

        single_png = self.root / "single.png"
        single_html = self.root / "single.html"
        res = self.run_cli("walk", str(shot), str(walk_a), "-o", str(single_png), "--html", str(single_html))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(single_png.is_file())
        self.assertIn("1-tap exit", single_html.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(res.stdout)["walks"][0]["red"], 1)

        cmp_png = self.root / "compare.png"
        cmp_html = self.root / "compare.html"
        res = self.run_cli("walk", str(shot), str(walk_a), str(walk_b), "-o", str(cmp_png), "--html", str(cmp_html))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(cmp_png.is_file())
        html_txt = cmp_html.read_text(encoding="utf-8")
        self.assertIn("Both Borders", html_txt)
        self.assertIn("Gold pulls eye", html_txt)
        self.assertEqual(json.loads(res.stdout)["mode"], "compare")

        bad = self.root / "bad.json"
        bad.write_text(json.dumps({"items": [{"box": [10, 10, 50, 50], "status": "amber", "label": "Meh"}]}), encoding="utf-8")
        self.assert_one_line_error(self.run_cli("walk", str(shot), str(bad), "-o", str(self.root / "x.png")), "status must be 'red' or 'green'")
        self.assert_one_line_error(self.run_cli("walk", str(shot), "-o", str(self.root / "x.png")), "walk expects 1 or 2")

    def test_walk_kinds_idioms_divergence_and_blind_dry_run(self):
        shot = self.root / "pitch.png"
        Image.new("RGB", (1000, 600), (24, 68, 54)).save(shot)

        # Worker lumps Video + Undo + Score into one green mega-box and passes LO Joker green.
        worker = self.root / "worker.json"
        worker.write_text(
            json.dumps(
                {
                    "author": "Worker",
                    "title": "Pitch",
                    "items": [
                        {"box": [680, 20, 300, 90], "status": "green", "kind": "distance", "label": "Video, Undo & Score pills"},
                        {"box": [200, 440, 140, 120], "status": "green", "kind": "room", "label": "LO Joker card"},
                    ],
                }
            ),
            encoding="utf-8",
        )
        # Cold Manager splits the 3 pills, flags Undo & Score as pole-a red, flags LO Joker, and spots absent trick history.
        manager = self.root / "manager.json"
        manager.write_text(
            json.dumps(
                {
                    "author": "Cold Manager",
                    "items": [
                        {"box": [685, 25, 90, 80], "status": "green", "kind": "distance", "label": "Video slot", "idiom": "visible-absence"},
                        {"box": [785, 25, 90, 80], "status": "red", "kind": "pole-a", "label": "Undo button", "note": "No undo in live Pitch."},
                        {"box": [885, 25, 90, 80], "status": "red", "kind": "pole-a", "label": "Score pill"},
                        {"box": [205, 445, 130, 110], "status": "red", "kind": "pole-a", "label": "LO jargon code", "note": "Needs jester emblem."},
                        {"box": [400, 220, 180, 120], "status": "red", "kind": "distance", "label": "Who led trick", "absent": True},
                    ],
                }
            ),
            encoding="utf-8",
        )

        out_png = self.root / "cmp_kind.png"
        out_html = self.root / "cmp_kind.html"
        res = self.run_cli("walk", str(shot), str(worker), str(manager), "-o", str(out_png), "--html", str(out_html))
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["walks"][1]["kinds"], {"distance": 2, "pole-a": 3})
        self.assertEqual(len(data["diff"]["granularity_lumps"]), 1)
        lump = data["diff"]["granularity_lumps"][0]
        self.assertEqual((lump["lumper"], lump["lumper_num"], lump["split_nums"], lump["split_reds"]), ("Worker", 1, [1, 2, 3], 2))
        self.assertEqual(len(data["diff"]["verdict_flips"]), 1)
        self.assertEqual((data["diff"]["verdict_flips"][0]["a_num"], data["diff"]["verdict_flips"][0]["b_num"]), (2, 4))
        self.assertEqual(len(data["diff"]["absent_gaps"]), 1)

        html_txt = out_html.read_text(encoding="utf-8")
        self.assertIn("POLE A", html_txt)
        self.assertIn("https://derekbreden.com/idioms/#visible-absence", html_txt)
        self.assertIn("Lump: Worker #1", html_txt)
        self.assertIn("No undo in live Pitch.", html_txt)

        # Validation errors on bad kind or bad idiom
        bad_kind = self.root / "bad_kind.json"
        bad_kind.write_text(json.dumps({"items": [{"box": [10, 10, 50, 50], "status": "red", "kind": "widget", "label": "Bad"}]}), encoding="utf-8")
        self.assert_one_line_error(self.run_cli("walk", str(shot), str(bad_kind), "-o", str(self.root / "bk.png")), "kind must be one of")

        bad_idiom = self.root / "bad_idiom.json"
        bad_idiom.write_text(json.dumps({"items": [{"box": [10, 10, 50, 50], "status": "red", "idiom": "Not A Slug!", "label": "Bad"}]}), encoding="utf-8")
        self.assert_one_line_error(self.run_cli("walk", str(shot), str(bad_idiom), "-o", str(self.root / "bi.png")), "kebab-case slug")

        # JSON extraction helper handles fenced code blocks cleanly
        fenced = 'Sure, here is the walk:\n```json\n{"author":"Cold","items":[{"box":[0,0,10,10],"status":"green","label":"ok"}]}\n```\n'
        extracted = vp.extract_walk_json_from_reply(fenced)
        self.assertEqual(extracted["author"], "Cold")

        # --blind --runner dry-run creates clean sandbox with screen.png, grid.png, prompt.txt and no worker leak
        dry_png = self.root / "dry_walk.png"
        res = self.run_cli(
            "walk",
            str(shot),
            "--blind",
            "--context",
            "Sunday family Pitch on iPad; looked away 5s and looked back.",
            "--role",
            "insider-user",
            "--runner",
            "dry-run",
            "--compare",
            str(worker),
            "-o",
            str(dry_png),
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        dry_data = json.loads(res.stdout)
        self.assertEqual(dry_data["mode"], "blind-dry-run")
        sbox = Path(dry_data["sandbox"])
        self.assertTrue((sbox / "screen.png").is_file())
        self.assertTrue((sbox / "grid.png").is_file())
        prompt_txt = (sbox / "prompt.txt").read_text(encoding="utf-8")
        self.assertIn("BEAT 1", prompt_txt)
        self.assertIn("ONE CONTROL = ONE BOX", prompt_txt)
        self.assertIn("10-25 high-signal boxes", prompt_txt)
        self.assertNotIn("Video, Undo & Score pills", prompt_txt)
        self.assert_one_line_error(
            self.run_cli("walk", str(shot), "--blind", "-o", str(self.root / "nc.png")),
            "--blind requires --context",
        )
        # Full-canvas background boxes are ignored by lump detection.
        bg_walk = {
            "author": "BG",
            "items": [{"box": [0, 0, 1000, 600], "status": "green", "label": "Full screen"}],
        }
        parsed_mgr = vp.parse_walk_json(manager, (1000, 600))
        self.assertEqual(vp.analyze_walk_diff(vp.parse_walk_data(bg_walk, "bg", (1000, 600)), parsed_mgr, img_size=(1000, 600))["granularity_lumps"], [])


if __name__ == "__main__":
    unittest.main()
