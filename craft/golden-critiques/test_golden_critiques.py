"""Unit tests for the golden-critiques craft module."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import golden_critiques as gc  # noqa: E402


TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
    b"\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)


class GoldenCritiquesTests(unittest.TestCase):
    def _make_sample_root(self, tmp: Path) -> tuple[Path, Path]:
        mod_root = tmp / "golden-critiques"
        spec_dir = mod_root / "specimens" / "sample-screen"
        spec_dir.mkdir(parents=True)
        (spec_dir / "screen.png").write_bytes(TINY_PNG)
        quote = "Where are the players? This top bar kicks you out in one tap."
        (spec_dir / "specimen.json").write_text(
            json.dumps(
                {
                    "slug": "sample-screen",
                    "title": "Sample Screen",
                    "date": "2026-12-20",
                    "project": "demoapp",
                    "platform": "iPadOS",
                    "screen": "screen.png",
                    "public_safe": True,
                    "context": "A sample solo game screen.",
                    "blind_prompt": "Critique this screen from the player's perspective.",
                    "verbatim_critique": [{"speaker": "Derek", "text": quote}],
                    "failure_classes": [
                        {
                            "id": "exit-trap",
                            "name": "One-tap exit trap",
                            "symptom": "Back button sits live on top bar.",
                            "bar": "Guard active-session exit behind pause.",
                            "excerpt": "This top bar kicks you out in one tap.",
                            "idioms": ["exit-friction"],
                        }
                    ],
                    "design_truths": [],
                    "idioms": ["exit-friction"],
                }
            ),
            encoding="utf-8",
        )
        idioms = tmp / "glossary.json"
        idioms.write_text(
            json.dumps({"entries": [{"slug": "exit-friction", "term": "Exit friction"}]}),
            encoding="utf-8",
        )
        return mod_root, idioms

    def test_sync_and_validate_pass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mod_root, idioms = self._make_sample_root(Path(td))
            self.assertEqual(gc.main(["--root", str(mod_root), "--idioms-json", str(idioms), "sync"]), 0)
            self.assertEqual(gc.main(["--root", str(mod_root), "--idioms-json", str(idioms), "validate"]), 0)
            self.assertTrue((mod_root / "references" / "index.md").is_file())
            self.assertTrue((mod_root / "gallery.html").is_file())

    def test_positive_example_needs_no_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root, idioms = self._make_sample_root(Path(td))
            spec = gc.discover_specimens(root)[0]
            catalog = gc.load_idiom_catalog(idioms)
            spec["failure_classes"] = []
            self.assertTrue(gc.validate_specimen(spec, catalog))
            quote = "I love the little fan. I can count the cards."
            spec["verbatim_critique"] = [{"speaker": "Example", "text": quote}]
            spec["design_truths"] = [{
                "id": "fan", "principle": "Small fan", "why": "Countable cards", "excerpt": quote,
            }]
            self.assertEqual(gc.validate_specimen(spec, catalog), [])
            gallery = gc.render_gallery_html([spec], catalog, root / "gallery.html")
            self.assertIn("Countable cards", gallery)
            self.assertNotIn("Failure classes exposed", gallery)
            spec["design_truths"][0]["excerpt"] = "A guess"
            self.assertTrue(any("verbatim substring" in e for e in gc.validate_specimen(spec, catalog)))

    def test_validate_catches_paraphrased_excerpt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mod_root, idioms = self._make_sample_root(Path(td))
            meta = mod_root / "specimens" / "sample-screen" / "specimen.json"
            data = json.loads(meta.read_text(encoding="utf-8"))
            data["failure_classes"][0]["excerpt"] = "Paraphrased words not in quote"
            meta.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(
                gc.main(["--root", str(mod_root), "--idioms-json", str(idioms), "validate", "--skip-index-check"]),
                2,
            )

    def test_validate_catches_unknown_idiom_and_private_flag(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mod_root, idioms = self._make_sample_root(Path(td))
            meta = mod_root / "specimens" / "sample-screen" / "specimen.json"
            data = json.loads(meta.read_text(encoding="utf-8"))
            data["idioms"] = ["does-not-exist"]
            data["public_safe"] = False
            meta.write_text(json.dumps(data), encoding="utf-8")
            spec = gc.load_specimen(meta.parent)
            errs = gc.validate_specimen(spec, gc.load_idiom_catalog(idioms))
            self.assertTrue(any("public_safe" in e for e in errs))
            self.assertTrue(any("does-not-exist" in e for e in errs))

    def test_blind_sandbox_strips_answers_and_slug(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mod_root, idioms = self._make_sample_root(Path(td))
            out_dir = Path(td) / "cal-out"
            rc = gc.main(
                [
                    "--root",
                    str(mod_root),
                    "--idioms-json",
                    str(idioms),
                    "calibrate",
                    "sample-screen",
                    "--runner",
                    "dry-run",
                    "--out",
                    str(out_dir),
                ]
            )
            self.assertEqual(rc, 0)
            sandbox = out_dir / "sample-screen" / "blind-sandbox"
            files = {p.name for p in sandbox.iterdir()}
            self.assertEqual(files, {"screen.png", "blind-prompt.txt"})
            prompt_text = (sandbox / "blind-prompt.txt").read_text(encoding="utf-8")
            self.assertNotIn("kicks you out in one tap", prompt_text)
            self.assertNotIn("exit-friction", prompt_text)
            self.assertTrue((out_dir / "sample-screen" / "rubric.md").is_file())
            self.assertTrue((out_dir / "sample-screen" / "calibration.html").is_file())

    def test_add_scaffolds_and_syncs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            mod_root, idioms = self._make_sample_root(tmp)
            img = tmp / "shot.png"
            img.write_bytes(TINY_PNG)
            rc = gc.main(
                [
                    "--root",
                    str(mod_root),
                    "--idioms-json",
                    str(idioms),
                    "add",
                    "second-screen",
                    "--image",
                    str(img),
                    "--project",
                    "bomcad",
                    "--platform",
                    "macOS",
                    "--title",
                    "Second Screen",
                    "--context",
                    "A ledger view.",
                    "--quote",
                    "Why is the primary action buried below five badges?",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(gc.main(["--root", str(mod_root), "--idioms-json", str(idioms), "validate"]), 0)

    def test_cli_wrapper_executes(self) -> None:
        cli = ROOT / "golden-critiques"
        proc = subprocess.run([sys.executable, str(cli), "--help"], text=True, capture_output=True)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("calibrate", proc.stdout)


if __name__ == "__main__":
    unittest.main()
