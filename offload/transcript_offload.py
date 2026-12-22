#!/usr/bin/env python3
"""Keep the transcripts of archived Claude Code, Codex, and Antigravity sessions in iCloud Drive.

A Claude Code session is offloaded once none of its files has been written for
--hours and the desktop app no longer shows it in the sidebar: the app has it
archived, or has no record of it. Its transcripts (the session's, its
subagents', and the copies Claude Code sets aside) and its spilled tool
results of 64 KB or more move into iCloud Drive under "Agent
transcripts/claude/projects", and a symlink takes each one's place.

A Codex rollout of 64 KB or more in ~/.codex/archived_sessions moves the same
way once it has gone --hours without a write, under "Agent
transcripts/codex/archived_sessions". A rollout the Codex app has unarchived
into ~/.codex/sessions gets its file back on the next run.

An Antigravity conversation archived in ~/.gemini/antigravity/conversation_summaries.db
(and its child subagents) moves logs, scratch and generated media of 64 KB or
more under ~/.gemini/antigravity/brain/<uuid>/, and idle
checkpointed ~/.gemini/antigravity/conversations/<uuid>.db files of 64 KB or
more (with no non-empty -wal sidecar) into "Agent transcripts/antigravity/"
once idle for --hours, leaving symlinks in place. Unarchived conversations get
their files back on the next run.

OpenCode stores sessions in a single live SQLite database
(~/.local/share/opencode/opencode.db) and is not symlink-offloaded.

Any copy under "Agent transcripts" that iCloud reports uploaded, and that has
also gone --hours without a write, is evicted from this disk.

The Claude desktop app reads a transcript only from a regular file, so it
shows an offloaded session's transcript as unavailable. The CLI reads and
appends through the symlinks, downloading an evicted copy. A session that is
back in the sidebar gets its files back on the next run.

The default dry run lists what would change; --apply does it. The hourly
LaunchAgent that install.sh loads runs it with --apply; see README.md.
Requires the Python standard library and osascript.
"""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

PROJECTS = Path.home() / ".claude" / "projects"
APP_SESSIONS = Path.home() / "Library" / "Application Support" / "Claude" / "claude-code-sessions"
ICLOUD = (Path.home() / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
          / "Agent transcripts")
MIRROR = ICLOUD / "claude" / "projects"
CODEX = Path.home() / ".codex"
CODEX_MIRROR = ICLOUD / "codex" / "archived_sessions"
ANTIGRAVITY = Path.home() / ".gemini" / "antigravity"
ANTIGRAVITY_MIRROR = ICLOUD / "antigravity" / "brain"
ANTIGRAVITY_CONV_MIRROR = ICLOUD / "antigravity" / "conversations"
LOCK = Path.home() / ".config" / "transcript-offload" / "lock"
MIN_BYTES = 64 * 1024
MEDIA = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".wav", ".mp3", ".mp4", ".webm", ".mov", ".pdf", ".html"}
ARCHIVE_BATCH = 1200
SF_DATALESS = 0x40000000  # st_flags bit of a file whose data lives only in iCloud
SESSION = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
INDEX_DIR = Path(__file__).resolve().parent.parent / "transcript-index"


def _load_indexer():
    """Import sibling transcript_index.py lazily so indexing never breaks offload."""
    if not (INDEX_DIR / "transcript_index.py").is_file():
        return None
    if str(INDEX_DIR) not in sys.path:
        sys.path.insert(0, str(INDEX_DIR))
    try:
        import transcript_index
        return transcript_index
    except Exception as e:
        print(f"  index warn: could not load transcript_index: {e}")
        return None


def index_before_offload(path, dst, runtime):
    """Extract dialogue + metadata into local SQLite FTS5 before moving to iCloud."""
    ti = _load_indexer()
    if not ti:
        return
    try:
        ti.index_single_file(str(path), runtime, raw_path_override=str(dst))
    except Exception as e:
        print(f"  index warn ({runtime}) {path}: {e}")


def sync_local_index():
    """Run a fast incremental local-only index sync (Codex SQLite, Antigravity, OpenCode, local Claude)."""
    ti = _load_indexer()
    if not ti:
        return
    try:
        con = ti.open_db()
        try:
            summary = ti.sync_local_index(con)
            print(f"  index sync: {summary}")
        finally:
            con.close()
    except Exception as e:
        print(f"  index sync warn: {e}")

