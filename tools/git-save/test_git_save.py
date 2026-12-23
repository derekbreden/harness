#!/usr/bin/env python3
"""Focused unit and integration tests for tools/git-save/git-save."""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

GIT_SAVE = Path(__file__).resolve().parent / "git-save"


def git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )


def run_save(
    cwd: Path,
    *args: str,
    stdin: str | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    full_env = dict(os.environ if env is None else env)
    bin_dir = str(GIT_SAVE.parent)
    full_env["PATH"] = f"{bin_dir}:{full_env.get('PATH', '')}"
    return subprocess.run(
        ["git", "save", *args],
        cwd=str(cwd),
        input=stdin,
        env=full_env,
        text=True,
        capture_output=True,
    )


class GitSaveTests(unittest.TestCase):
    def setUp(self) -> None:
        mode = GIT_SAVE.stat().st_mode
        GIT_SAVE.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.remote = self.base / "origin.git"
        self.work = self.base / "repo"
        self.peer = self.base / "peer"

        git(self.base, "init", "--bare", "-b", "main", str(self.remote))
        git(self.base, "clone", str(self.remote), str(self.work))
        self._configure_identity(self.work)
        (self.work / "README.md").write_text("hello\n")
        git(self.work, "add", "README.md")
        git(self.work, "commit", "-m", "initial")
        git(self.work, "push", "-u", "origin", "main")

        git(self.base, "clone", str(self.remote), str(self.peer))
        self._configure_identity(self.peer)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _configure_identity(self, repo: Path) -> None:
        git(repo, "config", "user.name", "Test User")
        git(repo, "config", "user.email", "test@example.com")

    def _make_fake_whoami(self) -> dict[str, str]:
        fake_bin = self.base / "fakebin"
        fake_bin.mkdir(exist_ok=True)
        script = fake_bin / "jsonl2md"
        script.write_text(
            "#!/usr/bin/env bash\n"
            "echo 'My Test Session'\n"
            "echo 'Model: Antigravity, gemini-4-neon, xhigh effort'\n"
        )
        script.chmod(0o755)
        env = dict(os.environ)
        env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
        return env

    def test_basic_save_with_provenance_and_remote_sync(self) -> None:
        env = self._make_fake_whoami()
        (self.work / "note.md").write_text("fresh note\n")
        res = run_save(
            self.work,
            "-m",
            "docs: add note",
            "--body",
            "Explains why the note exists.",
            "--experience",
            "I was asked to add a note, so I created note.md and saved it.",
            "--derek",
            "Add a note\nand keep it simple.",
            "--",
            "note.md",
            env=env,
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("saved ", res.stdout)
        self.assertIn("-> origin/main (1 file)", res.stdout)

        # Verify remote has the commit and native git trailer parsing matches git-why.
        remote_head = git(self.remote, "rev-parse", "main").stdout.strip()
        local_head = git(self.work, "rev-parse", "HEAD").stdout.strip()
        self.assertEqual(local_head, remote_head)

        model = git(
            self.work, "show", "-s", "--format=%(trailers:key=Model,valueonly,unfold)", "HEAD"
        ).stdout.strip()
        session = git(
            self.work, "show", "-s", "--format=%(trailers:key=Session,valueonly,unfold)", "HEAD"
        ).stdout.strip()
        exp = git(
            self.work, "show", "-s", "--format=%(trailers:key=Experience,valueonly,unfold)", "HEAD"
        ).stdout.strip()
        derek = git(
            self.work, "show", "-s", "--format=%(trailers:key=Derek,valueonly,unfold)", "HEAD"
        ).stdout.strip()
        self.assertEqual(session, "My Test Session")
        self.assertEqual(model, "Antigravity, gemini-4-neon, xhigh effort")
        self.assertIn("created note.md", exp)
        self.assertEqual(derek, '"Add a note and keep it simple."')

    def test_preserves_other_sessions_dirty_and_staged_files(self) -> None:
        # Another session has both a staged file and an unstaged edit.
        (self.work / "other_staged.md").write_text("peer staged\n")
        git(self.work, "add", "other_staged.md")
        (self.work / "README.md").write_text("peer unstaged edit\n")

        # Our session adds a new file and saves only our file.
        (self.work / "mine.md").write_text("my file\n")
        res = run_save(self.work, "--no-whoami", "-m", "add mine", "--", "mine.md")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)

        committed = git(
            self.work, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"
        ).stdout.splitlines()
        self.assertEqual(committed, ["mine.md"])

        # Peer's staged file must STILL be staged, and peer's unstaged edit intact.
        staged = git(self.work, "diff", "--cached", "--name-only").stdout.splitlines()
        self.assertEqual(staged, ["other_staged.md"])
        self.assertEqual((self.work / "README.md").read_text(), "peer unstaged edit\n")

    def test_concurrent_remote_advance_rebases_cleanly_with_dirty_worktree(self) -> None:
        # Peer pushes a new commit on origin/main first.
        (self.peer / "peer_work.md").write_text("from peer\n")
        git(self.peer, "add", "peer_work.md")
        git(self.peer, "commit", "-m", "peer commit")
        git(self.peer, "push", "origin", "main")

        # Meanwhile in self.work, another local session has unrelated unstaged work.
        (self.work / "README.md").write_text("unrelated dirty edit\n")
        (self.work / "our_work.md").write_text("from us\n")

        res = run_save(self.work, "--no-whoami", "-m", "our work", "--", "our_work.md")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)

        # Remote has BOTH peer_work.md and our_work.md, and README.md dirty edit survives!
        self.assertTrue((self.work / "peer_work.md").exists())
        self.assertEqual((self.work / "README.md").read_text(), "unrelated dirty edit\n")
        self.assertEqual(
            git(self.work, "rev-parse", "HEAD").stdout.strip(),
            git(self.remote, "rev-parse", "main").stdout.strip(),
        )

    def test_subdirectory_relative_path_uses_git_prefix(self) -> None:
        sub = self.work / "nested" / "dir"
        sub.mkdir(parents=True)
        (sub / "leaf.txt").write_text("leaf\n")
        res = run_save(sub, "--no-whoami", "-m", "add leaf", "--", "leaf.txt")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        committed = git(
            self.work, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"
        ).stdout.splitlines()
        self.assertEqual(committed, ["nested/dir/leaf.txt"])

    def test_deleted_file_saves_cleanly(self) -> None:
        (self.work / "doomed.txt").write_text("bye\n")
        res1 = run_save(self.work, "--no-whoami", "-m", "add doomed", "--", "doomed.txt")
        self.assertEqual(res1.returncode, 0, res1.stderr + res1.stdout)

        (self.work / "doomed.txt").unlink()
        res2 = run_save(self.work, "--no-whoami", "-m", "remove doomed", "--", "doomed.txt")
        self.assertEqual(res2.returncode, 0, res2.stderr + res2.stdout)
        self.assertFalse((self.work / "doomed.txt").exists())

    def test_offline_saves_locally_then_bare_git_save_syncs_later(self) -> None:
        # Point origin to a nonexistent path to simulate offline/unreachable remote.
        real_url = git(self.work, "remote", "get-url", "origin").stdout.strip()
        git(self.work, "remote", "set-url", "origin", str(self.base / "offline.git"))

        (self.work / "offline.txt").write_text("written on road\n")
        res = run_save(self.work, "--no-whoami", "-m", "offline note", "--", "offline.txt")
        self.assertEqual(res.returncode, 2)
        self.assertIn("locally", res.stderr)

        # Back online: bare `git save` syncs the unpushed commit.
        git(self.work, "remote", "set-url", "origin", real_url)
        res2 = run_save(self.work)
        self.assertEqual(res2.returncode, 0, res2.stderr + res2.stdout)
        self.assertEqual(
            git(self.work, "rev-parse", "HEAD").stdout.strip(),
            git(self.remote, "rev-parse", "main").stdout.strip(),
        )

    def test_local_only_repo_without_remote(self) -> None:
        solo = self.base / "solo"
        solo.mkdir()
        git(solo, "init", "-b", "main")
        self._configure_identity(solo)
        (solo / "a.txt").write_text("solo\n")
        res = run_save(solo, "--no-whoami", "-m", "first solo save", "--", "a.txt")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("no remote configured", res.stdout)

    def test_post_commit_hook_already_pushed_skips_double_push(self) -> None:
        # Simulate homesodamachine's post-commit hook landing HEAD to origin/main.
        hook = self.work / ".git" / "hooks" / "post-commit"
        hook.write_text("#!/usr/bin/env bash\ngit push -q origin HEAD:main\n")
        hook.chmod(0o755)

        (self.work / "hooked.txt").write_text("hooked\n")
        res = run_save(self.work, "--no-whoami", "-m", "hooked save", "--", "hooked.txt")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("already synced", res.stdout)

    def test_idempotent_trailer_merge_via_stdin(self) -> None:
        env = self._make_fake_whoami()
        (self.work / "stdin.txt").write_text("hi\n")
        msg = (
            "docs: stdin test\n\n"
            "Body line.\n\n"
            "Session: Custom Session\n"
            "Experience: Existing experience.\n"
        )
        res = run_save(
            self.work,
            "-F",
            "-",
            "--derek",
            "Git save clicks, make it so.",
            "--",
            "stdin.txt",
            stdin=msg,
            env=env,
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        full = git(self.work, "log", "-1", "--format=%B").stdout
        self.assertEqual(full.count("Session:"), 1)
        self.assertIn("Session: Custom Session", full)
        self.assertIn("Model: Antigravity, gemini-4-neon, xhigh effort", full)
        self.assertIn("Experience: Existing experience.", full)
        self.assertIn('Derek: "Git save clicks, make it so."', full)


if __name__ == "__main__":
    unittest.main()
