#!/usr/bin/env python3
"""Focused unit and integration tests for tools/git-remember/git-remember."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

GIT_REMEMBER = Path(__file__).resolve().parent / "git-remember"
CONVERSATION_IDS = (
    "CLAUDECODE",
    "CLAUDE_CODE_SESSION_ID",
    "CODEX_THREAD_ID",
    "OPENCODE_SESSION_ID",
    "ANTIGRAVITY_CONVERSATION_ID",
    "ANTIGRAVITY_ROOT_CONVERSATION_ID",
)


def git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )


def run_remember(
    cwd: Path,
    *args: str,
    stdin: str | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    full_env = dict(os.environ if env is None else env)
    bin_dir = str(GIT_REMEMBER.parent)
    full_env["PATH"] = f"{bin_dir}:{full_env.get('PATH', '')}"
    return subprocess.run(
        ["git", "remember", *args],
        cwd=str(cwd),
        input=stdin,
        env=full_env,
        text=True,
        capture_output=True,
    )


class GitRememberTests(unittest.TestCase):
    def setUp(self) -> None:
        mode = GIT_REMEMBER.stat().st_mode
        GIT_REMEMBER.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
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

    def _whoami_that(self, *lines: str, **ids: str) -> dict[str, str]:
        """An environment whose jsonl2md runs these shell lines, inside the conversation given."""
        env = self._make_fake_whoami()
        (self.base / "fakebin" / "jsonl2md").write_text("\n".join(["#!/usr/bin/env bash", *lines, ""]))
        for name in CONVERSATION_IDS:
            env.pop(name, None)
        return env | ids

    def _remember_note(self, *args: str, **kwargs: object) -> subprocess.CompletedProcess[str]:
        (self.work / "note.md").write_text("fresh note\n")
        res = run_remember(self.work, *args, "--", "note.md", **kwargs)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        return res

    def _trailers(self, key: str) -> list[str]:
        """What git itself reads back for one trailer, the way git why does."""
        fmt = f"--format=%(trailers:key={key},valueonly,unfold)"
        return git(self.work, "show", "-s", fmt, "HEAD").stdout.strip("\n").splitlines()

    def test_basic_remember_with_provenance_and_remote_sync(self) -> None:
        env = self._make_fake_whoami()
        (self.work / "note.md").write_text("fresh note\n")
        res = run_remember(
            self.work,
            "-m",
            "docs: add note",
            "--body",
            "Explains why the note exists.",
            "--experience",
            "I was asked to add a note, so I created note.md and remembered it.",
            "--derek",
            "Add a note\nand keep it simple.",
            "--",
            "note.md",
            env=env,
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("remembered ", res.stdout)
        self.assertIn("-> origin/main (1 file)", res.stdout)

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
        (self.work / "other_staged.md").write_text("peer staged\n")
        git(self.work, "add", "other_staged.md")
        (self.work / "README.md").write_text("peer unstaged edit\n")

        (self.work / "mine.md").write_text("my file\n")
        res = run_remember(self.work, "--no-whoami", "-m", "add mine", "--", "mine.md")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)

        committed = git(
            self.work, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"
        ).stdout.splitlines()
        self.assertEqual(committed, ["mine.md"])

        staged = git(self.work, "diff", "--cached", "--name-only").stdout.splitlines()
        self.assertEqual(staged, ["other_staged.md"])
        self.assertEqual((self.work / "README.md").read_text(), "peer unstaged edit\n")

    def test_concurrent_remote_advance_rebases_cleanly_with_dirty_worktree(self) -> None:
        (self.peer / "peer_work.md").write_text("from peer\n")
        git(self.peer, "add", "peer_work.md")
        git(self.peer, "commit", "-m", "peer commit")
        git(self.peer, "push", "origin", "main")

        (self.work / "README.md").write_text("unrelated dirty edit\n")
        (self.work / "our_work.md").write_text("from us\n")

        res = run_remember(self.work, "--no-whoami", "-m", "our work", "--", "our_work.md")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)

        self.assertTrue((self.work / "peer_work.md").exists())
        self.assertEqual((self.work / "README.md").read_text(), "unrelated dirty edit\n")
        self.assertEqual(
            git(self.work, "rev-parse", "HEAD").stdout.strip(),
            git(self.remote, "rev-parse", "main").stdout.strip(),
        )

    def test_subdirectory_relative_path_uses_cwd_prefix(self) -> None:
        sub = self.work / "nested" / "dir"
        sub.mkdir(parents=True)
        (sub / "leaf.txt").write_text("leaf\n")
        res = run_remember(sub, "--no-whoami", "-m", "add leaf", "--", "leaf.txt")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        committed = git(
            self.work, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"
        ).stdout.splitlines()
        self.assertEqual(committed, ["nested/dir/leaf.txt"])

    def test_deleted_file_remembers_cleanly(self) -> None:
        (self.work / "doomed.txt").write_text("bye\n")
        res1 = run_remember(self.work, "--no-whoami", "-m", "add doomed", "--", "doomed.txt")
        self.assertEqual(res1.returncode, 0, res1.stderr + res1.stdout)

        (self.work / "doomed.txt").unlink()
        res2 = run_remember(self.work, "--no-whoami", "-m", "remove doomed", "--", "doomed.txt")
        self.assertEqual(res2.returncode, 0, res2.stderr + res2.stdout)
        self.assertFalse((self.work / "doomed.txt").exists())

    def test_offline_remembers_locally_then_bare_git_remember_syncs_later(self) -> None:
        real_url = git(self.work, "remote", "get-url", "origin").stdout.strip()
        git(self.work, "remote", "set-url", "origin", str(self.base / "offline.git"))

        (self.work / "offline.txt").write_text("written on road\n")
        res = run_remember(self.work, "--no-whoami", "-m", "offline note", "--", "offline.txt")
        self.assertEqual(res.returncode, 2)
        self.assertIn("locally", res.stderr)

        git(self.work, "remote", "set-url", "origin", real_url)
        res2 = run_remember(self.work)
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
        res = run_remember(solo, "--no-whoami", "-m", "first solo entry", "--", "a.txt")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("no remote configured", res.stdout)

    def test_post_commit_hook_already_pushed_skips_double_push(self) -> None:
        hook = self.work / ".git" / "hooks" / "post-commit"
        hook.write_text("#!/usr/bin/env bash\ngit push -q origin HEAD:main\n")
        hook.chmod(0o755)

        (self.work / "hooked.txt").write_text("hooked\n")
        res = run_remember(self.work, "--no-whoami", "-m", "hooked entry", "--", "hooked.txt")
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
        res = run_remember(
            self.work,
            "-F",
            "-",
            "--derek",
            "It's git remember and git why.",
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
        self.assertIn('Derek: "It\'s git remember and git why."', full)

    def test_slow_lookup_still_records_the_conversation_and_says_so(self) -> None:
        env = self._whoami_that("exec sleep 8", CLAUDECODE="1", CLAUDE_CODE_SESSION_ID="abc-123")
        env["GIT_REMEMBER_LOOKUP_SECONDS"] = "0.5"
        res = self._remember_note("-m", "add note", "--experience", "I added it.", env=env)
        self.assertEqual(self._trailers("Session"), ["abc-123"])
        self.assertEqual(self._trailers("Model"), [])
        self.assertIn("took over 0.5 seconds", res.stderr)
        self.assertIn("abc-123", res.stderr)
        self.assertIn("leaves out the model", res.stderr)

    def test_failed_lookup_records_whichever_app_is_calling(self) -> None:
        for name in ("CODEX_THREAD_ID", "OPENCODE_SESSION_ID", "ANTIGRAVITY_CONVERSATION_ID"):
            with self.subTest(name):
                env = self._whoami_that("echo 'database is locked' >&2", "exit 1", **{name: f"id-{name}"})
                (self.work / f"{name}.md").write_text("x\n")
                res = run_remember(self.work, "-m", name, "--", f"{name}.md", env=env)
                self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
                self.assertEqual(self._trailers("Session"), [f"id-{name}"])
                self.assertIn("database is locked", res.stderr)

    def test_outside_a_conversation_there_is_nothing_to_report(self) -> None:
        env = self._whoami_that("echo 'not inside an agent session' >&2", "exit 1")
        res = self._remember_note("-m", "add note", env=env)
        self.assertEqual(self._trailers("Session"), [])
        self.assertEqual(res.stderr, "")

    def test_lookup_is_skipped_when_both_details_are_given(self) -> None:
        marker = self.base / "looked-up"
        env = self._whoami_that(f"touch '{marker}'")
        self._remember_note("-m", "add note", "--session", "Mine", "--model", "Some, model", env=env)
        self.assertEqual((self._trailers("Session"), self._trailers("Model")), (["Mine"], ["Some, model"]))
        self.assertFalse(marker.exists())

    def test_blank_lines_in_a_quote_are_kept_and_stay_readable(self) -> None:
        quote = "charm gave me chills\n\nI want to frame it on a wall\n\nwhat is art?"
        self._remember_note(
            "-m", "add note", "--experience", "I added it.", "--derek", quote, "--derek", "Yes fix it",
            env=self._make_fake_whoami(),
        )
        self.assertEqual(self._trailers("Session"), ["My Test Session"])
        self.assertEqual(self._trailers("Model"), ["Antigravity, gemini-4-neon, xhigh effort"])
        self.assertEqual(self._trailers("Experience"), ["I added it."])
        kept = [" ".join(q.replace("\u00a0", " ").split()) for q in self._trailers("Derek")]
        self.assertEqual(
            kept, ['"charm gave me chills I want to frame it on a wall what is art?"', '"Yes fix it"']
        )
        shown = git(self.work, "log", "-1", "--format=%B").stdout
        self.assertEqual(
            [ln.strip() for ln in shown.split('Derek: "')[1].splitlines()][:5],
            ["charm gave me chills", "", "I want to frame it on a wall", "", 'what is art?"'],
        )

    def test_handwritten_quote_with_a_blank_line_joins_one_block(self) -> None:
        msg = (
            "docs: handwritten\n\nBody line.\n\n"
            "Session: Custom Session\n"
            "Experience: I organized it.\n"
            'Derek: "Organize all this better.\n\n'
            'Parentheticals come in many forms."\n'
            "Co-Authored-By: Someone <someone@example.com>\n"
        )
        self._remember_note("-F", "-", stdin=msg, env=self._make_fake_whoami())
        self.assertEqual(self._trailers("Session"), ["Custom Session"])
        self.assertEqual(self._trailers("Model"), ["Antigravity, gemini-4-neon, xhigh effort"])
        self.assertEqual(self._trailers("Experience"), ["I organized it."])
        self.assertEqual(self._trailers("Co-Authored-By"), ["Someone <someone@example.com>"])
        self.assertIn('Parentheticals come in many forms."', self._trailers("Derek")[0])
        self.assertEqual(git(self.work, "log", "-1", "--format=%B").stdout.count("Session:"), 1)

    def test_an_unclosed_quote_does_not_swallow_the_next_trailer(self) -> None:
        msg = 'docs: unclosed\n\nDerek: "no closing mark\nCo-Authored-By: Someone <someone@example.com>\n'
        self._remember_note("-F", "-", stdin=msg, env=self._make_fake_whoami())
        self.assertEqual(self._trailers("Co-Authored-By"), ["Someone <someone@example.com>"])

    def test_body_text_is_never_taken_into_a_quote(self) -> None:
        msg = (
            "docs: quote in the body\n\n"
            'Derek: "some words\ncontinued" is how he opened it.\n\n'
            "Model: this paragraph only mentions one.\n\n"
            "Last paragraph of the body.\n"
        )
        self._remember_note("-F", "-", "--derek", "Yes", stdin=msg, env=self._make_fake_whoami())
        self.assertEqual(self._trailers("Derek"), ['"Yes"'])
        self.assertEqual(self._trailers("Model"), ["Antigravity, gemini-4-neon, xhigh effort"])
        self.assertIn(msg.strip(), git(self.work, "log", "-1", "--format=%B").stdout)

    def test_a_block_split_by_a_blank_line_is_joined(self) -> None:
        msg = (
            "docs: split block\n\nBody.\n\n"
            'Experience: I organized it.\nDerek: "Yes" (in Think)\n\n'
            "Co-Authored-By: Someone <someone@example.com>\n"
        )
        self._remember_note("-F", "-", stdin=msg, env=self._make_fake_whoami())
        self.assertEqual(self._trailers("Session"), ["My Test Session"])
        self.assertEqual(self._trailers("Experience"), ["I organized it."])
        self.assertEqual(self._trailers("Derek"), ['"Yes" (in Think)'])
        self.assertEqual(self._trailers("Co-Authored-By"), ["Someone <someone@example.com>"])

    def test_every_repeated_paragraph_is_recorded(self) -> None:
        self._remember_note(
            "--no-whoami", "-m", "add note",
            "--body", "What happened.", "--body", "Why here.", "--body", "What changes.",
            "--experience", "I was asked.", "--experience", "I added it.",
        )
        body = git(self.work, "log", "-1", "--format=%b").stdout
        self.assertIn("What happened.\n\nWhy here.\n\nWhat changes.\n\n", body)
        self.assertEqual(self._trailers("Experience"), ["I was asked. I added it."])

    def test_a_block_git_cannot_read_is_caught_before_it_is_recorded(self) -> None:
        loader = importlib.machinery.SourceFileLoader("git_remember", str(GIT_REMEMBER))
        tool = importlib.util.module_from_spec(importlib.util.spec_from_loader("git_remember", loader))
        loader.exec_module(tool)
        broken = 'subject\n\nSession: A\nDerek: "one\n\n two"\n'
        self.assertEqual(tool.unreadable_trailers(broken, ["Session", "Derek"]), ["Session", "Derek"])
        fixed = f'subject\n\nSession: A\nDerek: "one\n{tool.KEPT_BLANK}\n two"\n'
        self.assertEqual(tool.unreadable_trailers(fixed, ["Session", "Derek"]), [])


if __name__ == "__main__":
    unittest.main()
