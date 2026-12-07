#!/usr/bin/env python3
"""Automated unit and integration tests for all five visual-proof subcommands."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

MODULE_DIR = Path(__file__).resolve().parent
CLI = MODULE_DIR / "visual-proof"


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


def make_synthetic_card(w: int, h: int, bg: tuple[int, int, int], fg: tuple[int, int, int]) -> Image.Image:
    im = Image.new("RGB", (w, h), bg)
    d = ImageDraw.Draw(im)
    d.rectangle((w // 6, h // 5, w * 5 // 6, h * 4 // 5), fill=fg)
    d.ellipse((w // 3, h // 3, w * 2 // 3, h * 2 // 3), fill=(250, 250, 250))
    return im


class VisualProofTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="test_vp_")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([str(CLI), *args], capture_output=True, text=True, check=False)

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
        # Hero has high value spread; flat gray image has 0 spread
        spreads = {item["label"]: item["value_spread"] for item in data["items"]}
        self.assertGreater(spreads["hero.png"], 40.0)
        self.assertAlmostEqual(spreads["flat.png"], 0.0, places=1)

        # Explicit gate must exit 2 while still emitting outputs
        gate_out = self.root / "sheet_gate"
        res_gate = self.run_cli("sheet", str(img2), "-o", str(gate_out), "--fail-low-contrast", "15")
        self.assertEqual(res_gate.returncode, 2)
        self.assertTrue((gate_out / "squint.png").is_file())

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
        self.assertEqual(data2["crops"][0]["native_size"], [200, 150])
        self.assertTrue(out_gut.is_file())

        # Blank crop gate trips on pure-white (0,0,100,100) ROI
        out_blank = self.root / "loupe_blank.png"
        res3 = self.run_cli("crops", str(src), "-o", str(out_blank), "--roi", "corner:0,0,100,100", "--fail-blank")
        self.assertEqual(res3.returncode, 2)
        self.assertTrue(out_blank.is_file())

    def test_diff_pair_and_directory_modes_and_gates(self):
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
        self.assertAlmostEqual(m["changed_pct"], 10.0, places=2)
        self.assertAlmostEqual(m["max_delta"], 50.0, places=2)
        # mean_abs_delta across 3 channels: 0.10 * (50 + 0 + 0) / 3 = 1.6667
        self.assertAlmostEqual(m["mean_abs_delta"], 50.0 / 30.0, places=2)

        # Gate checks: exceed changed_pct -> exit 2; identical + --fail-if-identical -> exit 2
        res_fail = self.run_cli("diff", str(before), str(after), "-o", str(self.root / "d2.png"), "--fail-max-changed-pct", "5")
        self.assertEqual(res_fail.returncode, 2)
        res_same = self.run_cli("diff", str(before), str(before), "-o", str(self.root / "d3.png"), "--fail-if-identical")
        self.assertEqual(res_same.returncode, 2)

        # Directory mode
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
        self.assertEqual(res_dir.returncode, 0, res_dir.stderr)
        dm = json.loads(res_dir.stdout)
        self.assertEqual(dm["mode"], "directory")
        self.assertEqual(dm["matched_count"], 2)
        self.assertEqual(dm["only_in_after"], ["extra.png"])
        self.assertAlmostEqual(dm["changed_pct"], 5.0, places=2)
        self.assertTrue(dir_sheet.is_file())

    def test_sequence_frame_dir_and_mp4_pop_detection(self):
        frames_dir = self.root / "frames"
        frames_dir.mkdir()
        # 12 smooth frames with tiny steady brightness drift (+2/frame), plus ONE bright pop on frame 6
        for i in range(12):
            val = 60 + i * 2
            im = Image.new("RGB", (160, 120), (val, val, val))
            if i == 6:
                # Localized bright flash patch (40x40) -> pops frame 5->6 and 6->7
                ImageDraw.Draw(im).rectangle((60, 40, 100, 80), fill=(250, 250, 250))
            im.save(frames_dir / f"frame_{i:02d}.png")

        seq_out = self.root / "seq_dir_out"
        res = self.run_cli("sequence", str(frames_dir), "-o", str(seq_out), "--top", "4")
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertTrue((seq_out / "pops.png").is_file())
        self.assertTrue((seq_out / "sequence.json").is_file())
        self.assertEqual(data["frame_count"], 12)
        self.assertEqual(data["pair_count"], 11)
        outlier_pairs = {o["pair_index"] for o in data["outliers"]}
        self.assertEqual(outlier_pairs, {5, 6})

        # Gate check
        res_gate = self.run_cli("sequence", str(frames_dir), "-o", str(self.root / "seq_gate"), "--fail-pops")
        self.assertEqual(res_gate.returncode, 2)

        # Real MP4 test via ffmpeg (global flicker frame inside MP4)
        mp4_frames = self.root / "mp4_src"
        mp4_frames.mkdir()
        for i in range(10):
            v = 220 if i == 4 else 40
            Image.new("RGB", (160, 120), (v, v, v)).save(mp4_frames / f"f_{i:03d}.png")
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
                str(mp4_frames / "f_%03d.png"),
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(mp4_path),
            ],
            check=True,
        )
        mp4_out = self.root / "seq_mp4_out"
        res_mp4 = self.run_cli("sequence", str(mp4_path), "-o", str(mp4_out), "--top", "3")
        self.assertEqual(res_mp4.returncode, 0, res_mp4.stderr)
        mp4_data = json.loads(res_mp4.stdout)
        self.assertEqual(mp4_data["source_kind"], "video")
        self.assertGreaterEqual(mp4_data["outlier_count"], 2)
        self.assertTrue({3, 4}.issubset({o["pair_index"] for o in mp4_data["outliers"]}))
        self.assertTrue((mp4_out / "pops.png").is_file())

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
            "--bleed",
            "0.125",
            "--safe",
            "0.50",
            "--gutter",
            "0.625",
            "--barcode-back",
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
        p2_edges = set(data["pages"][1]["bleed_slivers"]["flagged_edges"])
        self.assertEqual(p2_edges, {"top", "bottom", "left", "right"})

        # CMYK TAC > 280% detected on page 2 (~320%)
        self.assertGreater(data["pages"][1]["tac"]["max_tac_pct"], 300.0)
        self.assertGreater(data["pages"][1]["tac"]["pct_over_240"], 5.0)
        self.assertGreater(data["pages"][1]["tac"]["pct_over_280"], 5.0)
        self.assertEqual(data["summary"]["pages_over_280"], [2])

        # Verify all 3 explicit PDF fail gates trip with exit code 2
        for flag_args in (
            ["--fail-unembedded-fonts"],
            ["--fail-bleed-sliver"],
            ["--fail-tac", "280"],
        ):
            with self.subTest(flag_args=flag_args):
                g_out = self.root / ("pdf_gate_" + flag_args[0].lstrip("-"))
                r = self.run_cli("pdf", str(pdf_path), "-o", str(g_out), "--dpi", "72", *flag_args)
                self.assertEqual(r.returncode, 2)
                self.assertTrue((g_out / "tac.png").is_file())

    def test_symlink_wrapper_invocation(self):
        link = self.root / "visual-proof-link"
        link.symlink_to(CLI)
        img = self.root / "sample.png"
        make_synthetic_card(320, 180, (10, 10, 10), (200, 200, 200)).save(img)
        out_dir = self.root / "link_out"
        res = subprocess.run([str(link), "sheet", str(img), "-o", str(out_dir)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue((out_dir / "contact.png").is_file())


if __name__ == "__main__":
    unittest.main()
