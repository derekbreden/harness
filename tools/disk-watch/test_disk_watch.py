#!/usr/bin/env python3
"""Tests for disk-watch's choice of what to remove. Run: python3 test_disk_watch.py"""

import importlib.machinery
import importlib.util
import io
import json
import os
import plistlib
import sqlite3
import subprocess
import tempfile
import time
import unittest
from contextlib import closing, redirect_stdout
from datetime import datetime, timezone
from unittest.mock import patch
from pathlib import Path

import disk_inventory as inventory
import archive_cleanup as archives
import temp_copies as copies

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

    def test_agent_worktree_builds_are_scanned_but_never_removed_whole(self):
        home = Path(self.tmp.name) / "home"
        project = home / "Developer" / "bomcad"
        worktree = project / ".claude" / "worktrees" / "agent-a985dc8f0d07db6ab" / "target"
        (worktree / "debug" / "build").mkdir(parents=True)
        with patch.object(dw, "HOME", home), patch.object(dw, "DEVELOPER", home / "Developer"), \
                patch.object(dw, "STALE_GLOBS", ()), patch.object(dw, "owned", return_value=True):
            self.assertIn(worktree, dw.target_roots())
            self.assertFalse(list(dw.stale_folders([worktree], NOW + 25 * 3600, project, {"/dev/null"}, "codex")))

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

    def test_target_with_a_checkout_stays(self):
        (self.root / "debug/.git").write_text("gitdir: elsewhere")
        self.assertEqual(set(self.candidates(age=25)), {self.binary})

    def test_reports_stay_beside_removable_builds_of_unarchived_sessions(self):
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

    def test_antigravity_scratch_and_worktree_targets_scanned_and_pruned_safely(self):
        home = self.workspace / "home"
        agy = home / ".gemini/antigravity"
        idle_target = agy / "brain/idle-conv/scratch/app/target"
        active_target = agy / "brain/active-conv/scratch/target"
        worktree_target = agy / "worktrees/swarm-worker-1/target"
        for t in (idle_target, active_target, worktree_target):
            (t / "debug/build").mkdir(parents=True)
            (t / ".rustc_info.json").touch()
            (t / "debug/.cargo-lock").touch()
        # Non-disposable extra folder inside a scratch target stays protected.
        guarded_target = agy / "brain/guarded-conv/scratch/target-keep"
        (guarded_target / "debug/build").mkdir(parents=True)
        (guarded_target / ".rustc_info.json").touch()
        (guarded_target / "debug/.cargo-lock").touch()
        (guarded_target / "custom-data").mkdir()

        with closing(sqlite3.connect(agy / "conversation_summaries.db")) as conn:
            conn.execute(
                "CREATE TABLE conversation_summaries "
                "(conversation_id text PRIMARY KEY, status text, not_fully_idle integer)"
            )
            conn.executemany(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?)",
                [
                    ("idle-conv", "CASCADE_RUN_STATUS_IDLE", 0),
                    ("active-conv", "CASCADE_RUN_STATUS_RUNNING", 1),
                    ("guarded-conv", "CASCADE_RUN_STATUS_IDLE", 0),
                ],
            )
            conn.commit()

        with patch.object(dw, "HOME", home), patch.object(dw, "DEVELOPER", home / "Developer"), \
                patch.object(dw, "SCRATCH", home / "no-scratch"), patch.object(dw, "TEMP", home / "no-tmp"):
            (home / "Developer").mkdir()
            (home / "no-tmp").mkdir()
            roots = dw.target_roots()
            self.assertIn(idle_target, roots)
            self.assertIn(active_target, roots)
            self.assertIn(worktree_target, roots)

            future = time.time() + 4 * 3600
            found = dict(dw.antigravity_scratch_cleanup(future, {"/dev/null"}, "antigravity"))
            self.assertEqual(found, {idle_target: "idle Antigravity scratch builds"})

            # Open file inside idle-conv protects its scratch target.
            self.assertEqual(
                dict(dw.antigravity_scratch_cleanup(future, {str(agy / "brain/idle-conv/notes.md")}, "antigravity")),
                {},
            )
            # Recent (< STALE_CONFIG) scratch target stays.
            self.assertEqual(
                dict(dw.antigravity_scratch_cleanup(time.time() + 300, {"/dev/null"}, "antigravity")),
                {},
            )


class ArchiveCleanupTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.session = "9cb626d8-2d5e-44d2-bc89-23a792605c02"
        self.scratch = self.root / dw.short_scratch_id(self.session)
        self.scratch.mkdir()
        self.report = self.scratch / "report.md"
        self.report.write_text("Generated report")

    def test_live_claude_record_outweighs_archived_alias(self):
        sessions = self.root / "sessions"
        parent = sessions / "org/project"
        parent.mkdir(parents=True)
        (parent / "local_1.json").write_text(json.dumps({"lastAssistantCliSessionId": self.session}))
        (parent / "local_2.json").write_text(json.dumps({"cliSessionId": self.session, "isArchived": True}))
        with patch.object(dw, "SESSIONS", sessions):
            for sid in (self.session, self.scratch.name):
                self.assertFalse(dw.session_records()[sid]["archived"])

    def test_archived_scratch_rechecked_before_action(self):
        item = {"path": self.scratch, "archived": True}
        elsewhere = {str(self.root / "other")}
        removed = []

        def take(path, size, why, *, prepare):
            self.assertTrue(prepare())
            removed.append(path)

        args = ([item], {"Claude", "Codex"}, elsewhere, "tool", take, False)
        with patch.object(dw, "projects", return_value=[]), \
             patch.object(copies, "mounted_images", return_value=set()), \
             patch.object(dw, "processes", return_value=[(-1, 0, "tool")]):
            with patch.object(dw, "session_records", return_value={self.scratch.name: item}), \
                 patch.object(dw, "open_paths", return_value={str(self.report)}):
                dw.cleanup_archives(*args)
            self.assertEqual(removed, [])
            with patch.object(dw, "session_records", return_value={}), \
                 patch.object(dw, "open_paths", return_value=elsewhere):
                dw.cleanup_archives(*args)
            self.assertEqual(removed, [])
            with patch.object(dw, "session_records", return_value={self.scratch.name: item}), \
                 patch.object(dw, "open_paths", return_value=elsewhere):
                dw.cleanup_archives(*args)
            self.assertEqual(removed, [self.scratch])

    def test_registered_worktree_requires_saved_clean_work(self):
        main = self.root / "project"
        worktree = self.scratch / "worktree"
        git = copies.git
        git(self.root, "init", str(main))
        (main / "source").write_text("kept")
        git(main, "add", "source")
        git(main, "-c", "user.name=Disk Test", "-c", "user.email=test@example.invalid",
            "commit", "-m", "fixture")
        git(main, "worktree", "add", "--detach", str(worktree), "HEAD")
        (worktree / "source").write_text("unsaved")
        self.assertIsNone(archives.archived_claude_plan(self.scratch, [main], {}))
        git(worktree, "add", "source")
        git(worktree, "-c", "user.name=Disk Test", "-c", "user.email=test@example.invalid",
            "commit", "-m", "detached work")
        self.assertIsNone(archives.archived_claude_plan(self.scratch, [main], {}))
        git(main, "branch", "preserve-work", git(worktree, "rev-parse", "HEAD").strip())
        _, registered = archives.archived_claude_plan(self.scratch, [main], {})
        self.assertEqual(registered, {worktree: main})
        self.assertTrue(archives.remove_worktrees(registered))
        self.assertFalse(worktree.exists())
        self.assertNotIn(str(worktree), git(main, "worktree", "list", "--porcelain"))
        self.assertEqual(git(main, "show", "preserve-work:source"), "unsaved")

    def test_codex_archive_uses_id_and_requires_closed_app(self):
        store = self.root / ".codex"
        viz = store / "visualizations"
        archived, live, unknown = [viz / date / f"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa{suffix}"
                                   for date, suffix in (("2026/11/01", 1), ("2026/12/01", 2), ("2026/12/02", 3))]
        for path in archived, live, unknown:
            path.mkdir(parents=True)
        transcripts = store / "archived_sessions"
        transcripts.mkdir()
        (transcripts / "history.jsonl").write_text("{}")
        with sqlite3.connect(store / "state_5.sqlite") as conn:
            conn.execute("create table threads (id text, archived integer)")
            conn.executemany("insert into threads values (?, ?)", [(archived.name, 1), (live.name, 0)])
        self.assertEqual(list(archives.archived_codex_paths(self.root, dw.owned)), [archived])
        elsewhere = {str(self.root / "other")}

        def take(path, size, why):
            self.assertEqual(path, archived)
            return dw.remove(path)

        with patch.object(dw, "HOME", self.root), patch.object(dw, "open_paths", return_value=elsewhere), \
             patch.object(dw, "processes", return_value=[(-1, 0, "tool")]), \
             patch.object(copies, "mounted_images", return_value=set()):
            with patch.object(dw, "harnesses", return_value={"Codex"}):
                dw.cleanup_archives([], set(), elsewhere, "tool", take, False)
            self.assertTrue(archived.is_dir())
            with patch.object(dw, "harnesses", return_value=set()):
                dw.cleanup_archives([], set(), elsewhere, "tool", take, False)
        self.assertFalse(archived.parent.parent.exists())
        self.assertTrue(live.is_dir())
        self.assertTrue(unknown.is_dir())
        self.assertTrue((transcripts / "history.jsonl").is_file())


class TempCopyTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.project = self.root / "bomcad"
        self.path = self.root / "bomcad-test.a1b2c3"
        # The cutoff is after fixture creation so that macOS birth times are old.
        self.cutoff = time.time() + 300
        self.project.mkdir()
        self.path.mkdir()
        self.dmg = self.path / "Bomcad.dmg"
        self.dmg.write_bytes(b"x" * 4096 + b"koly" + b"\0" * 508)

    def test_only_named_agent_folders_are_candidates(self):
        ux = self.root / "ux12.a1b2c3"
        ux.mkdir()
        for name in (f"claude-{os.getuid()}", f"bomcad-{os.getuid()}", "other-test.a1b2c3"):
            (self.root / name).mkdir()
        (self.root / "bomcad-linked.a1b2c3").symlink_to(self.path, target_is_directory=True)
        self.assertEqual(set(copies.copy_roots(self.root, [self.project])), {self.path, ux})

    def test_owner_size_age_and_known_payload(self):
        args = self.path, self.cutoff, {}, ("bomcad",)
        self.assertIsNone(copies.idle_copy(*args))
        with patch.object(copies, "MIN_COPY_SIZE", 1):
            self.assertIsNotNone(copies.idle_copy(*args))
            with patch.object(copies.os, "getuid", return_value=os.getuid() + 1):
                self.assertIsNone(copies.idle_copy(*args))
            os.utime(self.path, (self.cutoff + 1, self.cutoff + 1))
            self.assertIsNotNone(copies.idle_copy(*args))
            os.utime(self.dmg, (self.cutoff + 1, self.cutoff + 1))
            self.assertIsNone(copies.idle_copy(*args))
            os.utime(self.dmg, (self.cutoff - 1, self.cutoff - 1))
            (self.path / "review.png").write_bytes(b"evidence")
            self.assertIsNone(copies.idle_copy(*args))

    def test_recent_rows_protect_claude_subagent_and_codex_paths(self):
        claude = self.root / ".claude/projects/project/session/subagents"
        codex = self.root / ".codex/sessions/2026/12/17"
        claude.mkdir(parents=True)
        codex.mkdir(parents=True)
        old = self.cutoff - 5
        current = self.cutoff + 5
        other = self.root / "ux2.Qq1122"
        unreferenced = self.root / "ux3.Qq1122"

        def line(stamp, name, alias):
            return json.dumps({"timestamp": datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
                               "path": f"{alias}/{name}/work"}) + "\n"

        subagent = claude / "agent-one.jsonl"
        subagent.write_text(line(old, unreferenced.name, "/tmp")
                            + line(current, self.path.name, "/tmp"))
        os.utime(subagent, (self.cutoff - 60, self.cutoff - 60))
        (codex / "rollout-one.jsonl").write_text(line(current, other.name, "/private/tmp"))
        result = copies.recent_references(self.root, [self.path, other, unreferenced], self.cutoff)
        self.assertEqual(result, {self.path, other})

    def test_recent_rows_protect_antigravity_desktop_and_cli_paths(self):
        desktop = self.root / ".gemini/antigravity/brain/session-a/.system_generated/logs"
        cli = self.root / ".gemini/antigravity-cli/brain/session-b/.system_generated/logs"
        offloaded = self.root / ".gemini/antigravity/brain/session-c/.system_generated/logs"
        for folder in (desktop, cli, offloaded):
            folder.mkdir(parents=True)
        old = self.cutoff - 5
        current = self.cutoff + 5
        cli_copy = self.root / "ux4.Qq1122"
        old_copy = self.root / "ux5.Qq1122"
        linked_copy = self.root / "ux6.Qq1122"

        def row(stamp, name, alias):
            return json.dumps({"created_at": datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                               "content": f"{alias}/{name}/work"}) + "\n"

        (desktop / "transcript_full.jsonl").write_text(
            row(old, old_copy.name, "/tmp") + row(current, self.path.name, "/private/tmp"))
        (cli / "transcript.jsonl").write_text(row(current, cli_copy.name, "/tmp"))
        cloud = self.root / "cloud.jsonl"
        cloud.write_text(row(current, linked_copy.name, "/tmp"))
        (offloaded / "transcript_full.jsonl").symlink_to(cloud)

        result = copies.recent_references(self.root, [self.path, cli_copy, old_copy, linked_copy], self.cutoff)
        self.assertEqual(result, {self.path, cli_copy})

    def test_temp_cleanup_runs_with_antigravity_and_defers_for_opencode(self):
        unrelated = {str(self.root / "unrelated")}
        now = self.cutoff + dw.STALE_CONFIG
        with patch.object(dw, "HOME", self.root), patch.object(dw, "TEMP", self.root), \
             patch.object(dw, "projects", return_value=[self.project]), \
             patch.object(dw, "processes", return_value=[(-1, 0, "some-command")]), \
             patch.object(copies, "mounted_images", return_value=set()), \
             patch.object(dw, "open_paths", return_value=unrelated), \
             patch.object(copies, "MIN_COPY_SIZE", 1):
            ag_notes = []
            self.assertEqual([p for p, _ in dw.temp_cleanup(now, {"Antigravity"}, unrelated, "some-command", ag_notes)],
                             [self.path])
            self.assertEqual(ag_notes, [])
            oc_notes = []
            self.assertEqual(list(dw.temp_cleanup(now, {"OpenCode"}, unrelated, "some-command", oc_notes)), [])
            self.assertEqual(oc_notes, ["agent temp copies deferred while OpenCode is running"])

    def test_git_checks_preserve_unique_data_and_leave_index_untouched(self):
        remote = self.root / "origin.git"
        git = copies.git
        git(self.root, "init", "--bare", str(remote))
        git(self.root, "clone", str(remote), str(self.project))
        (self.project / "tracked.txt").write_text("published")
        git(self.project, "add", "tracked.txt")
        git(self.project, "-c", "user.name=Disk Test", "-c", "user.email=test@example.invalid",
            "commit", "-m", "fixture")
        git(self.project, "push", "origin", "HEAD")
        clone = self.root / "published-copy"
        git(self.root, "clone", str(self.project), str(clone))
        sources = copies.checkout_sources([self.project])
        index = clone / ".git/index"
        index_info = index.stat()
        self.assertTrue(copies.backed_up_checkout(clone, sources))
        self.assertEqual(index.stat().st_mtime_ns, index_info.st_mtime_ns)
        self.assertEqual(index.stat().st_ino, index_info.st_ino)
        git(clone, "update-index", "--assume-unchanged", "tracked.txt")
        self.assertFalse(copies.backed_up_checkout(clone, sources))
        git(clone, "update-index", "--no-assume-unchanged", "tracked.txt")
        (clone / "untracked.txt").write_text("private")
        self.assertFalse(copies.backed_up_checkout(clone, sources))
        (clone / "untracked.txt").unlink()
        (clone / "tracked.txt").write_text("local work")
        self.assertFalse(copies.backed_up_checkout(clone, sources))
        git(clone, "add", "tracked.txt")
        git(clone, "-c", "user.name=Disk Test", "-c", "user.email=test@example.invalid",
            "commit", "-m", "unpublished")
        self.assertFalse(copies.backed_up_checkout(clone, sources))
        git(clone, "reset", "--hard", "HEAD^")
        self.assertFalse(copies.backed_up_checkout(clone, sources))
        alternates = clone / ".git/objects/info/alternates"
        with patch.object(copies, "git", side_effect=AssertionError("shared storage must be left alone")):
            alternates.touch()
            self.assertFalse(copies.backed_up_checkout(clone, sources))

    def test_cleanup_rechecks_processes_and_mounts(self):
        unrelated = {str(self.root / "unrelated")}
        disk_image = {str(self.dmg)}
        args = self.cutoff + dw.STALE_CONFIG, {"Codex"}, unrelated, "some-command"
        with patch.object(dw, "HOME", self.root), patch.object(dw, "TEMP", self.root), \
             patch.object(dw, "projects", return_value=[self.project]), \
             patch.object(dw, "processes", return_value=[(-1, 0, "some-command")]), \
             patch.object(copies, "MIN_COPY_SIZE", 1):
            with patch.object(copies, "mounted_images", return_value=set()), \
                 patch.object(dw, "open_paths", return_value=unrelated):
                self.assertEqual([p for p, _ in dw.temp_cleanup(*args, [])], [self.path])
            with patch.object(copies, "mounted_images", side_effect=[set(), disk_image]), \
                 patch.object(dw, "open_paths", return_value=unrelated):
                self.assertEqual(list(dw.temp_cleanup(*args, [])), [])
            with patch.object(copies, "mounted_images", return_value=set()), \
                 patch.object(dw, "open_paths", return_value=disk_image):
                self.assertEqual(list(dw.temp_cleanup(*args, [])), [])
            with patch.object(copies, "mounted_images", return_value=None):
                self.assertEqual(list(dw.temp_cleanup(*args, [])), [])

    def test_mounted_images_includes_shadow_path(self):
        values = {"images": [{"image-path": str(self.dmg), "shadow-path": str(self.path / "shadow")}]}
        with patch.object(copies.subprocess, "check_output", return_value=plistlib.dumps(values)):
            self.assertEqual(copies.mounted_images(), {str(self.dmg), str(self.path / "shadow")})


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


class AlertTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.history = self.home / "history.jsonl"
        self.mem = {"swap_used": 4 * dw.GIB, "mem_free_pct": 42}

    def test_low_disk_alerts_with_cooldown_step_drop_and_hysteresis(self):
        sent = []

        def fake_notify(title, subtitle, body):
            sent.append((title, subtitle, body))
            return True

        with patch.object(dw, "HISTORY", self.history), patch.object(dw, "notify", fake_notify):
            # Above threshold: silent
            self.assertFalse(dw.maybe_alert_low_disk(1000, 25 * dw.GIB, 85, self.mem, {}, [], 20))
            self.assertEqual(sent, [])
            # First drop under 20 GiB: alerts and writes private state
            self.assertTrue(dw.maybe_alert_low_disk(1100, 18 * dw.GIB, 92, self.mem, {}, [], 20))
            self.assertEqual(len(sent), 1)
            self.assertIn("18.0 GiB free", sent[0][1])
            state_file = self.history.with_name("alert.json")
            self.assertEqual(state_file.stat().st_mode & 0o077, 0)
            # Within cooldown and small change: throttled
            self.assertFalse(dw.maybe_alert_low_disk(1700, 16 * dw.GIB, 93, self.mem, {}, [], 20))
            # Steep drop (>= 5 GiB below last alerted 18 GiB): re-alerts early
            self.assertTrue(dw.maybe_alert_low_disk(1800, 12 * dw.GIB, 95, self.mem, {}, [], 20))
            self.assertEqual(len(sent), 2)
            # Crossing critical (< 10 GiB from >= 10 GiB): re-alerts immediately
            self.assertTrue(dw.maybe_alert_low_disk(1900, 9 * dw.GIB, 96, self.mem, {}, [], 20))
            self.assertEqual(len(sent), 3)
            # Cooldown elapsed: re-alerts
            self.assertTrue(dw.maybe_alert_low_disk(1900 + dw.ALERT_COOLDOWN, 9 * dw.GIB, 96, self.mem, {}, [], 20))
            self.assertEqual(len(sent), 4)
            # Brief bounce to 22 GiB (< 20 + 5 hysteresis): does not reset alert state
            self.assertFalse(dw.maybe_alert_low_disk(2000 + dw.ALERT_COOLDOWN, 22 * dw.GIB, 90, self.mem, {}, [], 20))
            self.assertFalse(dw.maybe_alert_low_disk(2100 + dw.ALERT_COOLDOWN, 19 * dw.GIB, 91, self.mem, {}, [], 20))
            # Full recovery (>= 25 GiB): resets state so next drop alerts immediately
            self.assertFalse(dw.maybe_alert_low_disk(2200 + dw.ALERT_COOLDOWN, 26 * dw.GIB, 88, self.mem, {}, [], 20))
            self.assertTrue(dw.maybe_alert_low_disk(2300 + dw.ALERT_COOLDOWN, 19 * dw.GIB, 91, self.mem, {}, [], 20))
            self.assertEqual(len(sent), 5)
            # Disabled when alert_below <= 0
            self.assertFalse(dw.maybe_alert_low_disk(90000, 5 * dw.GIB, 98, self.mem, {}, [], 0))
            self.assertEqual(len(sent), 5)

    def test_error_alert_throttles_omits_paths_and_clears_on_success(self):
        sent = []

        def fake_notify(title, subtitle, body):
            sent.append((title, subtitle, body))
            return True

        with patch.object(dw, "HISTORY", self.history), patch.object(dw, "notify", fake_notify):
            err = RuntimeError("/Users/secret/private/path failed")
            self.assertTrue(dw.maybe_alert_error(1000, err))
            self.assertEqual(len(sent), 1)
            self.assertNotIn("secret", sent[0][2])
            self.assertIn("RuntimeError", sent[0][2])
            # Same error within cooldown: throttled
            self.assertFalse(dw.maybe_alert_error(1500, err))
            # Successful run clears error state so a subsequent error alerts immediately
            self.assertFalse(dw.maybe_alert_low_disk(1600, 40 * dw.GIB, 80, self.mem, {}, [], 20))
            self.assertTrue(dw.maybe_alert_error(1700, err))
            self.assertEqual(len(sent), 2)


if __name__ == "__main__":
    unittest.main()
