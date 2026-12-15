#!/usr/bin/env python3
"""Tests for disk-watch's choice of what to remove. Run: python3 test_disk_watch.py"""

import importlib.machinery
import importlib.util
import json
import os
import tempfile
import time
import unittest
from unittest.mock import patch
from pathlib import Path

HERE = Path(__file__).resolve().parent
loader = importlib.machinery.SourceFileLoader("disk_watch", str(HERE / "disk-watch"))
spec = importlib.util.spec_from_loader("disk_watch", loader)
dw = importlib.util.module_from_spec(spec)
loader.exec_module(dw)

NOW = time.time()
REGISTRY = "/Users/x/.cargo/registry/src/index.crates.io-0000/"


def unit(root, package, digest, target, source, minutes_ago, profile=1):
    """A build unit as Cargo 1.100 lays it out: build/<package>/<hash>/{fingerprint,out}."""
    unit_dir = root / "debug/build" / package / digest
    (unit_dir / "fingerprint").mkdir(parents=True)
    (unit_dir / "out").mkdir()
    for name in (target, f"dep-{target}", "invoked.timestamp"):
        (unit_dir / "fingerprint" / name).write_text("x")
    fingerprint = {"features": '["default"]', "profile": profile, "rustflags": [], "target": 7, "compile_kind": 0}
    (unit_dir / "fingerprint" / f"{target}.json").write_text(json.dumps(fingerprint))
    (unit_dir / "out" / f"{package}-{digest}.d").write_text(f"out: {source}src/lib.rs\n")
    (unit_dir / "out" / f"lib{package}-{digest}.rlib").write_bytes(b"\0" * 8192)
    stamp = NOW - minutes_ago * 60
    for path in (unit_dir / "fingerprint").iterdir():
        os.utime(path, (stamp, stamp))
    return unit_dir


def incremental(root, name, minutes_ago):
    cache = root / "debug/incremental" / name
    cache.mkdir(parents=True)
    stamp = NOW - minutes_ago * 60
    os.utime(cache, (stamp, stamp))
    return cache


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "work" / "target"
        self.root.parent.mkdir()
        (self.root.parent / "Cargo.lock").write_text(
            '[[package]]\nname = "app"\nversion = "0.1.0"\n\n'
            '[[package]]\nname = "serde"\nversion = "1.0.2"\nsource = "registry+https://x"\n')
        local = str(self.root.parent) + "/crates/app/"
        self.app_old = unit(self.root, "app", "1" * 16, "lib-app", local, 300)
        self.app_new = unit(self.root, "app", "2" * 16, "lib-app", local, 90)
        self.app_recent = unit(self.root, "app", "3" * 16, "lib-app", local, 100)
        self.app_test = unit(self.root, "app", "4" * 16, "test-lib-app", local, 400)
        self.app_alternate = unit(self.root, "app", "8" * 16, "lib-app", local, 120, profile=2)
        self.app_abandoned = unit(self.root, "app", "9" * 16, "lib-app", local, 400, profile=3)
        self.serde_gone = unit(self.root, "serde", "5" * 16, "lib-serde", REGISTRY + "serde-1.0.1/", 500)
        self.serde_new = unit(self.root, "serde", "6" * 16, "lib-serde", REGISTRY + "serde-1.0.2/", 200)
        self.serde_spare = unit(self.root, "serde", "7" * 16, "lib-serde", REGISTRY + "serde-1.0.2/", 600)
        self.inc_old = incremental(self.root, "app-aaaa", 120)
        self.inc_young = incremental(self.root, "app-cccc", 20)
        self.inc_new = incremental(self.root, "app-bbbb", 5)

    def tearDown(self):
        self.tmp.cleanup()

    def plan(self, running="", min_idle=10):
        garbage, superseded = dw.plan(dw.scan_root(self.root), NOW, running, min_idle * 60)
        return {u.path for u in garbage}, [u.path for u in superseded]

    def test_newest_build_of_each_target_stays(self):
        garbage, superseded = self.plan()
        for kept in (self.app_new, self.app_test, self.serde_new, self.inc_new):
            self.assertNotIn(kept, garbage)
            self.assertNotIn(kept, superseded)

    def test_rehashed_local_builds_and_replaced_caches_are_garbage(self):
        garbage, _ = self.plan()
        self.assertIn(self.app_old, garbage)
        self.assertIn(self.app_recent, garbage)
        self.assertIn(self.inc_old, garbage)

    def test_versions_gone_from_the_lockfile_are_garbage(self):
        garbage, _ = self.plan()
        self.assertIn(self.serde_gone, garbage)

    def test_alternate_configurations_wait_for_pressure_until_abandoned(self):
        garbage, superseded = self.plan()
        self.assertIn(self.app_alternate, superseded)
        self.assertIn(self.app_abandoned, garbage)

    def test_spare_builds_go_least_recently_built_first(self):
        garbage, superseded = self.plan()
        self.assertNotIn(self.serde_spare, garbage)
        self.assertEqual(superseded, [self.serde_spare, self.app_alternate, self.inc_young])

    def test_recent_builds_stay(self):
        garbage, superseded = self.plan(min_idle=120)
        for kept in (self.app_new, self.app_recent, self.inc_young):
            self.assertNotIn(kept, garbage)
            self.assertNotIn(kept, superseded)
        self.assertIn(self.app_old, garbage)

    def test_builds_a_running_compiler_names_stay(self):
        garbage, _ = self.plan(running=f"rustc --extern app={self.app_old}/out/libapp.rlib")
        self.assertNotIn(self.app_old, garbage)

    def test_a_rebuild_during_the_wait_stays(self):
        u = next(u for u in dw.scan_root(self.root) if u.path == self.app_old)
        self.assertTrue(dw.unchanged(u))
        (u.path / "fingerprint/invoked.timestamp").touch()
        self.assertFalse(dw.unchanged(u))

    def test_cargo_in_a_temporary_directory_uses_both_spellings(self):
        root = Path("/private/tmp/repo-test/target")
        with patch.object(dw, "run", return_value="CARGO_TARGET_DIR=/tmp/repo-test/target"):
            self.assertEqual(dw.busy_roots({root}, [(1, 0, "cargo build")]), {root})


class ScratchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = Path(tmp.name).resolve()
        self.pad = self.workspace / "scratchpad"
        self.root = self.pad / "target-journey"
        (self.root / "debug").mkdir(parents=True)
        (self.root / ".rustc_info.json").touch()
        (self.root / "debug/.cargo-lock").touch()
        self.binary = self.pad / "bin/bomcad-before"
        self.binary.parent.mkdir()
        self.binary.write_bytes(bytes.fromhex("cffaedfe"))
        self.binary.chmod(0o755)
        self.item = {"path": self.workspace, "title": "reader", "archived": False}

    def candidates(self, *, apps=frozenset({"Codex"}), opened=frozenset({"/dev/null"}),
                   commands="codex", age=4):
        return dict(dw.scratch_cleanup([self.item], time.time() + 3600 * age, apps, opened, commands))

    def test_unarchived_is_not_running(self):
        (self.pad / "report.md").touch()
        (self.pad / "bin/bomcad-owner").write_text("keep")
        (self.pad / "bin/bomcad-after2").symlink_to(self.binary)
        self.assertEqual(set(self.candidates()), {self.root, self.binary})
        self.assertFalse(self.candidates(age=1))

    def test_live_or_unknown_activity_protects_a_session(self):
        self.assertFalse(self.candidates(apps={"Claude"}))
        self.assertFalse(self.candidates(apps=None))
        self.assertFalse(self.candidates(opened=None))
        self.assertFalse(self.candidates(commands=""))
        self.assertFalse(self.candidates(commands=f"run {self.binary}"))
        self.assertFalse(self.candidates(opened={str(self.pad / "test.log")}))
        self.assertTrue(dw.references(Path("/private/tmp/example"), {"/tmp/example/file"}, "test"))

    def test_archive_and_target_with_a_checkout_stay(self):
        self.item["archived"] = True
        self.assertIn(self.workspace, self.candidates(age=25))
        (self.root / "debug/.git").write_text("gitdir: elsewhere")
        self.assertEqual(set(self.candidates(age=25)), {self.binary})

    def test_archived_reports_stay_beside_removable_builds(self):
        self.item["archived"] = True
        (self.pad / "report.md").write_text("keep")
        self.assertEqual(set(self.candidates(age=25)), {self.root, self.binary})

    def test_unfamiliar_target_contents_stay(self):
        (self.root / "project").mkdir()
        self.assertNotIn(self.root, self.candidates())

    def test_only_replaced_web_assets_go(self):
        dist = self.pad / "devws/dist"
        (dist / "assets").mkdir(parents=True)
        (dist / "index.html").write_text('<script src="assets/index-abCd_E-1.js"></script>')
        for name in ("index-abCd_E-1.js", "index-12345678.js", "vendor-12345678.js", "index-abcdefgh.css"):
            (dist / "assets" / name).touch()
        self.assertEqual(set(self.candidates()), {self.root, self.binary, dist / "assets/index-12345678.js"})

    def test_compiler_and_updater_caches_need_idle_owners(self):
        cache = self.workspace / "ModuleCache"
        cache.mkdir()
        package = self.workspace / ("b" * 64)
        package.write_bytes(b"Cr24 payload")
        with patch.object(dw, "module_cache", return_value=cache), patch.object(dw, "UPDATER", self.workspace):
            def pending(cmd, age=25):
                return dict(dw.idle_caches(time.time() + age * 3600, {"/dev/null"}, cmd))
            self.assertEqual(set(pending("codex")), {cache, package})
            self.assertFalse(pending("codex", 12))
            self.assertNotIn(cache, pending("/bin/clang -c"))
            self.assertNotIn(package, pending(str(package)))

    def test_protect_workspace_and_busy_temporary_builds_under_pressure(self):
        with patch.object(dw, "STALE_GLOBS", ()), patch.object(dw, "DEVELOPER", self.workspace / "repos"):
            def pending(repo, opened):
                return list(dw.stale_folders([self.root], time.time() + 25 * 3600, repo, opened, "codex"))
            self.assertFalse(pending(self.workspace, {"/dev/null"}))
            self.assertFalse(pending(Path("/elsewhere"), {str(self.pad / "serve.py")}))
            self.assertEqual(pending(Path("/elsewhere"), {"/dev/null"}), [self.root])

    def test_short_scratch_id_matches_what_claude_code_uses(self):
        # Observed 2026-12-14: this session id's scratch folder was /private/tmp/claude-501/s/137277494281.
        self.assertEqual(dw.short_scratch_id("90c8d3c7-9948-4f89-b66e-4ec6f28b3550"), "137277494281")


if __name__ == "__main__":
    unittest.main()
