"""Read-only checks for local storage. None of these paths are cleanup rules."""

import json
import os
import re
import stat
import subprocess
from pathlib import Path


MIB = 1 << 20
DATALESS = getattr(stat, "SF_DATALESS", 0x40000000)
EXCLUDE = {".Trash", ".ssh", ".gnupg", "CloudStorage", "Mobile Documents", "iCloud Drive",
           "Dropbox", "OneDrive", "Google Drive", "Creative Cloud Files"}
STORES = (
    ".codex", ".codex/sessions", ".codex/archived_sessions", ".codex/visualizations",
    ".codex/worktrees", ".codex/thread_history_1.sqlite", ".claude", ".claude/projects",
    ".gemini", ".gemini/antigravity/brain", ".gemini/antigravity/conversations",
    ".gemini/antigravity-cli", ".local/share/opencode", ".local/share/transcript-index",
    ".local/share/hsm", ".local/lib/hsm", "Library/Caches/hsm", "bambu-ax-staging",
    "Library/Application Support/Claude",
    "Library/Application Support/Codex", "Library/Application Support/BambuStudio",
    ".cargo", ".rustup", ".cache", ".npm", ".platformio", ".local", "Library/Developer",
    "Library/Caches", "Library/Caches/Homebrew", "Library/Caches/Google",
    "Library/Caches/Codex", "Library/Caches/com.google.antigravity",
    "Library/Application Support/Google/GoogleUpdater/crx_cache",
)
OUTPUTS = {
    "deps": ("node_modules", ".venv", "venv", "vendor", ".pnpm-store", "Pods"),
    "cache": (".cache", ".gradle", ".next", ".turbo", "__pycache__", ".pytest_cache", ".zig-cache"),
    "build": ("target", "out", "dist", "build", "DerivedData", ".build"),
}
KINDS = {name: kind for kind, names in OUTPUTS.items() for name in names}


def local_roots(home, temporary, cache):
    for path in home.iterdir():
        if path.name not in EXCLUDE | {"Library", "Desktop", "Documents"}:
            yield path
    for name in ("Caches", "Developer", "Application Support", "Logs", "Containers",
                 "Group Containers", "HTTPStorages", "Android", "ScreenRecordings", "iTunes",
                 "Saved Application State", "Metadata", "Fonts", "Autosave Information",
                 "WebKit", "MobileDevice", "Audio", "Frameworks"):
        yield home / "Library" / name
    yield from temporary
    if cache:
        yield cache
    yield from map(Path, ("/Applications", "/opt", "/usr/local", "/Users/Shared", "/Library",
                          "/private/var/db", "/private/var/log", "/private/var/tmp"))


def local_usage(roots, home, temporary, cache):
    """One metadata walk per root. Count hard links once within each root."""
    device = home.stat().st_dev
    uid = os.getuid()
    watch = {home / name for name in STORES} | {Path("/opt/homebrew")}
    if cache:
        watch.add(cache / "clang/ModuleCache")
    projects = home / "Developer"
    buckets = {home / "Library/Caches", home / "Library/Application Support",
               home / ".cache", home / ".local/share"}
    sizes, stores, partial = {}, [], set()
    scanned = 0

    def visit(path, info, inside_output=False):
        if (info.st_dev != device or getattr(info, "st_flags", 0) & DATALESS
                or stat.S_ISLNK(info.st_mode) or path.name in EXCLUDE):
            return 0, 0
        folder = stat.S_ISDIR(info.st_mode)
        kind = None
        size, latest = info.st_blocks * 512, info.st_mtime
        if folder:
            if not inside_output:
                kind = KINDS.get(path.name)
            git = rust = head = objects = refs = False
            try:
                with os.scandir(path) as entries:
                    for entry in entries:
                        try:
                            st = entry.stat(follow_symlinks=False)
                        except FileNotFoundError:
                            continue
                        except OSError:
                            partial.add(root)
                            continue
                        name = entry.name
                        if stat.S_ISDIR(st.st_mode):
                            objects |= name == "objects"
                            refs |= name == "refs"
                            git |= name == ".git"
                            amount, stamp = visit(path / name, st, inside_output or bool(kind))
                        elif stat.S_ISREG(st.st_mode) and not getattr(st, "st_flags", 0) & DATALESS:
                            git |= name == ".git"
                            head |= name == "HEAD"
                            rust |= name == ".rustc_info.json"
                            if st.st_nlink > 1:
                                if st.st_ino in linked:
                                    continue
                                linked.add(st.st_ino)
                            amount, stamp = st.st_blocks * 512, st.st_mtime
                            if name == "thread_history_1.sqlite" and path / name in watch:
                                sizes[path / name] = ("local", amount, stamp)
                        else:
                            continue
                        size += amount
                        latest = max(latest, stamp)
            except FileNotFoundError:
                return 0, 0
            except (OSError, RecursionError):
                partial.add(root)
            if head and objects and refs and info.st_uid == uid:
                stores.append(path)
                if size >= 32 * MIB:
                    kind = "git-dir"
            if rust:
                kind = "build"
            if path.parent == projects and not path.name.startswith("."):
                kind = "project"
            elif git and info.st_uid == uid:
                kind = "checkout"
            elif path.parent in temporary and info.st_uid == uid and size >= 64 * MIB:
                kind = "temp"
            elif path.parent in buckets and size >= 64 * MIB:
                kind = "local"
            elif path.name == "runs" and path.parent.name == ".cache":
                kind = "runs"
            elif path.name == "imports" and path.parent.name == "printer-control":
                kind = "imports"
            elif not rust and size < 8 * MIB:
                kind = None
        if path in watch or (path == root and size >= 64 * MIB):
            kind = kind or "local"
        if kind:
            sizes[path] = (kind, size, latest)
        return size, latest

    for root in roots:
        linked = set()
        try:
            info = root.lstat()
            if (stat.S_ISLNK(info.st_mode) or info.st_dev != device
                    or getattr(info, "st_flags", 0) & DATALESS or root.resolve(strict=True) != root):
                continue
            if not stat.S_ISDIR(info.st_mode) and info.st_blocks * 512 < 64 * MIB:
                continue
            visit(root, info)
            scanned += 1
        except FileNotFoundError:
            continue
        except (OSError, RuntimeError):
            partial.add(root)
    return sizes, stores, partial, scanned


