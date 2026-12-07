#!/usr/bin/env python3
"""Unit tests for craft-mount 4-client repo skill mounting."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CRAFT_MOUNT = Path(__file__).resolve().parent / "craft-mount"


class CraftMountTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.harness = self.root / "harness"
        self.repo = self.root / "product-a"
        (self.repo / ".git").mkdir(parents=True)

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

        local = self.repo / ".agents" / "skills" / "local-only"
        local.mkdir(parents=True)
        (local / "SKILL.md").write_text("---\nname: local-only\ndescription: local\n---\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args, cwd=None):
        return subprocess.run(
            [sys.executable, str(CRAFT_MOUNT), "--harness", str(self.harness), *args],
            capture_output=True,
            text=True,
            cwd=cwd,
        )

    def ok(self, *args, cwd=None):
        res = self.cli(*args, cwd=cwd)
        self.assertEqual(res.returncode, 0, res.stderr)
        return res

    def states(self, repo=None):
        res = self.cli("status", str(repo or self.repo), "--json")
        return {m["module"]: m["state"] for m in json.loads(res.stdout)["mounted"]}, res.returncode

    def mounted(self, name, repo=None):
        return (repo or self.repo) / ".agents" / "skills" / name

    def test_add_sync_status_drift_and_remove(self):
        out = self.ok("list").stdout
        self.assertIn("visual-proof", out)
        self.assertIn("print-press", out)

        self.ok("add", "visual-proof", "print-press", "--repo", str(self.repo))
        for name in ("visual-proof", "print-press"):
            ag = self.mounted(name)
            self.assertTrue((ag / "SKILL.md").is_file())
            self.assertFalse(ag.is_symlink(), "Antigravity confinement requires real dir")
            self.assertTrue((ag / "references" / "spec.md").is_file())
            cl = self.repo / ".claude" / "skills" / name
            self.assertTrue(cl.is_symlink())
            self.assertEqual(os.readlink(cl), f"../../.agents/skills/{name}")
            self.assertTrue((cl / "SKILL.md").is_file())

        st = json.loads(self.ok("status", str(self.repo), "--json").stdout)
        self.assertEqual({m["module"]: m["state"] for m in st["mounted"]}, {"visual-proof": "ok", "print-press": "ok"})
        self.assertEqual(st["local_skills"], ["local-only"])

        (self.harness / "craft" / "visual-proof" / "SKILL.md").write_text(
            "---\nname: visual-proof\ndescription: Updated description.\n---\n",
            encoding="utf-8",
        )
        states, code = self.states()
        self.assertEqual(states["visual-proof"], "drifted")
        self.assertEqual(code, 1, "status must exit non-zero when a mount is not ok")
        self.assertIn("updated: visual-proof", self.ok("sync", str(self.repo)).stdout)
        self.assertEqual(self.states(), ({"visual-proof": "ok", "print-press": "ok"}, 0))

        self.ok("remove", "print-press", "--repo", str(self.repo))
        self.assertFalse(self.mounted("print-press").exists())
        self.assertFalse((self.repo / ".claude" / "skills" / "print-press").exists())
        self.assertTrue(self.mounted("local-only").joinpath("SKILL.md").is_file())

    def test_sync_leaves_current_mounts_untouched(self):
        self.ok("add", "visual-proof", "--repo", str(self.repo))
        skill = self.mounted("visual-proof") / "SKILL.md"
        os.utime(skill, (1_000_000_000, 1_000_000_000))
        out = self.ok("sync", str(self.repo)).stdout
        self.assertNotIn("updated", out)
        self.assertEqual(skill.stat().st_mtime, 1_000_000_000)

    def test_hand_authored_skill_with_a_module_name_is_never_overwritten(self):
        mine = self.mounted("visual-proof")
        mine.mkdir(parents=True)
        (mine / "SKILL.md").write_text("mine\n", encoding="utf-8")
        (mine / "local-notes.md").write_text("notes\n", encoding="utf-8")

        res = self.cli("add", "visual-proof", "print-press", "--repo", str(self.repo))
        self.assertEqual(res.returncode, 1)
        self.assertIn("hand-authored", res.stderr)
        self.assertEqual((mine / "SKILL.md").read_text(encoding="utf-8"), "mine\n")
        self.assertTrue((mine / "local-notes.md").is_file())
        self.assertFalse((self.repo / ".agents" / "craft.json").exists(), "manifest must not record a refused add")
        self.assertFalse(self.mounted("print-press").exists(), "a refused add must not half-sync")

        res = self.cli("add", "visual-proof", "--repo", str(self.repo), "--force")
        self.assertEqual(res.returncode, 1, "--force never overrides a hand-authored skill")
        self.assertTrue((mine / "local-notes.md").is_file())

    def test_real_directory_under_claude_skills_blocks_before_any_write(self):
        real = self.repo / ".claude" / "skills" / "visual-proof"
        real.mkdir(parents=True)
        (real / "SKILL.md").write_text("claude-only\n", encoding="utf-8")

        res = self.cli("add", "print-press", "visual-proof", "--repo", str(self.repo))
        self.assertEqual(res.returncode, 1)
        self.assertEqual((real / "SKILL.md").read_text(encoding="utf-8"), "claude-only\n")
        self.assertFalse(self.mounted("print-press").exists())
        self.assertFalse((self.repo / ".agents" / "craft.json").exists())

    def test_in_place_edit_is_reported_and_kept_unless_forced(self):
        self.ok("add", "visual-proof", "--repo", str(self.repo))
        skill = self.mounted("visual-proof") / "SKILL.md"
        skill.write_text(skill.read_text(encoding="utf-8") + "local line\n", encoding="utf-8")

        states, code = self.states()
        self.assertEqual((states["visual-proof"], code), ("modified", 1))

        res = self.cli("sync", str(self.repo))
        self.assertEqual(res.returncode, 1)
        self.assertIn("edited in place", res.stderr)
        self.assertIn("local line", skill.read_text(encoding="utf-8"))

        res = self.cli("remove", "visual-proof", "--repo", str(self.repo))
        self.assertEqual(res.returncode, 1)
        self.assertTrue(skill.is_file())
        self.assertEqual(json.loads((self.repo / ".agents" / "craft.json").read_text())["mount"], ["visual-proof"])

        self.ok("sync", str(self.repo), "--force")
        self.assertNotIn("local line", skill.read_text(encoding="utf-8"))
        self.assertEqual(self.states(), ({"visual-proof": "ok"}, 0))

    def test_extra_file_in_a_mounted_copy_counts_as_an_edit(self):
        self.ok("add", "visual-proof", "--repo", str(self.repo))
        (self.mounted("visual-proof") / "local-notes.md").write_text("notes\n", encoding="utf-8")
        self.assertEqual(self.states(), ({"visual-proof": "modified"}, 1))

    def test_one_bad_repo_does_not_stop_the_others(self):
        parent = self.root / "dev"
        for name, manifest in [
            ("a-bad", '{"mount": ["no-such-module"]}'),
            ("b-broken", "{not json"),
            ("c-good", '{"mount": ["visual-proof"]}'),
        ]:
            (parent / name / ".agents").mkdir(parents=True)
            (parent / name / ".agents" / "craft.json").write_text(manifest, encoding="utf-8")

        res = self.cli("sync", "--all-under", str(parent))
        self.assertEqual(res.returncode, 1)
        self.assertIn("no-such-module", res.stderr)
        self.assertIn("invalid JSON", res.stderr)
        self.assertNotIn("Traceback", res.stderr)
        self.assertTrue((self.mounted("visual-proof", parent / "c-good") / "SKILL.md").is_file())

    def test_outside_a_repository_needs_an_explicit_repo(self):
        loose = self.root / "loose"
        loose.mkdir()
        for args in (("add", "visual-proof"), ("sync",), ("status",)):
            res = self.cli(*args, cwd=loose)
            self.assertEqual(res.returncode, 1, args)
            self.assertIn("not inside a git repository", res.stderr)
        self.assertEqual(list(loose.iterdir()), [])

    def test_manifest_keeps_keys_it_does_not_own(self):
        (self.repo / ".agents" / "craft.json").write_text('{"note": "kept", "mount": []}', encoding="utf-8")
        self.ok("add", "visual-proof", "--repo", str(self.repo))
        data = json.loads((self.repo / ".agents" / "craft.json").read_text(encoding="utf-8"))
        self.assertEqual(data, {"note": "kept", "mount": ["visual-proof"]})

    def test_quoted_description_lists_without_quotes(self):
        (self.harness / "craft" / "visual-proof" / "SKILL.md").write_text(
            '---\nname: visual-proof\ndescription: "Sheets: contact, squint, and loupe."\n---\n',
            encoding="utf-8",
        )
        out = self.ok("list").stdout
        self.assertIn("Sheets: contact, squint, and loupe.", out)
        self.assertNotIn('"Sheets', out)


if __name__ == "__main__":
    unittest.main()