# Evicts each listed path that iCloud reports uploaded; the rest stay pending.
# iCloud uploads and evicts a package (an .rtfd document, say) as one item, and the
# files inside it report no upload state, so a path inside one goes with its
# outermost package below argv[1]. Every package is found before the first
# eviction, because looking inside an evicted package downloads it again.
EVICT_JS = r"""
ObjC.import('Foundation');
function run(argv) {
  const fm = $.NSFileManager.defaultManager, root = argv[1];
  const paths = ObjC.unwrap($.NSString.stringWithContentsOfFileEncodingError(
      argv[0], $.NSUTF8StringEncoding, null)).split('\n').filter(Boolean);
  const isPackage = {}, outcome = {};
  const item = p => {
    let top = p;
    for (let dir = p.slice(0, p.lastIndexOf('/')); dir.length > root.length;
         dir = dir.slice(0, dir.lastIndexOf('/'))) {
      if (!(dir in isPackage)) {
        const pkg = Ref();
        $.NSURL.fileURLWithPathIsDirectory(dir, true).getResourceValueForKeyError(
            pkg, $.NSURLIsPackageKey, null);
        isPackage[dir] = ObjC.unwrap(pkg[0]) === true;
      }
      if (isPackage[dir]) top = dir;
    }
    return top;
  };
  const units = paths.map(item);
  return paths.map((p, i) => {
    const unit = units[i];
    if (!(unit in outcome)) {
      const url = $.NSURL.fileURLWithPath(unit), up = Ref();
      url.getResourceValueForKeyError(up, $.NSURLUbiquitousItemIsUploadedKey, null);
      outcome[unit] = ObjC.unwrap(up[0]) !== true ? 'pending'
          : fm.evictUbiquitousItemAtURLError(url, null) ? 'evicted' : 'failed';
    }
    return outcome[unit] + '\t' + p;
  }).join('\n');
}
"""


def in_sidebar():
    """CLI session ids the desktop app lists unarchived, or None without records."""
    shown, records = set(), 0
    for p in APP_SESSIONS.glob("*/*/local_*.json"):
        try:
            record = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        records += 1
        if record.get("cliSessionId") and not record.get("isArchived"):
            shown.add(record["cliSessionId"])
    return shown if records else None


def sessions(project):
    """Each session in a project folder with every file that belongs to it."""
    groups = {}
    for entry in project.iterdir():
        m = SESSION.match(entry.name)
        if m:
            groups.setdefault(m.group(0), []).append(entry)
    for sid, entries in sorted(groups.items()):
        files = []
        for entry in entries:
            if entry.is_dir() and not entry.is_symlink():
                for dirpath, _, names in os.walk(entry):
                    files += [Path(dirpath) / n for n in names if n != ".DS_Store"]
            else:
                files.append(entry)
        yield sid, files


def last_write(path):
    """mtime of a file, or of the iCloud copy its symlink points to."""
    try:
        if path.is_symlink() and not offloaded(path):
            return path.lstat().st_mtime
        return path.stat().st_mtime
    except OSError:
        return path.lstat().st_mtime


def offloaded(path):
    return path.is_symlink() and Path(os.readlink(path)).is_relative_to(ICLOUD)


def offloadable(path, project):
    if path.is_symlink() or not path.is_file():
        return False
    return ((".jsonl" in path.name or "tool-results" in path.relative_to(project).parts)
            and path.stat().st_size >= MIN_BYTES)


def offload(path, dst, runtime=None):
    """Index if applicable, then move a file to dst in iCloud Drive and leave a symlink; never overwrite."""
    if os.path.lexists(dst):
        dst = dst.with_name(f"{dst.stem}.{time.time_ns()}{dst.suffix}")
    if runtime:
        index_before_offload(path, dst, runtime)
    dst.parent.mkdir(parents=True, exist_ok=True)
    os.rename(path, dst)
    try:
        os.symlink(dst, path)
    except OSError:
        if not os.path.lexists(path):
            os.rename(dst, path)
        raise