def duplicates(store):
    """Preview Git's loose copies. An alternate can supply a pack outside this store."""
    def git(*args):
        return subprocess.check_output(
            ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "--git-dir=" + str(store),
             "--work-tree=" + str(store.parent), *args], stderr=subprocess.DEVNULL, timeout=30,
            env=dict(os.environ, GIT_NO_LAZY_FETCH="1", LC_ALL="C"))

    try:
        objects = store / "objects"
        if objects.resolve(strict=True) != objects:
            return None
        report = git("count-objects", "-v")
        matches = re.search(rb"(?m)^prune-packable: (\d+)$", report)
        if not matches:
            return None
        count = int(matches[1])
        shared = b"alternate: " in report or (objects / "info/alternates").exists()
        size = 0
        if count:
            preview = git("prune-packed", "--dry-run").splitlines()
            if len(preview) != count:
                return None
            for line in preview:
                match = re.search(rb"/objects/([a-f0-9]{2})/([a-f0-9]{38}|[a-f0-9]{62})$", line)
                if not match:
                    return None
                file = objects / match[1].decode() / match[2].decode()
                st = file.lstat()
                if not stat.S_ISREG(st.st_mode) or file.resolve(strict=True) != file:
                    return None
                if st.st_nlink == 1:
                    size += st.st_blocks * 512
        return count, size, shared
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return None


def recording_counts(tail):
    """Return only the most recent complete, numeric status for each printer."""
    last = {}
    for block in re.findall(r"(?ms)^\{\n.*?^\}", tail):
        try:
            row = json.loads(block)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("printer") not in ("Mark1", "Mark2", "H2C"):
            continue
        counts = {key: row[key] for key in ("active_or_recent", "evicted", "pending_eviction")
                  if type(row.get(key)) is int}
        if counts:
            last[row["printer"]] = counts
    return last


def archive_status(home, run, now):
    for job, log in (("h2c-recordings", "h2c-recordings/recordings.log"),
                     ("canon-offload", "canon-offload/offload.log"),
                     ("h2c-timelapse-gc", "h2c-gc/gc.log")):
        result = run("launchctl", "print", f"gui/{os.getuid()}/com.homesodamachine.{job}")
        fields = re.findall(r"(?m)^\t(state|last exit code|run interval) = (running|not running|-?\d+(?: seconds)?)$", result)
        status = [f"{key} {value}" for key, value in fields] or ["job status unavailable"]
        try:
            path = home / ".config" / log
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or getattr(info, "st_flags", 0) & DATALESS
                    or path.resolve(strict=True) != path):
                raise OSError
            status.append(f"log age {max(0, int(now - info.st_mtime)) // 60} min")
            if job != "h2c-timelapse-gc":
                with path.open("rb") as stream:
                    stream.seek(max(0, info.st_size - 65536))
                    tail = stream.read(65536).decode(errors="replace")
                if job == "h2c-recordings":
                    rows = recording_counts(tail)
                    for name, counts in sorted(rows.items()):
                        status.append(name + " " + ", ".join(f"{k} {v}" for k, v in counts.items()))
                    if not rows:
                        status.append("recording counts unavailable")
                else:
                    camera = re.findall(r'"status"\s*:\s*"([^"]*)"', tail)
                    if camera and camera[-1] in ("offline", "online", "ok", "error"):
                        status.append("camera " + camera[-1])
        except (OSError, RuntimeError):
            status.append("log unavailable")
        yield job + " · " + " · ".join(status)
