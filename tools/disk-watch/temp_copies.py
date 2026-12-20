"""Check whether agent workspace copies in system temp can be removed."""

import json
import os
import plistlib
import re
import stat
import subprocess
from datetime import datetime
from pathlib import Path

from disk_inventory import DATALESS, MIB


MTIME_MARGIN = 15 * 60
MIN_COPY_SIZE = 20 * MIB
TEMP_SUFFIX = re.compile(r"[-.][A-Za-z0-9_]{6,8}$")
UX_COPY = re.compile(r"ux[0-9]+\.[A-Za-z0-9]{6}$")


def copy_roots(temp, projects):
    prefixes = tuple(p.name + "-" for p in projects)
    shared = {f"claude-{os.getuid()}", f"bomcad-{os.getuid()}"}
    for path in temp.iterdir():
        if path.name in shared or not path.is_dir() or path.is_symlink():
            continue
        if UX_COPY.fullmatch(path.name) or (path.name.startswith(prefixes) and TEMP_SUFFIX.search(path.name)):
            yield path


def mounted_images():
    """lsof can miss an image held by the macOS disk image service."""
    try:
        output = subprocess.check_output(("/usr/bin/hdiutil", "info", "-plist"), timeout=15)
        images = plistlib.loads(output)["images"]
        if not isinstance(images, list):
            return None
        paths = set()
        for image in images:
            name = image["image-path"]
            if not isinstance(name, str) or not name.startswith("/"):
                return None
            paths.add(name)
            paths.add(os.path.realpath(name))
            shadow = image.get("shadow-path")
            if isinstance(shadow, str) and shadow.startswith("/"):
                paths.add(shadow)
                paths.add(os.path.realpath(shadow))
        return paths
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _antigravity_transcripts(home):
    """Yield local Antigravity desktop and CLI transcripts without following symlinks."""
    for base in (home / ".gemini/antigravity/brain", home / ".gemini/antigravity-cli/brain"):
        if base.is_symlink() or not base.is_dir():
            continue
        for session in base.iterdir():
            if session.is_symlink() or not session.is_dir():
                continue
            sys_gen = session / ".system_generated"
            if sys_gen.is_symlink() or not sys_gen.is_dir():
                continue
            logs = sys_gen / "logs"
            if logs.is_symlink() or not logs.is_dir():
                continue
            full = logs / "transcript_full.jsonl"
            compact = logs / "transcript.jsonl"
            full_info = None
            try:
                info = full.lstat()
                if stat.S_ISREG(info.st_mode) and not (getattr(info, "st_flags", 0) & DATALESS):
                    full_info = info
                    yield full, info
            except FileNotFoundError:
                pass
            try:
                info = compact.lstat()
                if stat.S_ISREG(info.st_mode) and not (getattr(info, "st_flags", 0) & DATALESS):
                    if full_info is None or info.st_mtime > full_info.st_mtime:
                        yield compact, info
            except FileNotFoundError:
                pass


def _transcripts(home):
    roots = {
        home / ".claude/projects": ("*/*.jsonl", "*/*/subagents/*.jsonl"),
        home / ".codex/sessions": ("*/*/*/rollout-*.jsonl",),
    }
    for root, globs in roots.items():
        for glob in globs:
            for transcript in root.glob(glob):
                info = transcript.lstat()
                if stat.S_ISREG(info.st_mode) and not (getattr(info, "st_flags", 0) & DATALESS):
                    yield transcript, info
    yield from _antigravity_transcripts(home)


def recent_references(home, paths, cutoff):
    """Protect top-level temp roots named in recent local Claude, Codex or Antigravity records."""
    names = {os.fsencode(path.name): path for path in paths}
    if not names:
        return set()
    pattern = re.compile(rb"/(?:private/)?tmp/(" + b"|".join(map(re.escape, names)) + rb")(?![\w.-])")
    keep = set()
    try:
        for transcript, info in _transcripts(home):
            if info.st_mtime < cutoff - MTIME_MARGIN:
                continue
            with transcript.open("rb") as lines:
                for line in lines:
                    found = {names[key] for key in pattern.findall(line)} - keep
                    if not found:
                        continue
                    try:
                        record = json.loads(line)
                        raw_stamp = record.get("timestamp") or record.get("created_at")
                        stamp = datetime.fromisoformat(raw_stamp)
                        if stamp.tzinfo is not None and stamp.timestamp() < cutoff:
                            continue
                    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                        pass
                    keep.update(found)
    except OSError:
        return None
    return keep