def restore(link):
    """Put a local copy of the mirror file in the symlink's place, then drop the mirror file."""
    target = Path(os.readlink(link))
    tmp = link.with_name(f".{link.name}.restore")
    shutil.copyfile(target, tmp)  # downloads an evicted copy
    copied = tmp.stat().st_size
    st = target.stat()
    os.utime(tmp, (st.st_atime, st.st_mtime))
    os.rename(tmp, link)
    if target.stat().st_size > copied:  # appended through the symlink meanwhile
        with open(target, "rb") as src, open(link, "ab") as dst:
            src.seek(copied)
            shutil.copyfileobj(src, dst)
    target.unlink()
    return copied


def codex(args, cutoff, stamp):
    """Offload idle archived Codex rollouts and bring back the ones the app has unarchived."""
    moved = moved_bytes = restored = failed = 0
    for dirpath, _, names in os.walk(CODEX / "sessions"):
        for name in names:
            link = Path(dirpath) / name
            if not (link.is_symlink() and Path(os.readlink(link)).is_relative_to(CODEX_MIRROR)):
                continue
            if args.apply:
                try:
                    restore(link)
                except OSError as e:
                    print(f"  failed  {link}: {e}")
                    failed += 1
                    continue
            restored += 1
            print(f"  {'restored' if args.apply else 'would restore'}  codex  {link.name}")
    archive = CODEX / "archived_sessions"
    for path in sorted(archive.iterdir()) if archive.is_dir() else []:
        if path.is_symlink() or not path.is_file():
            continue
        st = path.stat()
        if st.st_size < MIN_BYTES or st.st_mtime >= cutoff:
            continue
        if args.apply:
            try:
                offload(path, CODEX_MIRROR / path.name, runtime="codex")
            except OSError as e:
                print(f"  failed  {path}: {e}")
                failed += 1
                continue
        moved += 1
        moved_bytes += st.st_size
    print(f"{stamp} :: codex archived sessions {'moved' if args.apply else 'would move'} "
          f"{moved_bytes / 1e9:.2f} GB in {moved} file(s); "
          f"{'restored' if args.apply else 'would restore'} {restored} unarchived")
    return failed


def antigravity_archives():
    """Return the archive state of known conversations, following children to their root."""
    db_path = ANTIGRAVITY / "conversation_summaries.db"
    if not db_path.is_file():
        return None
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1.0)
        try:
            parents = dict(con.execute(
                "SELECT conversation_id, parent_conversation_id FROM conversation_summaries").fetchall())
            archived = {
                row[0] for row in con.execute(
                    "SELECT conversation_id FROM conversations_fts GROUP BY conversation_id "
                    "HAVING MAX(COALESCE(archived, 0)) = 1").fetchall()
            }
            all_ids = set(parents.keys())
        finally:
            con.close()
    except sqlite3.Error:
        return None
    if not all_ids:
        return None
    states = {}
    for cid in all_ids:
        cur = cid
        seen = set()
        while cur in parents and parents[cur] and cur not in seen:
            seen.add(cur)
            cur = parents[cur]
        if cur in parents and cur not in seen:
            states[cid] = cur in archived
    return states


def archive_files(entry, *, restoring=False):
    """Generated files in one conversation. Never enter uploads or linked directories."""
    for root, dirs, names in os.walk(entry):
        folder = Path(root)
        generated = (folder.relative_to(entry).parts or ("",))[0] in {".system_generated", "scratch"}
        # Previous runs could put links inside hidden generated folders.
        legacy = restoring and generated
        dirs[:] = [d for d in dirs if d != ".user_uploaded" and not (folder / d).is_symlink()
                   and (legacy or not d.startswith(".") or d == ".system_generated")]
        for name in names:
            if name.startswith(".") and not legacy:
                continue
            path = folder / name
            if generated or path.suffix.lower() in MEDIA:
                yield path


