#!/usr/bin/env python3
"""Unit tests for craft-mount 4-client repo skill mounting."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

CRAFT_MOUNT = Path(__file__).resolve().parent / "craft-mount"


class CraftMountTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.harness = self.root / "harness"
        self.repo = self.root / "product-a"
        self.repo.mkdir(parents=True)

        # Create two fake craft modules
        for name, desc in [
            ("visual-proof", "Generate visual proof sheets and grayscale squint tests."),
            ("print-press", "Compile and preflight print PDFs against Lulu bleed specs."),
        ]:
            mod = self.harness / "craft" / name
            (mod / "references").mkdir(parents=True)
            (mod / "SKILL.md").write_text(
                f"---\nname: {name}\ndescription: {desc}\n---\n\n# {name}\n",
                encoding="utf-8",
            )
            (mod / "references" / "spec.md").write_text("spec\n", encoding="utf-8")

        # Create a hand-authored repo-local skill that must NEVER be deleted
        local = self.repo / ".agents" / "skills" / "local-only"
        local.mkdir(parents=True)
        (local / "SKILL.md").write_text("---\nname: local-only\ndescription: local\n---\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            ["python3", str(CRAFT_MOUNT), "--harness", str(self.harness), *args],
            capture_output=True,
            text=True,
            check=True,
        )

    def test_add_sync_status_drift_and_remove(self):
        # 1. List
        out = self.run_cli("list").stdout
        self.assertIn("visual-proof", out)
        self.assertIn("print-press", out)

        # 2. Add both modules
        self.run_cli("add", "visual-proof", "print-press", "--repo", str(self.repo))
        for name in ("visual-proof", "print-press"):
            ag = self.repo / ".agents" / "skills" / name
            self.assertTrue((ag / "SKILL.md").is_file())
            self.assertFalse(ag.is_symlink(), "Antigravity confinement requires real dir")
            self.assertTrue((ag / "references" / "spec.md").is_file())
            cl = self.repo / ".claude" / "skills" / name
            self.assertTrue(cl.is_symlink())
            self.assertEqual(os.readlink(cl), f"../../.agents/skills/{name}")
            self.assertTrue((cl / "SKILL.md").is_file())

        # 3. Status reports ok + preserves local-only
        st = json.loads(self.run_cli("status", str(self.repo), "--json").stdout)
        self.assertEqual({m["module"]: m["state"] for m in st["mounted"]}, {"visual-proof": "ok", "print-press": "ok"})
        self.assertEqual(st["local_skills"], ["local-only"])

        # 4. Upstream edit is detected as drift, then healed on sync
        (self.harness / "craft" / "visual-proof" / "SKILL.md").write_text(
            "---\nname: visual-proof\ndescription: Updated description.\n---\n",
            encoding="utf-8",
        )
        st2 = json.loads(self.run_cli("status", str(self.repo), "--json").stdout)
        self.assertEqual(dict((m["module"], m["state"]) for m in st2["mounted"])["visual-proof"], "drifted")
        self.run_cli("sync", str(self.repo))
        st3 = json.loads(self.run_cli("status", str(self.repo), "--json").stdout)
        self.assertEqual(dict((m["module"], m["state"]) for m in st3["mounted"])["visual-proof"], "ok")

        # 5. Remove prunes managed skill cleanly without touching local-only
        self.run_cli("remove", "print-press", "--repo", str(self.repo))
        self.assertFalse((self.repo / ".agents" / "skills" / "print-press").exists())
        self.assertFalse((self.repo / ".claude" / "skills" / "print-press").exists())
        self.assertTrue((self.repo / ".agents" / "skills" / "local-only" / "SKILL.md").is_file())


if __name__ == "__main__":
    unittest.main()
