#!/usr/bin/env python3
"""Unit tests for harness-sync. Run: python3 test_harness_sync.py"""

import importlib.machinery
import importlib.util
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
loader = importlib.machinery.SourceFileLoader("harness_sync", str(HERE / "harness-sync"))
spec = importlib.util.spec_from_loader("harness_sync", loader)
hs = importlib.util.module_from_spec(spec)
loader.exec_module(hs)


class HarnessSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="harness-sync-test-")
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        self.dev = self.home / "Developer"
        self.harness = self.dev / "harness"
        self.dev.mkdir()
        self.harness.mkdir()
        (self.harness / ".git").mkdir()

        # Default Antigravity app_storage with external links enabled.
        ag_storage = self.home / "Library/Application Support/antigravity/app_storage.json"
        ag_storage.parent.mkdir(parents=True)
        ag_storage.write_text(json.dumps({"defaultLinkOpenTarget": "external"}), encoding="utf-8")

    def _make_repo(self, name: str) -> Path:
        repo = self.dev / name
        repo.mkdir(parents=True, exist_ok=True)
        (repo / ".git").mkdir(exist_ok=True)
        return repo

    def test_clean_workspace_exits_zero(self):
        repo = self._make_repo("alpha")
        (repo / "AGENTS.md").write_text("# Alpha\n", encoding="utf-8")
        (repo / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
        # harness/claude/CLAUDE.md is the global Claude adapter, not a project subdir needing AGENTS.md.
        (self.harness / "claude").mkdir()
        (self.harness / "claude" / "CLAUDE.md").write_text("# Global Claude adapter\n", encoding="utf-8")
        res = hs.run_audit(self.dev, self.harness, self.home, fix=False)
        self.assertTrue(res["ok"])
        self.assertEqual(res["issues"], [])

    def test_agents_shims_detects_and_fixes_missing_claude_shims_including_subdirs(self):
        site = self._make_repo("derekbreden.com")
        (site / "AGENTS.md").write_text("# Root\n", encoding="utf-8")
        for sub in ("grail", "idioms"):
            (site / sub).mkdir()
            (site / sub / "AGENTS.md").write_text(f"# {sub}\n", encoding="utf-8")

        legacy = self._make_repo("meremetaphor")
        (legacy / "CLAUDE.md").write_text("# Legacy Claude only\n", encoding="utf-8")

        conflicting = self._make_repo("truce-web")
        (conflicting / "AGENTS.md").write_text("# Truce\n", encoding="utf-8")
        (conflicting / "CLAUDE.md").write_text("# Separate claude\n", encoding="utf-8")
        (conflicting / "GEMINI.md").write_text("# Stale gemini\n", encoding="utf-8")

        # Audit first (read-only)
        res = hs.run_audit(self.dev, self.harness, self.home, fix=False)
        self.assertFalse(res["ok"])
        self.assertEqual(res["summary"]["fixable_count"], 3)
        self.assertFalse((site / "CLAUDE.md").exists())

        # Fix creates missing @AGENTS.md shims without clobbering custom CLAUDE.md or GEMINI.md
        fixed_res = hs.run_audit(self.dev, self.harness, self.home, fix=True)
        self.assertEqual(fixed_res["summary"]["fixed_count"], 3)
        self.assertEqual((site / "CLAUDE.md").read_text(encoding="utf-8"), "@AGENTS.md\n")
        self.assertEqual((site / "grail/CLAUDE.md").read_text(encoding="utf-8"), "@AGENTS.md\n")
        self.assertEqual((site / "idioms/CLAUDE.md").read_text(encoding="utf-8"), "@AGENTS.md\n")
        self.assertEqual((conflicting / "CLAUDE.md").read_text(encoding="utf-8"), "# Separate claude\n")
        # Remaining 3 manual issues: meremetaphor CLAUDE-only, truce-web divergent CLAUDE, truce-web GEMINI.md
        self.assertEqual(len(fixed_res["issues"]), 3)

    def test_project_memory_wiring_check_and_fix(self):
        repo = self._make_repo("bomcad")
        mem_dir = self.harness / "memory" / "projects" / "bomcad"
        mem_dir.mkdir(parents=True)
        (mem_dir / "MEMORY.md").write_text("# Bomcad\n", encoding="utf-8")

        res = hs.run_audit(self.dev, self.harness, self.home, fix=False)
        self.assertEqual(res["summary"]["by_check"].get("project_memory"), 3)

        fixed_res = hs.run_audit(self.dev, self.harness, self.home, fix=True)
        self.assertTrue(fixed_res["ok"], fixed_res["issues"])
        self.assertEqual(fixed_res["summary"]["fixed_count"], 3)
        self.assertIn("memory/projects/bomcad/MEMORY.md", (repo / ".agents/rules/memory-index.md").read_text())
        self.assertIn("memory/projects/bomcad/MEMORY.md", (repo / "opencode.jsonc").read_text())
        claude_link = self.home / ".claude/projects" / hs._encode_claude_project(repo) / "memory"
        self.assertTrue(claude_link.is_symlink())
        self.assertEqual(claude_link.resolve(), mem_dir.resolve())

    def test_plugin_and_cli_version_freshness(self):
        repo = self._make_repo("bomcad")
        (repo / "Cargo.toml").write_text('[workspace.package]\nversion = "2.4.44"\n', encoding="utf-8")

        manifest = self.home / ".gemini/config/plugins/bomcad/.antigravity-plugin/plugin.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"name": "bomcad", "version": "0.1.0"}), encoding="utf-8")

        cli = self.home / ".local/bin/bomcad"
        cli.parent.mkdir(parents=True)
        cli.write_text("#!/bin/sh\necho 'bomcad 0.1.0'\n", encoding="utf-8")
        cli.chmod(0o755)

        res = hs.run_audit(self.dev, self.harness, self.home, fix=False)
        self.assertEqual(res["summary"]["by_check"].get("plugin_freshness"), 2)

        # Updating both clears the drift
        manifest.write_text(json.dumps({"name": "bomcad", "version": "2.4.44"}), encoding="utf-8")
        cli.write_text("#!/bin/sh\necho 'bomcad 2.4.44'\n", encoding="utf-8")
        res2 = hs.run_audit(self.dev, self.harness, self.home, fix=False)
        self.assertTrue(res2["ok"], res2["issues"])

    def test_stray_gemini_projects_and_active_codex_automations(self):
        proj_dir = self.home / ".gemini/config/projects"
        proj_dir.mkdir(parents=True)
        keep_dev = proj_dir / "1111.json"
        keep_dev.write_text(json.dumps({
            "id": "1111",
            "name": "bomcad",
            "projectResources": {"resources": [{"gitFolder": {"folderUri": "file:///Users/x/Developer/bomcad"}}]},
        }))
        keep_cli = proj_dir / "default-cli-project.json"
        keep_cli.write_text(json.dumps({"id": "default-cli-project", "name": "CLI Project", "projectResources": {}}))
        keep_sidecar = proj_dir / "2222.json"
        keep_sidecar.write_text(json.dumps({"id": "2222", "name": "swarm/swarm_board", "sidecar": {"sidecarId": "swarm/swarm_board"}}))

        stray_tmp = proj_dir / "3333.json"
        stray_tmp.write_text(json.dumps({
            "id": "3333",
            "name": "solo-abc",
            "projectResources": {"resources": [{"folderUri": "file:///private/tmp/bomcad-ux-handoff/solo-abc"}]},
        }))
        stray_reader = proj_dir / "4444.json"
        stray_reader.write_text(json.dumps({
            "id": "4444",
            "name": "reader-folder",
            "projectResources": {"resources": [{"folderUri": "file:///Users/x/Library/Application Support/Claude/side-session-notes/abc/journeys/v2/reader-folder"}]},
        }))

        auto = self.home / ".codex/automations/dead-auto/automation.toml"
        auto.parent.mkdir(parents=True)
        auto.write_text('name = "Old loop"\nstatus = "ACTIVE"\nrrule = "FREQ=HOURLY;INTERVAL=1"\n', encoding="utf-8")

        res = hs.run_audit(self.dev, self.harness, self.home, fix=False)
        self.assertEqual(res["summary"]["by_check"].get("gemini_projects"), 2)
        self.assertEqual(res["summary"]["by_check"].get("codex_automations"), 1)

        fixed_res = hs.run_audit(self.dev, self.harness, self.home, fix=True)
        self.assertEqual(fixed_res["summary"]["fixed_count"], 2)
        self.assertFalse(stray_tmp.exists())
        self.assertFalse(stray_reader.exists())
        self.assertTrue(keep_dev.exists())
        self.assertTrue(keep_cli.exists())
        self.assertTrue(keep_sidecar.exists())
        # Codex automation is flagged (not silently deleted by --fix)
        self.assertTrue(auto.exists())
        self.assertEqual(fixed_res["summary"]["by_check"].get("codex_automations"), 1)

    def test_cli_json_and_exit_codes(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = hs.main(["--check", "--json", "--dev-root", str(self.dev), "--harness-dir", str(self.harness), "--home", str(self.home)])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["ok"])


if __name__ == "__main__":
    unittest.main()
