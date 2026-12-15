#!/usr/bin/env python3
"""Tests for disk-watch's choice of what to remove. Run: python3 test_disk_watch.py"""

import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
from pathlib import Path

import disk_inventory as inventory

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


class InventoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.projects = self.home / "Developer"
        self.repo = self.projects / "project"
        self.repo.mkdir(parents=True)

    def test_nested_dependencies_and_live_imports_in_a_small_project(self):
        deps = self.repo / "hardware/board/editor/node_modules"
        imports = self.repo / ".cache/printer-control/imports"
        runs = self.repo / ".cache/runs"
        rust = self.home / "tmp/read/other/rust"
        for folder in (deps, imports, runs, rust):
            folder.mkdir(parents=True)
        (deps / "data").write_bytes(os.urandom(9 * inventory.MIB))
        (deps / "another").hardlink_to(deps / "data")
        (imports / "print").write_text("preserve")
        (runs / "video.part").write_text("recording")
        (rust / ".rustc_info.json").touch()
        sizes, _, partial, scanned = inventory.local_usage(
            [self.projects, self.home / "tmp"], self.home, {self.home / "tmp"}, None)
        self.assertEqual((scanned, partial), (2, set()))
        self.assertEqual(sizes[self.repo][0], "project")
        self.assertEqual(sizes[deps][0], "deps")
        self.assertLess(sizes[deps][1], 10 * inventory.MIB)
        self.assertEqual(sizes[imports][0], "imports")
        self.assertEqual(sizes[runs][0], "runs")
        self.assertEqual(sizes[rust][0], "build")
        self.assertEqual((imports / "print").read_text(), "preserve")
        self.assertEqual((runs / "video.part").read_text(), "recording")

    def test_skip_cloud_and_links_and_report_read_errors(self):
        cloud = self.home / "Documents"
        cloud.mkdir()
        (cloud / "archive").touch()
        (self.repo / "linked").symlink_to(cloud)
        blocked = self.projects / "blocked"
        blocked.mkdir()
        observed = []
        real = os.scandir

        def scan(path):
            observed.append(path)
            if path == blocked:
                raise PermissionError
            return real(path)
        worktree = self.home / "linked-checkout"
        worktree.mkdir()
        (worktree / ".git").write_text("gitdir: ../Documents/private")
        roots = list(inventory.local_roots(self.home, set(), None))
        self.assertNotIn(cloud, roots)
        with patch.object(os, "scandir", scan):
            sizes, stores, partial, _ = inventory.local_usage([self.projects, worktree], self.home, set(), None)
        self.assertEqual(sizes[worktree][0], "checkout")
        self.assertFalse(stores)
        self.assertEqual(partial, {self.projects})
        self.assertNotIn(cloud, observed)
        self.assertNotIn(self.repo / "linked", observed)

    def test_git_preview_uses_only_redundant_loose_objects(self):
        def git(*args, data=None):
            return subprocess.check_output(["git", "-C", str(self.repo), *args], input=data)
        git("init", "-q")
        duplicate = git("hash-object", "-w", "--stdin", data=b"already packed\n")
        unique = git("hash-object", "-w", "--stdin", data=b"unique\n")
        git("pack-objects", ".git/objects/pack/pack", data=duplicate)
        store = self.repo / ".git"
        other = self.home / "checkout"
        other.mkdir()
        subprocess.check_call(["git", "-C", str(other), "init", "-q"])
        (other / ".git/objects/info/alternates").write_text(str(store / "objects") + "\n")
        sizes, stores, _, _ = inventory.local_usage([self.projects, other], self.home, set(), None)
        self.assertCountEqual(stores, [store, other / ".git"])
        self.assertEqual(sizes[other][0], "checkout")
        key = duplicate.strip().decode()
        loose = store / "objects" / key[:2] / key[2:]
        self.assertEqual(inventory.duplicates(store), (1, loose.stat().st_blocks * 512, False))
        self.assertEqual(inventory.duplicates(other / ".git"), (0, 0, True))
        (self.home / "hardlink").hardlink_to(loose)
        self.assertEqual(inventory.duplicates(store), (1, 0, False))
        self.assertTrue(loose.exists())
        self.assertEqual(git("cat-file", "blob", unique.strip()), b"unique\n")

    def test_only_latest_complete_recording_counts_are_printed(self):
        status = '{"printer":"Mark1","pending_eviction":5,"path":"private"}'
        tail = status.replace('{"', '{\n"').replace('}', '\n}') + '\n'
        tail += '{\n"printer":"Mark1","pending_eviction":0,"evicted":2,"path":"private"\n}\n'
        tail += '{\n"printer":"Mark2","evicted":null,"active_or_recent":1\n}\n'
        tail += '{\n"printer":"Mark1","pending_eviction":8'
        self.assertEqual(inventory.recording_counts(tail),
                         {"Mark1": {"pending_eviction": 0, "evicted": 2}, "Mark2": {"active_or_recent": 1}})
        log = self.home / ".config/h2c-recordings/recordings.log"
        log.parent.mkdir(parents=True)
        log.write_text(tail)
        rows = list(inventory.archive_status(self.home, lambda *args: "\tstate = running\n\tsecret = private\n", NOW))
        self.assertIn("evicted 2", rows[0])
        self.assertIn("log unavailable", rows[1])
        self.assertNotIn("private", "".join(rows))

    def test_read_only_audit_and_private_growth_comparison(self):
        baseline = self.home / "inventory.json"
        sizes = {self.repo: ("project", inventory.MIB, NOW)}
        with patch.multiple(dw, HOME=self.home, HISTORY=self.home / "history.jsonl",
                            harnesses=set, open_paths=set, processes=list, module_cache=lambda: None,
                            free_bytes=lambda: 0, run=lambda *args: ""), \
                patch.object(inventory, "local_usage", return_value=(sizes, [], set(), 1)), \
                redirect_stdout(io.StringIO()) as report:
            dw.inventory()
            self.assertFalse(baseline.exists())
            dw.inventory(record=True)
            old = baseline.read_text()
            self.assertNotIn(str(self.repo), old)
            self.assertEqual(baseline.stat().st_mode & 0o077, 0)
            sizes[self.repo] = ("project", 11 * inventory.MIB, NOW)
            dw.inventory()
            self.assertIn("+10 MiB", report.getvalue())
            self.assertEqual(baseline.read_text(), old)
            self.assertFalse(dw.HISTORY.exists())


if __name__ == "__main__":
    unittest.main()