def antigravity(args, cutoff, stamp):
    """Offload idle logs, media, and scratch files of archived Antigravity conversations; restore unarchived ones."""
    brain = ANTIGRAVITY / "brain"
    if not brain.is_dir():
        return 0
    states = antigravity_archives()
    if not states:
        print(f"{stamp} :: Antigravity archive state unavailable, skipping")
        return 1
    moved = moved_bytes = restored = failed = 0
    todo = []
    for entry in sorted(brain.iterdir()):
        if entry.name not in states or entry.is_symlink() or not entry.is_dir() or not SESSION.fullmatch(entry.name):
            continue
        files = list(archive_files(entry, restoring=not states[entry.name]))
        if not files:
            continue
        if not states[entry.name]:
            for f in files:
                if not (f.is_symlink() and Path(os.readlink(f)).is_relative_to(ANTIGRAVITY_MIRROR)):
                    continue
                if args.apply:
                    try:
                        restore(f)
                    except OSError as e:
                        print(f"  failed  {f}: {e}")
                        failed += 1
                        continue
                restored += 1
            continue
        newest = max(map(last_write, files), default=0)
        if newest >= cutoff:
            continue
        for f in files:
            if f.is_symlink() or not f.is_file():
                continue
            try:
                size = f.lstat().st_size
            except OSError:
                continue
            if size >= MIN_BYTES:
                todo.append((size, f))
    # Each uploaded item requires a separate iCloud eviction request.
    todo.sort(reverse=True)
    for size, f in todo[:ARCHIVE_BATCH]:
        if args.apply:
            try:
                if f.is_symlink() or f.lstat().st_mtime >= cutoff:
                    continue
                transcript = f.name in {"transcript_full.jsonl", "transcript.jsonl"}
                offload(f, ANTIGRAVITY_MIRROR / f.relative_to(brain),
                        runtime="antigravity" if transcript else None)
            except OSError as e:
                print(f"  failed  {f}: {e}")
                failed += 1
                continue
        moved += 1
        moved_bytes += size
    remainder = todo[ARCHIVE_BATCH:]
    if remainder:
        print(f"{stamp} :: Antigravity queued {sum(size for size, _ in remainder) / 1e9:.2f} GB "
              f"in {len(remainder)} file(s) for later runs")
    convs = ANTIGRAVITY / "conversations"
    conv_moved = conv_bytes = conv_restored = 0
    if convs.is_dir():
        for f in sorted(convs.iterdir()):
            if f.suffix != ".db" or not SESSION.fullmatch(f.stem):
                continue
            if f.stem not in states:
                continue
            if not states[f.stem]:
                if not (f.is_symlink() and Path(os.readlink(f)).is_relative_to(ANTIGRAVITY_CONV_MIRROR)):
                    continue
                if args.apply:
                    try:
                        restore(f)
                    except OSError as e:
                        print(f"  failed  {f}: {e}")
                        failed += 1
                        continue
                conv_restored += 1
                continue
            if f.is_symlink() or not f.is_file():
                continue
            try:
                st = f.lstat()
            except OSError:
                continue
            if st.st_size < MIN_BYTES or st.st_mtime >= cutoff:
                continue
            wal = convs / f"{f.name}-wal"
            shm = convs / f"{f.name}-shm"
            try:
                if wal.is_symlink() or shm.is_symlink() or (wal.exists() and wal.lstat().st_size > 0):
                    continue
            except OSError:
                continue
            if args.apply:
                try:
                    for sidecar in (wal, shm):
                        if sidecar.exists() and not sidecar.is_symlink():
                            sidecar.unlink()
                    offload(f, ANTIGRAVITY_CONV_MIRROR / f.name, runtime=None)
                except OSError as e:
                    print(f"  failed  {f}: {e}")
                    failed += 1
                    continue
            conv_moved += 1
            conv_bytes += st.st_size
    print(f"{stamp} :: antigravity archived sessions {'moved' if args.apply else 'would move'} "
          f"{(moved_bytes + conv_bytes) / 1e9:.2f} GB in {moved + conv_moved} file(s) "
          f"({conv_bytes / 1e9:.2f} GB in {conv_moved} db); "
          f"{'restored' if args.apply else 'would restore'} {restored + conv_restored} unarchived")
    return failed


def dataless(path):
    try:
        return bool(path.lstat().st_flags & SF_DATALESS)
    except OSError:
        return True


def resident(cutoff):
    """iCloud copies still held on this disk that have gone the idle time unwritten."""
    for dirpath, dirs, names in os.walk(ICLOUD):
        # An evicted folder holds nothing on disk, and looking inside an evicted package downloads it
        # again. Launch Services keeps reading the app bundles it has registered, so apps stay on disk.
        dirs[:] = [d for d in dirs if not d.endswith(".app") and not dataless(Path(dirpath) / d)]
        for name in names:
            if name == ".DS_Store":
                continue
            p = Path(dirpath) / name
            st = p.lstat()
            if not p.is_symlink() and st.st_blocks and not st.st_flags & SF_DATALESS and st.st_mtime < cutoff:
                yield p, st.st_blocks * 512


