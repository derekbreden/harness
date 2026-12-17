"""Identify generated files owned by an archived Claude or Codex conversation."""

import os
import re
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

from disk_inventory import DATALESS
from temp_copies import backed_up_checkout, clean_checkout, git, inspect_workspace, retained_history


DATE = "[0-9][0-9][0-9][0-9]/[0-9][0-9]/[0-9][0-9]"
THREAD_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def archived_codex_paths(home, owned):
    base = home / ".codex/visualizations"
    db = home / ".codex/state_5.sqlite"
    try:
        if not owned(base) or not owned(db) or getattr(db.lstat(), "st_flags", 0) & DATALESS:
            return
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=1)) as connection:
            archived = set(row[0] for row in connection.execute("select id from threads where archived = 1"))
        for path in base.glob(DATE + "/*"):
            if THREAD_ID.fullmatch(path.name) and path.name in archived and owned(path):
                yield path
    except (OSError, sqlite3.Error):
        return


def prune_visualization_dates(home, owned):
    base = home / ".codex/visualizations"
    for pattern in (DATE, DATE.rsplit("/", 1)[0], DATE.split("/", 1)[0]):
        for folder in base.glob(pattern):
            if owned(folder):
                try:
                    folder.rmdir()
                except OSError:
                    pass


def archived_claude_plan(path, projects, sources):
    inspected = inspect_workspace(path)
    if inspected is None:
        return None
    _, checkouts, size = inspected
    registered = {}
    admins = {project / ".git": project for project in projects}
    try:
        for checkout, linked in checkouts.items():
            if not linked:
                if not backed_up_checkout(checkout, sources):
                    return None
                continue
            if not clean_checkout(checkout):
                return None
            common = Path(git(checkout, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()).resolve()
            project = admins.get(common)
            if project is None or not common.is_dir() or os.path.lexists(common / "objects/info/alternates"):
                return None
            listing = git(project, "worktree", "list", "--porcelain", "-z")
            match = False
            for entry in listing.split("\0\0"):
                fields = entry.split("\0")
                if fields[0].startswith("worktree ") and Path(fields[0][9:]).resolve() == checkout:
                    match = not any(field.startswith(("locked", "prunable")) for field in fields[1:])
                    break
            if not match:
                return None
            tips = git(checkout, "rev-parse", "HEAD") + git(checkout, "reflog", "show", "--format=%H", "HEAD")
            if not retained_history(project, tips, "--branches\n--remotes=origin\n--tags\n"):
                return None
            registered[checkout] = project
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return size, registered


def remove_worktrees(registered):
    for checkout, project in registered.items():
        try:
            if not clean_checkout(checkout):
                return False
            git(project, "worktree", "remove", "--force", str(checkout))
        except (OSError, subprocess.SubprocessError, ValueError):
            return False
    return True
