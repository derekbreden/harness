#!/usr/bin/env python3
"""Unit and integration tests for drawing-review CropBox, rotation, hashing, and CLI validation."""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parent
SCRIPT_PATH = MODULE_DIR / "drawing-review"
FIXTURE_PDF = MODULE_DIR / "tests" / "fixtures" / "drawing-review.pdf"


def load_module():
    loader = importlib.machinery.SourceFileLoader("drawing_review_mod", str(SCRIPT_PATH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


dr = load_module()


def png_dimensions(path: Path) -> list[int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"not a PNG: {path}"
    w, h = struct.unpack(">II", data[16:24])
    return [w, h]


class DrawingReviewUnitTests(unittest.TestCase):
    def test_region_parse_valid_and_invalid(self):
        r = dr.Region.parse("2,port-callout_1,8.25,12.75,48.5,60.5")
        self.assertEqual(r.page, 2)
        self.assertEqual(r.name, "port-callout_1")
        self.assertEqual(r.box_pt, [8.25, 12.75, 48.5, 60.5])

        bad_inputs = [
            "1,ok,0,0,10",               # too few fields
            "0,ok,0,0,10,10",            # page 0
            "-1,ok,0,0,10,10",           # negative page
            "1,BadUpper,0,0,10,10",      # uppercase name
            "1,-leading,0,0,10,10",      # leading hyphen
            "1,ok,-1,0,10,10",           # negative x0
            "1,ok,10,0,10,10",           # zero width
            "1,ok,0,10,10,5",            # inverted y
            "1,ok,0,0,nan,10",           # non-finite
            "1,ok,0,0,inf,10",           # non-finite
        ]
        for bad in bad_inputs:
            with self.subTest(bad=bad):
                with self.assertRaises(dr.ReviewError):
                    dr.Region.parse(bad)

    def test_pixel_crop_matches_reference_math(self):
        box = [8.25, 12.75, 48.5, 60.5]
        self.assertEqual(dr.pixel_crop(box, 100.0, 144), [16, 79, 81, 96])
        self.assertEqual(dr.pixel_crop(box, 200.0, 144), [16, 279, 81, 96])


class DrawingReviewIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_poppler_cropbox_rotation_sha256_and_schema(self):
        pdf = self.root / "fixture.pdf"
        fixture_bytes = FIXTURE_PDF.read_bytes()
        pdf.write_bytes(fixture_bytes)
        expected_sha = hashlib.sha256(fixture_bytes).hexdigest()

        out_dir = self.root / "images"
        cmd = [
            str(SCRIPT_PATH),
            str(pdf),
            "--output-dir",
            str(out_dir),
            "--overview-dpi",
            "72",
            "--detail-dpi",
            "144",
        ]
        for n in range(1, 5):
            cmd.extend(["--region", f"{n},context,8.25,12.75,48.5,60.5"])

        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)

        stdout_payload = json.loads(proc.stdout)
        manifest_path = out_dir / "review-images.json"
        self.assertTrue(manifest_path.is_file())
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(stdout_payload, manifest)

        self.assertEqual(
            set(manifest.keys()),
            {"source_pdf", "source_sha256", "overview", "details"},
        )
        self.assertEqual(manifest["source_pdf"], str(pdf.resolve()))
        self.assertEqual(manifest["source_sha256"], expected_sha)

        expected_sizes = [[200.0, 100.0], [100.0, 200.0], [200.0, 100.0], [100.0, 200.0]]
        self.assertEqual(len(manifest["overview"]), 4)
        for entry, expected_size in zip(manifest["overview"], expected_sizes):
            self.assertEqual(entry["dpi"], 72)
            self.assertEqual(entry["size_pt"], expected_size)
            img = Path(entry["image"])
            self.assertTrue(img.is_file())
            self.assertEqual(png_dimensions(img), [int(v) for v in expected_size])

        self.assertEqual(len(manifest["details"]), 4)
        for idx, detail in enumerate(manifest["details"], start=1):
            self.assertEqual(detail["page"], idx)
            self.assertEqual(detail["name"], "context")
            self.assertEqual(detail["dpi"], 144)
            self.assertEqual(detail["box_pt"], [8.25, 12.75, 48.5, 60.5])
            img = Path(detail["image"])
            self.assertTrue(img.is_file())
            self.assertEqual(png_dimensions(img), [81, 96])

        # Source PDF must remain untouched.
        self.assertEqual(pdf.read_bytes(), fixture_bytes)

    def test_page_subset_and_error_handling(self):
        out_dir = self.root / "subset"
        proc = subprocess.run(
            [
                str(SCRIPT_PATH),
                str(FIXTURE_PDF),
                "--output-dir",
                str(out_dir),
                "--page",
                "2",
                "--region",
                "2,rot-crop,10,10,90,190",
                "--overview-dpi",
                "72",
                "--detail-dpi",
                "72",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual([o["page"] for o in data["overview"]], [2])
        self.assertEqual(data["overview"][0]["size_pt"], [100.0, 200.0])
        self.assertEqual(png_dimensions(Path(data["details"][0]["image"])), [80, 180])

        # Error cases
        error_cases = [
            # Region on unselected page
            [str(FIXTURE_PDF), "--output-dir", str(out_dir), "--page", "1", "--region", "2,a,0,0,10,10"],
            # Duplicate region name on same page
            [
                str(FIXTURE_PDF),
                "--output-dir",
                str(out_dir),
                "--page",
                "1",
                "--region",
                "1,dup,0,0,10,10",
                "--region",
                "1,dup,10,10,20,20",
            ],
            # Exceeds rotated page width (page 2 is 100 x 200 pt)
            [str(FIXTURE_PDF), "--output-dir", str(out_dir), "--page", "2", "--region", "2,wide,0,0,150,50"],
            # Page out of range
            [str(FIXTURE_PDF), "--output-dir", str(out_dir), "--page", "9"],
            # Missing PDF
            [str(self.root / "nope.pdf"), "--output-dir", str(out_dir)],
            # Missing --output-dir
            [str(FIXTURE_PDF)],
            # Unknown flag
            [str(FIXTURE_PDF), "--output-dir", str(out_dir), "--bogus"],
        ]
        for args in error_cases:
            with self.subTest(args=args):
                res = subprocess.run([str(SCRIPT_PATH), *args], capture_output=True, text=True)
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("drawing-review:", res.stderr)

    def test_unusable_output_dir_is_a_one_line_error(self):
        occupied = self.root / "occupied"
        occupied.write_text("a file, not a directory")
        locked = self.root / "locked"
        locked.mkdir()
        locked.chmod(0o555)
        cases = {
            "cannot create output directory": occupied,
            "cannot create output directory ": locked / "sub",
            "output directory is not writable": locked,
        }
        try:
            for message, out_dir in cases.items():
                with self.subTest(out_dir=out_dir.name):
                    res = subprocess.run(
                        [str(SCRIPT_PATH), str(FIXTURE_PDF), "--output-dir", str(out_dir), "--page", "1"],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(res.returncode, 1, res.stderr)
                    self.assertNotIn("Traceback", res.stderr)
                    self.assertTrue(res.stderr.startswith(f"drawing-review: {message.strip()}"), res.stderr)
                    self.assertEqual(len(res.stderr.strip().splitlines()), 1, res.stderr)
        finally:
            locked.chmod(0o755)
        self.assertEqual(occupied.read_text(), "a file, not a directory")
        self.assertEqual(list(locked.iterdir()), [])

    def test_help_flag(self):
        res = subprocess.run([str(SCRIPT_PATH), "--help"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0)
        self.assertIn("review-images.json", res.stdout)

    def test_symlink_invocation(self):
        link = self.root / "drawing-review-link"
        link.symlink_to(SCRIPT_PATH)
        out_dir = self.root / "via-link"
        res = subprocess.run(
            [str(link), str(FIXTURE_PDF), "--output-dir", str(out_dir), "--page", "1", "--overview-dpi", "72"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(len(data["overview"]), 1)
        self.assertTrue(Path(data["overview"][0]["image"]).is_file())


if __name__ == "__main__":
    unittest.main()