def evict(paths):
    with tempfile.NamedTemporaryFile("w", suffix=".txt") as listing:
        listing.write("\n".join(str(p) for p in paths))
        listing.flush()
        out = subprocess.run(["osascript", "-l", "JavaScript", "-e", EVICT_JS, listing.name, str(ICLOUD)],
                             capture_output=True, text=True, check=True).stdout
    return dict(line.split("\t", 1)[::-1] for line in out.splitlines() if "\t" in line)


def main():
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--hours", type=float, default=24.0,
                   help="offload archived sessions idle longer than this many hours (default: 24)")
    p.add_argument("--apply", action="store_true",
                   help="move, restore and evict; without it, only list")
    args = p.parse_args()

    LOCK.parent.mkdir(parents=True, exist_ok=True)
    lock = open(LOCK, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} :: another offload is running")
        return 0

    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    cutoff = time.time() - args.hours * 3600
    shown = in_sidebar()
    moved = moved_bytes = restored = restored_bytes = idle = active = sidebar = failed = 0
    projects = sorted(d for d in PROJECTS.iterdir() if d.is_dir() and not d.is_symlink())
    if shown is None:
        print(f"{stamp} :: no desktop app session records under {APP_SESSIONS}; "
              "no Claude Code session moved")
        projects, failed = [], 1
    for project in projects:
        for sid, files in sessions(project):
            if sid in shown:
                sidebar += 1
                back = [f for f in files if offloaded(f)]
                for f in back:
                    if not args.apply:
                        restored += 1
                        continue
                    try:
                        restored_bytes += restore(f)
                        restored += 1
                    except OSError as e:
                        print(f"  failed  {f}: {e}")
                        failed += 1
                if back:
                    print(f"  {'restored' if args.apply else 'would restore'}  "
                          f"{len(back):4d} file(s)  {project.name}/{sid}")
                continue
            newest = max(map(last_write, files), default=0)
            if newest >= cutoff:
                active += 1
                continue
            todo = [f for f in files if offloadable(f, project)]
            if not todo:
                continue
            sizes = [f.stat().st_size for f in todo]
            idle += 1
            if args.apply:
                done = []
                for f, n in zip(todo, sizes):
                    try:
                        offload(f, MIRROR / project.name / f.relative_to(project), runtime="claude")
                        done.append(n)
                    except OSError as e:
                        print(f"  failed  {f}: {e}")
                        failed += 1
                sizes = done
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(newest))
            print(f"  {'moved' if args.apply else 'would move'}  {when}  "
                  f"{sum(sizes) / 1e6:9.1f} MB  {len(sizes):4d} file(s)  {project.name}/{sid}")
            moved += len(sizes)
            moved_bytes += sum(sizes)

    failed += codex(args, cutoff, stamp)
    failed += antigravity(args, cutoff, stamp)
    if args.apply:
        sync_local_index()
    held = dict(resident(cutoff)) if ICLOUD.is_dir() else {}
    evicted = evicted_bytes = pending = 0
    if args.apply and held:
        try:
            outcomes = evict(held)
        except subprocess.CalledProcessError as e:
            print(f"  eviction failed: {e.stderr.strip()}")
            outcomes, failed = {}, failed + 1
        for path, outcome in outcomes.items():
            if outcome == "evicted":
                evicted += 1
                evicted_bytes += held[Path(path)]
            elif outcome == "pending":
                pending += 1
            else:
                print(f"  failed to evict  {path}")
                failed += 1

    if args.apply:
        tail = (f"restored {restored_bytes / 1e9:.2f} GB in {restored} file(s); "
                f"evicted {evicted_bytes / 1e9:.2f} GB in {evicted} file(s), "
                f"{pending} awaiting upload")
    else:
        tail = (f"would restore {restored} file(s); {sum(held.values()) / 1e9:.2f} GB in "
                f"{len(held)} iCloud file(s) to evict once uploaded")
    print(f"{stamp} :: transcripts {'moved' if args.apply else 'would move'} "
          f"{moved_bytes / 1e9:.2f} GB in {moved} file(s) from {idle} session(s); {tail}; "
          f"{sidebar} in the sidebar, {active} other(s) written within {args.hours:g} h"
          + (f"; {failed} failed" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