def git(repo, *args, input_text=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ("git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(repo), *args),
        input=input_text, env=env, capture_output=True, text=True, check=True, timeout=15,
    ).stdout


def generated_git_output(repo, name):
    path = repo / name.rstrip("/")
    if path.name == ".DS_Store":
        return path.is_file()
    if path.name == "target":
        return (path / ".rustc_info.json").is_file() and (path / "CACHEDIR.TAG").is_file()
    if path.name == "node_modules":
        return any((path / marker).exists() for marker in (".package-lock.json", ".modules.yaml", ".yarn-state.yml"))
    return False


def clean_checkout(repo):
    """Accept clean work and known ignored build products."""
    try:
        tracked = git(repo, "ls-files", "-v", "-z").split("\0")
        if any(not field.startswith("H ") for field in tracked if field):
            return False
        fields = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all",
                     "--ignore-submodules=none", "--ignored=matching").split("\0")
        return all(field.startswith("!! ") and generated_git_output(repo, field[3:])
                   for field in fields if field)
    except (OSError, subprocess.SubprocessError, ValueError):
        return False


def retained_history(project, tips, refs):
    return bool(tips) and not git(project, "rev-list", "--max-count=1", "--stdin",
                                  input_text=tips + "--not\n" + refs).strip()


def backed_up_checkout(repo, projects):
    """Keep local changes, reflog commits, stashes and shared object stores."""
    admin = repo / ".git"
    if any(os.path.lexists(admin / name) for name in ("worktrees", "commondir", "objects/info/alternates")):
        return False
    if not clean_checkout(repo):
        return False
    try:
        url = git(repo, "config", "--local", "--get", "remote.origin.url").strip()
        project = projects.get(url)
        if project is None:
            source = Path(url)
            if source.is_absolute():
                project = projects.get(str(source.resolve()))
        if project is None:
            return False
        tips = git(repo, "for-each-ref", "--format=%(objectname)")
        tips += git(repo, "rev-list", "--no-walk", "--reflog", "HEAD")
        return retained_history(project, tips, "--remotes=origin\n--tags\n")
    except (OSError, subprocess.SubprocessError, ValueError):
        return False


def checkout_sources(projects):
    """Use the permanent checkouts' existing remote-tracking refs, without fetching."""
    sources = {}
    for project in projects:
        admin = project / ".git"
        if not admin.is_dir() or admin.is_symlink() or os.path.lexists(admin / "objects/info/alternates"):
            continue
        try:
            url = git(project, "config", "--local", "--get", "remote.origin.url").strip()
        except (OSError, subprocess.SubprocessError, ValueError):
            continue
        if url:
            sources.update({url: project, str(project): project, str(admin): project})
    return sources


def build_payload(entry, project_names):
    stem = entry.stem.lower()
    if entry.is_symlink() or not any(
        stem == name or stem.startswith((name + "-", name + " ", name + "_")) for name in project_names
    ):
        return False
    if entry.suffix.lower() == ".app" and entry.is_dir():
        return (entry / "Contents/Info.plist").is_file() and (entry / "Contents/MacOS").is_dir()
    if entry.suffix.lower() == ".dmg" and entry.is_file():
        with entry.open("rb") as stream:
            if entry.stat().st_size >= 512:
                stream.seek(-512, os.SEEK_END)
                return stream.read(4) == b"koly"
    return False


def inspect_workspace(path, cutoff=None):
    """Inspect an owned tree on one filesystem and identify its checkouts."""
    def failed(error):
        raise error

    try:
        root = path.lstat()
        uid = os.getuid()
        if (root.st_uid != uid or not stat.S_ISDIR(root.st_mode) or root.st_dev != path.parent.stat().st_dev
                or getattr(root, "st_flags", 0) & DATALESS
                or (cutoff is not None and getattr(root, "st_birthtime", 0) >= cutoff)):
            return None
        checkouts = {}
        size = 0
        for directory, dirs, files in os.walk(path, onerror=failed):
            folder = Path(directory)
            if folder.name != ".git" and "HEAD" in files and "objects" in dirs and "refs" in dirs:
                return None
            for name in dirs + files:
                entry = folder / name
                info = entry.lstat()
                if (info.st_uid != uid or info.st_dev != root.st_dev
                        or getattr(info, "st_flags", 0) & DATALESS):
                    return None
                if name == ".git":
                    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                        return None
                    checkouts[folder] = stat.S_ISREG(info.st_mode)
                if not stat.S_ISDIR(info.st_mode):
                    if not (stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)):
                        return None
                    if cutoff is not None and max(info.st_mtime, getattr(info, "st_birthtime", 0)) >= cutoff:
                        return None
                    if info.st_nlink == 1:
                        size += info.st_blocks * 512
        return root, checkouts, size
    except (OSError, RecursionError):
        return None


def idle_copy(path, cutoff, sources, project_names):
    """Return a copy's identity and allocated bytes after checking files and Git."""
    inspected = inspect_workspace(path, cutoff)
    if inspected is None:
        return None
    root, checkouts, size = inspected
    if size < MIN_COPY_SIZE or any(checkouts.values()):
        return None
    try:
        # A temp name alone cannot identify a report or an export as a disposable copy.
        for entry in path.iterdir():
            if entry in checkouts or (entry.name == ".git" and path in checkouts):
                continue
            if path not in checkouts and not build_payload(entry, project_names):
                return None
        if any(not backed_up_checkout(repo, sources) for repo in checkouts):
            return None
        return root.st_dev, root.st_ino, size
    except OSError:
        return None
