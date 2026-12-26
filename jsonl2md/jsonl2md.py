#!/usr/bin/env python3
"""jsonl2md - export clean Claude, Codex, OpenCode, Antigravity, and Chrome web conversations as markdown.

Six sources, each with a list verb and an export verb, plus a standalone renderer:

  Claude Code sessions (a project on disk):
    list-sessions          List titled desktop sessions and VSCode-extension
                           sessions for --cwd.
    recent-prompts         What you last asked for, newest first, across every
                           session at once -- timestamp, text, and the line it
                           lives on. --since gates on whether you are around.
    situation              One board joining title, SendMessage address, live
                           state, and how long since each was last asked.
    export-session <title> Export one session to .md (filename = title). Also
                           accepts a raw cliSessionId (or unique prefix).
    export-session --all   Export every session matching the filter.
    ... --compact [N]      Cut the middle out of each agent run, keeping N lines
                           at either end. Your turns are never cut.

  Claude.ai chats (desktop app sidebar):
    list-chats             List the top --limit chats in sidebar order.
    export-chat <name>     Export one chat to .md (filename = chat name).
    export-chat --all      Export every chat in the top --limit window.

  Chrome web chats (claude.ai, gemini.google.com, chatgpt.com via `browse`):
    list-chrome-chats            List recent chats in Chrome (--site claude|gemini|chatgpt|all).
    export-chrome-chat <target>  Export by full URL, exact title, or id prefix to .md.
    export-chrome-chat --all     Export the top --limit chats for --site.

  Codex desktop tasks (current project):
    list-codex-sessions          List user-titled, non-archived tasks.
    export-codex-session <title> Export one task's complete visible dialogue.

  OpenCode sessions (current project):
    list-opencode-sessions          List non-archived, top-level sessions.
    export-opencode-session <title> Export one session's complete visible dialogue.

  Antigravity conversations (current project):
    list-antigravity-sessions          List non-archived, top-level conversations.
    export-antigravity-session <title> Export one conversation's complete visible dialogue.

  Standalone:
    render <path.jsonl>    Render any Claude Code .jsonl (or stdin) to .md on stdout.

  Cross-session (all four runtimes):
    board                  One roster across Claude, Codex, OpenCode, and Antigravity.
    send <title> <text>    Deliver to a live agent, steering or waking it directly.
    whoami                 Print the calling session's title and Model: trailer.

Desktop-app Claude sessions are discovered from Claude.app's metadata at
    ~/Library/Application Support/Claude/claude-code-sessions/<workspace>/<device>/local_*.json
VSCode-extension sessions carry no such titled record; they're discovered from
the running-process descriptors at
    ~/.claude/sessions/<pid>.json          (entrypoint == "claude-vscode")
and named from the VSCode extension's own live state (the open Claude tab's
rename, else the sessions-sidebar label) at
    ~/Library/Application Support/Code/User/workspaceStorage/*/state.vscdb
Both resolve to transcripts at
    ~/.claude/projects/<cwd-with-slashes-as-dashes>/<cliSessionId>.jsonl
OpenCode sessions are read from ~/.local/share/opencode/opencode.db.
Antigravity conversations are read from ~/.gemini/antigravity/conversation_summaries.db
and ~/.gemini/antigravity/brain/<id>/.system_generated/logs/transcript_full.jsonl.
Chats are fetched from claude.ai using cookies decrypted from the desktop app's cookie store.
Chrome web chats (claude.ai, gemini.google.com, chatgpt.com) are captured through the `browse`
CLI in temporary background tabs that close automatically after each call.
"""

import argparse
import contextlib
import functools
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from urllib.parse import unquote, urlparse
from urllib.request import Request, urlopen

from chrome_chats import (ChromeError, SITES as CHROME_SITES, detect_site,
                          fetch_chrome_chat, list_chrome_chats,
                          normalize_extracted_turns, parse_execute_output,
                          resolve_chrome_target, slice_from_turn)
from quoted_replies import antigravity_request, claude_midturn, codex_request
from live_relay import (DeliveryError, opencode_service_url, send_claude, send_codex,
                        send_opencode)

def _detect_default_cwd():
    try:
        top = subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"],
            stderr=subprocess.DEVNULL, text=True, timeout=2,
        ).strip()
        if top:
            return top
    except Exception:
        pass
    return os.getcwd()


DEFAULT_CWD = _detect_default_cwd()
META_ROOT = os.path.expanduser("~/Library/Application Support/Claude/claude-code-sessions")
SESSIONS_ROOT = os.path.expanduser("~/.claude/sessions")
VSCODE_WS_STORAGE = os.path.expanduser("~/Library/Application Support/Code/User/workspaceStorage")
JSONL_ROOT = os.path.expanduser("~/.claude/projects")
CLAUDE_APP_DIR = os.path.expanduser("~/Library/Application Support/Claude")
COOKIE_DB = os.path.join(CLAUDE_APP_DIR, "Cookies")
KEYCHAIN_SERVICE = "Claude Safe Storage"
KEYCHAIN_ACCOUNT = "Claude Key"
CODEX_HOME = os.path.expanduser(os.environ.get("CODEX_HOME", "~/.codex"))
# OpenCode keeps every session in one SQLite file. OPENCODE_DB names another one, and a
# relative value resolves under the data directory, as `opencode debug paths db` reports.
_OPENCODE_DATA = os.path.join(
    os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "opencode")
OPENCODE_DB = os.path.join(_OPENCODE_DATA, os.environ.get("OPENCODE_DB") or "opencode.db")

def _latest_codex_db(stem):
    paths = glob.glob(os.path.join(CODEX_HOME, f"{stem}_*.sqlite"))
    if not paths:
        return os.path.join(CODEX_HOME, f"{stem}_1.sqlite")

    def version(path):
        match = re.search(r"_(\d+)\.sqlite$", path)
        return int(match.group(1)) if match else -1

    return max(paths, key=version)


CODEX_STATE_DB = _latest_codex_db("state")
CODEX_HISTORY_DB = _latest_codex_db("thread_history")

# The CLI supplies the normalized read projection; live_relay uses the running
# desktop app for delivery. `CODEX_CLI` overrides the read-side CLI search.
CODEX_CLI_CANDIDATES = (
    os.environ.get("CODEX_CLI") or "",
    "/Applications/ChatGPT.app/Contents/Resources/codex",
    os.path.expanduser("~/.codex/bin/codex"),
)


def codex_cli():
    """The codex binary, or None. Bundled path first, then $PATH."""
    for path in CODEX_CLI_CANDIDATES:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return shutil.which("codex")


SF_DATALESS = 0x40000000  # st_flags bit on macOS for an evicted iCloud placeholder


def is_dataless(path):
    """True when path (or its symlink target) is an evicted iCloud Drive placeholder."""
    if not path:
        return False
    try:
        real = os.path.realpath(path)
        st = os.lstat(real)
    except OSError:
        return False
    return bool(getattr(st, "st_flags", 0) & SF_DATALESS)


def _evict_icloud(path):
    """Best-effort re-eviction of a hydrated iCloud file after an explicit --allow-icloud read."""
    try:
        real = os.path.realpath(path)
        subprocess.run(["brctl", "evict", real], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        pass


def _read_text_safe(path, *, allow_icloud=False, auto_evict=True):
    """Read a text transcript without silently hydrating a dataless iCloud copy."""
    if not path or not os.path.exists(path):
        raise TranscriptError(f"missing transcript: {path}")
    was_dataless = is_dataless(path)
    if was_dataless and not allow_icloud:
        raise TranscriptError(
            f"transcript is offloaded in iCloud (dataless): {path}\n"
            "Search or view it locally via 'transcript-index search' / 'transcript-index show', "
            "or re-run with --allow-icloud to hydrate this one file and re-evict it afterwards."
        )
    try:
        with open(path, "r", errors="replace") as fh:
            return fh.read()
    finally:
        if was_dataless and auto_evict:
            _evict_icloud(path)


def _iter_rollout_lines(path, *, allow_icloud=False, auto_evict=True):
    """Yield decoded lines from a .jsonl or .jsonl.zst rollout, guarding dataless iCloud files."""
    if not path or not os.path.exists(path):
        return
    was_dataless = is_dataless(path)
    if was_dataless and not allow_icloud:
        raise TranscriptError(
            f"rollout is offloaded in iCloud (dataless): {path}\n"
            "Pass --allow-icloud to hydrate and re-evict it, or use local SQLite history."
        )
    try:
        if path.endswith(".zst"):
            zstd = shutil.which("zstd") or "/opt/homebrew/bin/zstd"
            if not os.path.exists(zstd):
                raise TranscriptError(f"zstd not installed; cannot read {path}")
            proc = subprocess.Popen([zstd, "-dc", path], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                assert proc.stdout is not None
                for raw in proc.stdout:
                    yield raw.decode("utf-8", "replace")
            finally:
                proc.stdout.close() if proc.stdout else None
                proc.wait()
        else:
            with open(path, "r", errors="replace") as fh:
                for line in fh:
                    yield line
    finally:
        if was_dataless and auto_evict:
            _evict_icloud(path)


def iter_records(text):
    decoder = json.JSONDecoder()
    i, n = 0, len(text)
    while i < n:
        while i < n and text[i].isspace():
            i += 1
        if i >= n:
            break
        obj, end = decoder.raw_decode(text, i)
        yield obj
        i = end


# The user side of a transcript is not all speech. Tool results come back as
# role "user", and so does everything the harness posts under the user's name:
# background-task notifications, local command output, the expanded body of a
# slash command, a peer session's message. Each is either flagged
# (`toolUseResult`, `isMeta`, `isSidechain`) or wears its own envelope tag, so
# what the human typed is separable from what was typed for them.

SYSTEM_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
COMMAND_NAME_RE = re.compile(r"<command-name>\s*(.*?)\s*</command-name>", re.S)
COMMAND_ARGS_RE = re.compile(r"<command-args>\s*(.*?)\s*</command-args>", re.S)
ATTACH_MARK_RE = re.compile(r"^<!--\s*attach\s*-->[ \t]*\n?", re.M)
# A slash command normally arrives wearing a <command-name> envelope. One that
# never expanded arrives flagged isMeta with no envelope and no body -- the only
# trace of it is the line that was typed. This matches that line and nothing
# else: across 1795 isMeta records in the corpus, every other one is either an
# expanded command body (prose) or a tagged envelope.
BARE_COMMAND_RE = re.compile(r"^/[A-Za-z0-9][\w:-]*(?:[ \t]+\S.*)?$")
RELAY_PREFIXES = ("Agent message from ", "\U0001f4ec RELAYED MESSAGE")
INJECTED = (
    "<task-notification>",
    "<local-command-stdout>",
    "<local-command-caveat>",
    "<cross-session-message",
    "Another Claude session sent a message:",
) + RELAY_PREFIXES


def user_speech(obj, text):
    """What the human typed in this user record, or "" if they typed nothing.

    A slash command arrives as an envelope and renders as the line you actually
    typed, `/name args`; an attached quote keeps the quote and drops its marker;
    system reminders are cut wherever they were spliced in."""
    if "toolUseResult" in obj or obj.get("isSidechain"):
        return ""
    text = SYSTEM_REMINDER_RE.sub("", text).strip()
    if obj.get("isMeta"):
        # isMeta covers everything typed for the human -- expanded bodies, task
        # notifications -- and also an unexpanded slash command, which they did
        # type. A caller gating on "is the human here" reads a fleet driven by
        # slash commands as an empty one if this is dropped with the rest.
        return text if BARE_COMMAND_RE.match(text) else ""
    if not text or text.startswith(INJECTED):
        return ""
    name = COMMAND_NAME_RE.search(text)
    if name:
        args = COMMAND_ARGS_RE.search(text)
        return f"{name.group(1)} {args.group(1) if args else ''}".strip()
    return ATTACH_MARK_RE.sub("", text).strip()


def _queue_operation_text(obj):
    """Extract typed user speech from a Claude Code queue-operation enqueue record."""
    if obj.get("type") != "queue-operation" or obj.get("operation") != "enqueue":
        return ""
    content = obj.get("content")
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = "\n\n".join(
            p.get("text", "") for p in content
            if isinstance(p, dict) and p.get("type") == "text"
        )
    else:
        return ""
    return user_speech({}, text.strip())


def extract_message(obj):
    obj = claude_midturn(obj)
    if obj.get("type") == "queue-operation":
        text = _queue_operation_text(obj)
        return ("user", text) if text else ("queue-operation", "")
    msg = obj.get("message") or {}
    role = msg.get("role") or obj.get("type")
    content = msg.get("content")
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = "\n\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    else:
        text = ""
    text = text.strip()
    if role == "user":
        text = user_speech(obj, text)
    return role, text


# A long session is mostly agent. Between two things you said there can be
# dozens of assistant messages, one per tool step, and the shape of that run
# reads off its first lines and its last: what it set out to do, and what it
# landed. The middle is the working. Compaction coalesces each run of
# consecutive assistant turns into one block and cuts that middle out, keeping
# N lines at either end. Your own turns are never cut -- they are the spine the
# rest hangs off, and the reason to read a compacted transcript at all.


def turns_of(records):
    turns = []
    pending_qop_norm = None
    for obj in records:
        is_qop = obj.get("type") == "queue-operation"
        role, text = extract_message(obj)
        if role not in ("user", "assistant") or not text:
            continue
        if is_qop:
            norm = _norm(text)
            turns.append(("user", text))
            pending_qop_norm = norm
            continue
        if role == "user" and pending_qop_norm is not None:
            if _norm(text) == pending_qop_norm:
                pending_qop_norm = None
                continue
        pending_qop_norm = None
        turns.append((role, text))
    return turns


def agent_runs(turns):
    """[(role, text)] -> [(role, text, n_messages)] with consecutive assistant
    turns merged, so one elision spans a whole run instead of each message."""
    out = []
    for role, text in turns:
        if role == "assistant" and out and out[-1][0] == "assistant":
            _, prev, n = out[-1]
            out[-1] = (role, prev + "\n\n" + text, n + 1)
        else:
            out.append((role, text, 1))
    return out


def elide_middle(text, keep, n_messages=1):
    """Keep the first and last `keep` lines; replace the rest with a count. The
    guard is 2*keep+4, not 2*keep, so a block can never come back longer than
    it went in."""
    lines = text.split("\n")
    if len(lines) <= 2 * keep + 4:
        return text
    cut = len(lines) - 2 * keep
    across = f" across {n_messages} messages" if n_messages > 1 else ""
    return "\n".join(lines[:keep] + ["", f"[... {cut} lines{across} ...]", ""] + lines[-keep:])


def render_blocks(turns, compact=0):
    runs = agent_runs(turns) if compact else [(r, t, 1) for r, t in turns]
    blocks = []
    for role, text, n in runs:
        if compact and role == "assistant":
            text = elide_middle(text, compact, n)
        label = "User" if role == "user" else "Assistant"
        blocks.append(f"---\n\n# {label}\n\n---\n\n{text}\n")
    return "\n".join(blocks)


def render_md(records, compact=0):
    return render_blocks(turns_of(records), compact)


# --- Codex desktop tasks -----------------------------------------------------
#
# `state_5.sqlite` carries the task names the desktop app shows. The history
# projection beside it carries normalized UI items: a real prompt is a
# `userMessage`, visible agent prose is an `agentMessage`, and tools/reasoning
# are different item types. Reading those two types is the Codex equivalent of
# `extract_message` above, without having to reverse-engineer system/developer
# envelopes from the rollout JSONL.


@contextlib.contextmanager
def _sqlite_readonly(path):
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only = ON")
    try:
        yield db
    finally:
        db.close()


def list_codex_sessions(target_cwd):
    """User-titled, non-archived Codex tasks in the named project."""
    cwd = os.path.realpath(os.path.expanduser(target_cwd))
    with _sqlite_readonly(CODEX_STATE_DB) as db:
        rows = db.execute(
            """
            SELECT id, name AS title, recency_at_ms, history_mode, rollout_path
              FROM threads
             WHERE cwd = ?
               AND archived = 0
               AND name IS NOT NULL
               AND name <> ''
               AND (thread_source IS NULL OR thread_source = 'user')
             ORDER BY recency_at_ms DESC, id DESC
            """,
            (cwd,),
        ).fetchall()
    return [dict(row) for row in rows]


def _codex_session_by_id(positional):
    """Find any Codex thread (including archived ones) by exact id or unique prefix."""
    if not positional or not os.path.exists(CODEX_STATE_DB):
        return None
    with _sqlite_readonly(CODEX_STATE_DB) as db:
        rows = db.execute(
            """
            SELECT id, COALESCE(NULLIF(name, ''), NULLIF(title, ''), id) AS title,
                   recency_at_ms, history_mode, rollout_path, archived
              FROM threads
             WHERE id = ? OR id LIKE ?
             ORDER BY recency_at_ms DESC, id DESC
            """,
            (positional, positional + "%"),
        ).fetchall()
    exact = [dict(r) for r in rows if r["id"] == positional]
    if len(exact) == 1:
        return exact[0]
    if len(rows) == 1:
        return dict(rows[0])
    if len(rows) > 1:
        sys.stderr.write(f"Codex thread-id prefix {positional!r} matches {len(rows)} tasks (including archived):\n")
        for r in rows[:10]:
            sys.stderr.write(f"  {r['id']}  {r['title']}\n")
        sys.exit(1)
    return None


def resolve_codex_target(positional, cwd):
    """Resolve one exact task title, or an exact/unique thread-id prefix (active or archived)."""
    sessions = list_codex_sessions(cwd)
    by_title = [s for s in sessions if s["title"] == positional]
    if len(by_title) == 1:
        return by_title[0]
    if len(by_title) > 1:
        sys.stderr.write(
            f"Ambiguous Codex task title {positional!r} ({len(by_title)} matches). "
            "Pass a thread id:\n"
        )
        for s in by_title:
            sys.stderr.write(f"  {s['id']}\n")
        sys.exit(1)
    by_id = [s for s in sessions if s["id"].startswith(positional)]
    if len(by_id) == 1:
        return by_id[0]
    if len(by_id) > 1:
        sys.stderr.write(f"Codex thread-id prefix {positional!r} matches {len(by_id)} tasks:\n")
        for s in by_id:
            sys.stderr.write(f"  {s['id']}  {s['title']}\n")
        sys.exit(1)
    if UUID_RE.match(positional or ""):
        archived_hit = _codex_session_by_id(positional)
        if archived_hit:
            return archived_hit
    sys.stderr.write(f"No user-titled Codex task {positional!r} in {os.path.realpath(cwd)}.\n")
    sys.stderr.write("Run 'jsonl2md.py list-codex-sessions' to see exact titles.\n")
    sys.exit(1)


# A live thread's sqlite projection lags the conversation badly -- a task an hour
# into its work can project four turns. The rollout JSONL beside it is the source
# of truth and is written as the turn happens, so it is what a reader wanting to
# know what another agent is doing RIGHT NOW has to read. The projection stays as
# the fallback for threads migrated before rollouts were kept.

# Everything the Codex harness posts under the user's name: peer-task envelopes,
# the environment block, the plugin advert, and the body of an invoked skill --
# the counterparts of the slash-command bodies and system reminders the Claude
# renderer drops. The line the user actually typed to invoke a skill is a normal
# user turn and survives.
CODEX_NOISE_PREFIXES = (
    "<codex_delegation>",
    "<environment_context>",
    "<recommended_plugins>",
    "<skill>",
    "<user_instructions>",
) + RELAY_PREFIXES


def _clean_codex_user_text(text):
    """Strip Codex harness prefixes and file manifests while preserving the user's request."""
    text = (text or "").strip()
    if not text or text.startswith(CODEX_NOISE_PREFIXES):
        return ""
    words, reply, _ = codex_request(text)
    return reply or words


def _codex_text(payload, keys=("text",)):
    out = []
    for part in payload.get("content") or []:
        if not isinstance(part, dict):
            continue
        for k in keys:
            if part.get(k):
                out.append(part[k])
    return "\n\n".join(out).strip()


def codex_rollout_files(thread_id, newest_path=None, *, allow_icloud=False):
    """Every local (or --allow-icloud) rollout file for one thread, oldest first.

    A resumed task writes a NEW rollout file and `threads.rollout_path` names
    only the latest, so reading that alone loses everything before the resume --
    including, typically, the opening request. Dataless iCloud rollouts are
    skipped unless allow_icloud=True so codex_dialogue() falls back cleanly to
    local thread_history_1.sqlite without triggering gigabyte downloads.
    """
    candidates = []
    for pattern in (
        os.path.join(CODEX_HOME, "sessions", "*", "*", "*", f"rollout-*{thread_id}*.jsonl"),
        os.path.join(CODEX_HOME, "sessions", "*", "*", "*", f"rollout-*{thread_id}*.jsonl.zst"),
        os.path.join(CODEX_HOME, "archived_sessions", f"rollout-*{thread_id}*.jsonl"),
        os.path.join(CODEX_HOME, "archived_sessions", f"rollout-*{thread_id}*.jsonl.zst"),
    ):
        candidates.extend(glob.glob(pattern))
    paths = sorted(set(candidates))
    if newest_path and newest_path not in paths and os.path.exists(newest_path):
        paths.append(newest_path)
    if not allow_icloud:
        paths = [p for p in paths if not is_dataless(p)]
    return paths


SEAM_KEY = 48       # normalized chars compared across a resume boundary
SEAM_WINDOW = 4     # turns either side of the seam to look at


def _norm(text):
    return " ".join(text.replace("\\", "").split())


def _seam_key(role, text):
    """The identity a turn keeps across a resume, or None if it is too short to judge.

    A replayed turn is not byte-identical: the resume re-renders it, so escaping
    and even an expanded path can differ mid-string. What survives is the opening,
    so the seam matches on that -- and only on the seam, where a repeat is a
    replay rather than the user saying the same thing twice.
    """
    key = _norm(text)[:SEAM_KEY]
    return (role, key) if len(key) >= 24 else None


def codex_thread_dialogue(thread_id, newest_path=None, *, allow_icloud=False):
    """Turns across every rollout file for a thread, spliced at the seams.

    A resume replays the message it resumed from, so the same turn ends one file
    and begins the next -- with different escaping, which is why the seam is
    matched on normalized text rather than equality.
    """
    turns = []
    for path in codex_rollout_files(thread_id, newest_path, allow_icloud=allow_icloud):
        chunk = codex_rollout_dialogue(path, allow_icloud=allow_icloud)
        if turns and chunk:
            tail = {k for k in (_seam_key(r, t) for r, t in turns[-SEAM_WINDOW:]) if k}
            while chunk and _seam_key(*chunk[0]) in tail:
                chunk.pop(0)
        turns.extend(chunk)
    return turns


def codex_rollout_dialogue(rollout_path, *, allow_icloud=False):
    """Every visible human/agent turn from a Codex rollout JSONL (.jsonl or .jsonl.zst)."""
    turns = []
    for line in _iter_rollout_lines(rollout_path, allow_icloud=allow_icloud):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if obj.get("type") != "response_item":
            continue
        payload = obj.get("payload") or {}
        if payload.get("type") != "message":
            continue        # agent_message == subagent traffic, not dialogue
        role = payload.get("role")
        if role == "user":
            text = _clean_codex_user_text(_codex_text(payload))
        elif role == "assistant":
            text = _codex_text(payload)
        else:
            continue        # developer/system context
        if text:
            turns.append((role, text))
    return turns


def codex_dialogue(thread_id, rollout_path=None, *, allow_icloud=False):
    """Every visible human/agent text item, in rollout order.

    Reads local rollout JSONLs when present, falling back to local
    thread_history_1.sqlite for archived/offloaded threads without triggering
    iCloud downloads (unless allow_icloud=True).
    """
    turns = codex_thread_dialogue(thread_id, rollout_path, allow_icloud=allow_icloud)
    if turns:
        return turns
    with _sqlite_readonly(CODEX_HISTORY_DB) as db:
        rows = db.execute(
            """
            SELECT item_json
              FROM thread_items
             WHERE thread_id = ?
               AND item_type IN ('userMessage', 'agentMessage')
             ORDER BY rollout_ordinal
            """,
            (thread_id,),
        ).fetchall()
    turns = []
    for row in rows:
        item = json.loads(row["item_json"])
        if item.get("type") == "userMessage":
            raw_text = "\n\n".join(
                part.get("text", "")
                for part in item.get("content", [])
                if part.get("type") == "text"
            ).strip()
            text = _clean_codex_user_text(raw_text)
            role = "user"
        elif item.get("type") == "agentMessage":
            text = (item.get("text") or "").strip()
            role = "assistant"
        else:
            continue
        if text:
            turns.append((role, text))
    return turns


def codex_envelope(text, sender, reply_to, reply_label, sent_at=None):
    """Identify the sender, send time, and optional reply route."""
    stamp = datetime.fromtimestamp(time.time() if sent_at is None else sent_at,
                                   timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    body = f"Agent message from {sender or 'unknown'} · sent {stamp}\n\n{text}\n"
    if reply_to:
        command = shlex.join(["python3", os.path.abspath(__file__), "send", reply_to,
                              "<your answer>", "--from", "<your task title>"])
        body += f"\nReply to {reply_label or reply_to}:\n{command}\n"
    return body


# --- Antigravity conversations -----------------------------------------------
#
# Antigravity indexes conversations in `conversation_summaries.db` and writes
# full per-step logs at `brain/<id>/.system_generated/logs/transcript_full.jsonl`
# (with a truncated sibling `transcript.jsonl`). User prompts live in `USER_INPUT`
# steps wrapped in `<USER_REQUEST>...</USER_REQUEST>` alongside metadata tags;
# visible agent prose lives in `PLANNER_RESPONSE.content` (while `thinking`,
# `tool_calls`, `GENERIC`, `SYSTEM_MESSAGE`, and `CHECKPOINT` steps are internal).

AGY_USER_REQUEST_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.S)
AGY_WRAPPER_RE = re.compile(
    r"<(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|SYSTEM_MESSAGE)>.*?"
    r"</(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|SYSTEM_MESSAGE)>",
    re.S,
)
AGY_SYNTHETIC_APPROVAL_RE = re.compile(
    r"^(?:Comments on artifact URI:\s*\S+\s*)?The user has approved this document\.?$",
    re.I | re.S,
)


def _export_to_stdout(args):
    """Write markdown to stdout for --tail, --out -, or omitted --out when stdout is redirected."""
    if getattr(args, "tail", None):
        return True
    out = getattr(args, "out", None)
    if out == "-":
        return True
    if out is None and not sys.stdout.isatty():
        return True
    return False


def _antigravity_app_dir():
    return os.path.expanduser(os.environ.get("ANTIGRAVITY_APP_DATA_DIR") or "~/.gemini/antigravity")


def _antigravity_db():
    return os.path.join(_antigravity_app_dir(), "conversation_summaries.db")


def _antigravity_workspace_paths(raw):
    """Decode Antigravity's `workspace_uris` column to normalized local paths."""
    if not raw:
        return []
    uris = []
    if isinstance(raw, str):
        text = raw.strip()
        if text.startswith("["):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    uris = [u for u in parsed if isinstance(u, str) and u.strip()]
            except ValueError:
                uris = []
        elif text:
            uris = [text]
    paths = []
    for uri in uris:
        if uri.startswith("file://"):
            path = unquote(urlparse(uri).path)
        else:
            path = uri
        if path:
            paths.append(os.path.realpath(os.path.expanduser(path)))
    return paths


def _antigravity_status(status, not_fully_idle):
    if status == "CASCADE_RUN_STATUS_RUNNING" or bool(not_fully_idle):
        return "working"
    return "idle"


def _antigravity_transcript_path(conv_id, *, allow_dataless=True):
    logs = os.path.join(_antigravity_app_dir(), "brain", conv_id, ".system_generated", "logs")
    for name in ("transcript_full.jsonl", "transcript.jsonl"):
        path = os.path.join(logs, name)
        if os.path.exists(path):
            if not allow_dataless and is_dataless(path):
                continue
            return path
    return None


def antigravity_fts_dialogue(conv_id):
    """Read indexed user/agent text from local Antigravity conversations_fts (zero iCloud I/O)."""
    db_path = _antigravity_db()
    if not os.path.exists(db_path):
        return []
    try:
        with _sqlite_readonly(db_path) as db:
            rows = db.execute(
                """
                SELECT chunk_index, user_body, agent_body
                  FROM conversations_fts
                 WHERE conversation_id = ?
                   AND chunk_index >= 0
                 ORDER BY chunk_index ASC
                """,
                (conv_id,),
            ).fetchall()
    except sqlite3.Error:
        return []
    turns = []
    for row in rows:
        u = (row["user_body"] or "").strip()
        a = (row["agent_body"] or "").strip()
        if u:
            turns.append(("user", u))
        if a:
            turns.append(("assistant", a))
    return turns


def list_antigravity_sessions(target_cwd, *, all_projects=False):
    """Titled, non-archived, top-level Antigravity conversations for target_cwd."""
    cwd = os.path.realpath(os.path.expanduser(target_cwd))
    with _sqlite_readonly(_antigravity_db()) as db:
        archived = set()
        try:
            archived = {
                r[0] for r in db.execute(
                    "SELECT conversation_id FROM conversations_fts WHERE archived = 1"
                )
            }
        except sqlite3.OperationalError:
            pass
        children = set()
        try:
            children = {
                r[0] for r in db.execute("SELECT conversation_id FROM conversation_parents")
            }
        except sqlite3.OperationalError:
            pass
        rows = db.execute(
            """
            SELECT conversation_id AS id,
                   title,
                   status,
                   not_fully_idle,
                   workspace_uris,
                   last_modified_time,
                   last_user_input_time,
                   step_count
              FROM conversation_summaries
             WHERE (parent_conversation_id IS NULL OR parent_conversation_id = '')
               AND COALESCE(nesting_depth, 0) = 0
               AND COALESCE(killed, 0) = 0
               AND title IS NOT NULL
               AND trim(title) <> ''
             ORDER BY last_modified_time DESC, conversation_id DESC
            """
        ).fetchall()
    out = []
    for row in rows:
        cid = row["id"]
        if cid in archived or cid in children:
            continue
        paths = _antigravity_workspace_paths(row["workspace_uris"])
        if not all_projects and cwd not in paths:
            continue
        ep = epoch_of(row["last_modified_time"])
        out.append({
            "id": cid,
            "title": row["title"].strip(),
            "status": _antigravity_status(row["status"], row["not_fully_idle"]),
            "raw_status": row["status"],
            "not_fully_idle": bool(row["not_fully_idle"]),
            "workspace_uris": row["workspace_uris"],
            "workspaces": paths,
            "last_modified_time": row["last_modified_time"],
            "last_modified_ms": int(ep * 1000) if ep is not None else 0,
            "last_user_input_time": row["last_user_input_time"],
            "step_count": row["step_count"],
        })
    return out


def resolve_antigravity_target(positional, cwd, *, all_projects=False):
    """Resolve one exact Antigravity title, or an exact/unique conversation-id prefix."""
    sessions = list_antigravity_sessions(cwd, all_projects=all_projects)
    by_title = [s for s in sessions if s["title"] == positional]
    if len(by_title) == 1:
        return by_title[0]
    if len(by_title) > 1:
        sys.stderr.write(
            f"Ambiguous Antigravity conversation title {positional!r} ({len(by_title)} matches). "
            "Pass a conversation id:\n"
        )
        for s in by_title:
            sys.stderr.write(f"  {s['id']}\n")
        sys.exit(1)
    by_id = [s for s in sessions if s["id"].startswith(positional)]
    if len(by_id) == 1:
        return by_id[0]
    if len(by_id) > 1:
        sys.stderr.write(
            f"Antigravity conversation-id prefix {positional!r} matches {len(by_id)} conversations:\n"
        )
        for s in by_id:
            sys.stderr.write(f"  {s['id']}  {s['title']}\n")
        sys.exit(1)
    if UUID_RE.match(positional or ""):
        _, title = _antigravity_root(positional)
        if title or _antigravity_transcript_path(positional):
            return {"id": positional, "title": title or positional}
    sys.stderr.write(
        f"No Antigravity conversation {positional!r} in {os.path.realpath(cwd)}.\n"
        "Run 'jsonl2md.py list-antigravity-sessions' to see exact titles.\n"
    )
    sys.exit(1)


def antigravity_user_speech(content):
    """Extract Derek's spoken request from an Antigravity USER_INPUT step."""
    if not isinstance(content, str) or not content.strip():
        return ""
    match = AGY_USER_REQUEST_RE.search(content)
    text = match.group(1) if match else AGY_WRAPPER_RE.sub("", content)
    text = SYSTEM_REMINDER_RE.sub("", text).strip()
    if not text or text.startswith(INJECTED) or AGY_SYNTHETIC_APPROVAL_RE.match(text):
        return ""
    words, reply = antigravity_request(content, text)
    return reply or words


def _indexed_antigravity_reply(conv_id):
    """The app's local FTS fallback lacks selections. Prefer intact indexed dialogue."""
    index = os.environ.get("TRANSCRIPT_INDEX_DB", os.path.expanduser("~/.local/share/transcript-index/index.db"))
    try:
        with _sqlite_readonly(index) as db:
            key = "antigravity:" + conv_id
            if db.execute("SELECT 1 FROM turns WHERE session_key=? AND reply IS NOT NULL LIMIT 1",
                          (key,)).fetchone():
                return [(role, body) for role, body in db.execute(
                    "SELECT role, COALESCE(reply, text) FROM turns WHERE session_key=? "
                    "AND role IN ('user','assistant') ORDER BY seq", (key,))]
    except (OSError, sqlite3.Error):
        pass
    return []


def antigravity_dialogue(conv_id, path=None, *, allow_icloud=False):
    """Every visible human/agent turn from an Antigravity transcript, in order.

    When the raw JSONL is offloaded (dataless) or absent and allow_icloud is False,
    use locally indexed dialogue with quotes, then conversations_fts. Neither
    fallback downloads anything from iCloud.
    """
    path = path or _antigravity_transcript_path(conv_id)
    if not path or not os.path.exists(path) or (is_dataless(path) and not allow_icloud):
        indexed = _indexed_antigravity_reply(conv_id)
        if indexed:
            return indexed
        fts_turns = antigravity_fts_dialogue(conv_id)
        if fts_turns:
            if path and is_dataless(path):
                sys.stderr.write(
                    f"[antigravity] {conv_id}: raw JSONL is offloaded in iCloud; "
                    "served from local conversations_fts (pass --allow-icloud for full turn order).\n"
                )
            return fts_turns
        if path and is_dataless(path):
            # Trigger the consistent TranscriptError message.
            _read_text_safe(path, allow_icloud=False)
        return []
    raw_text = _read_text_safe(path, allow_icloud=allow_icloud)
    turns = []
    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        kind = rec.get("type")
        if kind == "USER_INPUT":
            text = antigravity_user_speech(rec.get("content") or "")
            if text:
                turns.append(("user", text))
        elif kind == "PLANNER_RESPONSE":
            text = (rec.get("content") or "").strip()
            if text:
                turns.append(("assistant", text))
    return turns


def antigravity_prompts(session):
    """Every human turn in one Antigravity conversation, oldest first (local only)."""
    path = _antigravity_transcript_path(session["id"], allow_dataless=False)
    if not path:
        return []
    out = []
    try:
        fh = open(path, "r", errors="replace")
    except OSError:
        return []
    with fh:
        for line_no, raw in enumerate(fh, 1):
            if '"USER_INPUT"' not in raw:
                continue
            try:
                rec = json.loads(raw)
            except ValueError:
                continue
            if rec.get("type") != "USER_INPUT":
                continue
            said = antigravity_user_speech(rec.get("content") or "")
            if not said:
                continue
            out.append({
                "when": rec.get("created_at"),
                "session": session.get("title") or session["id"],
                "runtime": "antigravity",
                "path": path,
                "line": line_no,
                "uuid": f"step-{rec.get('step_index', line_no)}",
                "text": said,
            })
    return out


def cmd_list_antigravity_sessions(args):
    rows = list_antigravity_sessions(args.cwd, all_projects=getattr(args, "all_projects", False))
    width = max((len(s["title"]) for s in rows), default=0)
    for s in rows:
        print(f'{s["title"]:<{width}}  {s["id"]}  {s["status"]}')


def cmd_export_antigravity_session(args):
    all_projects = getattr(args, "all_projects", False)
    if args.all:
        targets = list_antigravity_sessions(args.cwd, all_projects=all_projects)
    elif args.title:
        targets = [resolve_antigravity_target(args.title, args.cwd, all_projects=all_projects)]
    else:
        print("export-antigravity-session: provide a title or --all", file=sys.stderr)
        sys.exit(2)
    to_stdout = _export_to_stdout(args)
    out_dir = args.out or "."
    if not to_stdout:
        os.makedirs(out_dir, exist_ok=True)
    allow_icloud = getattr(args, "allow_icloud", False)
    for conv in targets:
        try:
            turns = antigravity_dialogue(conv["id"], allow_icloud=allow_icloud)
        except TranscriptError as exc:
            print(exc, file=sys.stderr)
            continue
        if not turns:
            print(
                f"No user/assistant dialogue for {conv['title']!r} ({conv['id']}).",
                file=sys.stderr,
            )
            continue
        if args.tail:
            turns = turns[-args.tail:]
        md = render_blocks(turns, args.compact)
        if to_stdout:
            sys.stdout.write(md)
            continue
        md_path = os.path.join(out_dir, safe_name(conv["title"]) + ".md")
        with open(md_path, "w") as f:
            f.write(md)
        print(md_path)


# --- OpenCode sessions -------------------------------------------------------
#
# OpenCode stores sessions in `session_v2`, messages in `session_message`
# (`type` in user/assistant/synthetic/system/idle), and assistant content parts
# in `session_part` (`type` in text/reasoning/tool). User prose lives in
# `session_message.data.text` (or non-synthetic text parts); visible assistant
# prose lives in non-synthetic `session_part` rows with `type == 'text'`.

SYSTEM_UPDATE_RE = re.compile(r"<system-update>.*?</system-update>", re.S)
OPENCODE_ID_RE = re.compile(r"^ses_[A-Za-z0-9]+$")


def _opencode_status(time_busy, time_idle):
    if time_busy and (not time_idle or time_busy > time_idle):
        return "working"
    return "idle"


def _ms_to_iso_utc(ms):
    if not ms:
        return None
    try:
        return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%S.%f"
        )[:-3] + "Z"
    except (OSError, OverflowError, ValueError, TypeError):
        return None


def opencode_user_speech(text):
    """Strip synthetic system tags and relay envelopes from an OpenCode user turn."""
    if not isinstance(text, str):
        return ""
    text = SYSTEM_UPDATE_RE.sub("", text)
    text = SYSTEM_REMINDER_RE.sub("", text).strip()
    if not text or text.startswith(INJECTED):
        return ""
    return text


def list_opencode_sessions(target_cwd, *, all_projects=False):
    """Titled, non-archived, top-level OpenCode sessions for target_cwd."""
    cwd = os.path.realpath(os.path.expanduser(target_cwd))
    with _sqlite_readonly(OPENCODE_DB) as db:
        rows = db.execute(
            """
            SELECT id, parent_id, directory, title, time_created, time_updated,
                   time_busy, time_idle, time_archived, idle_outcome
              FROM session_v2
             WHERE (parent_id IS NULL OR parent_id = '')
               AND time_archived IS NULL
               AND title IS NOT NULL
               AND trim(title) <> ''
             ORDER BY time_updated DESC, id DESC
            """
        ).fetchall()
    out = []
    for row in rows:
        directory = row["directory"] or ""
        if not all_projects and os.path.realpath(os.path.expanduser(directory)) != cwd:
            continue
        out.append({
            "id": row["id"],
            "title": row["title"].strip(),
            "directory": directory,
            "status": _opencode_status(row["time_busy"], row["time_idle"]),
            "time_created": row["time_created"],
            "time_updated": row["time_updated"],
            "time_busy": row["time_busy"],
            "time_idle": row["time_idle"],
            "idle_outcome": row["idle_outcome"],
        })
    return out


def _opencode_session_by_id(session_id):
    """Look up any OpenCode session row directly by exact `ses_...` id."""
    try:
        with _sqlite_readonly(OPENCODE_DB) as db:
            row = db.execute(
                "SELECT id, title, directory, time_created, time_updated, time_busy, time_idle "
                "FROM session_v2 WHERE id = ?",
                (session_id,),
            ).fetchone()
    except (OSError, sqlite3.Error):
        return None
    if not row:
        return None
    return {
        "id": row["id"],
        "title": (row["title"] or "").strip() or row["id"],
        "directory": row["directory"] or "",
        "status": _opencode_status(row["time_busy"], row["time_idle"]),
        "time_created": row["time_created"],
        "time_updated": row["time_updated"],
    }


def resolve_opencode_target(positional, cwd, *, all_projects=False):
    """Resolve one exact OpenCode title, or an exact/unique session-id prefix."""
    sessions = list_opencode_sessions(cwd, all_projects=all_projects)
    by_title = [s for s in sessions if s["title"] == positional]
    if len(by_title) == 1:
        return by_title[0]
    if len(by_title) > 1:
        sys.stderr.write(
            f"Ambiguous OpenCode session title {positional!r} ({len(by_title)} matches). "
            "Pass a session id:\n"
        )
        for s in by_title:
            sys.stderr.write(f"  {s['id']}\n")
        sys.exit(1)
    by_id = [s for s in sessions if s["id"].startswith(positional)]
    if len(by_id) == 1:
        return by_id[0]
    if len(by_id) > 1:
        sys.stderr.write(
            f"OpenCode session-id prefix {positional!r} matches {len(by_id)} sessions:\n"
        )
        for s in by_id:
            sys.stderr.write(f"  {s['id']}  {s['title']}\n")
        sys.exit(1)
    if OPENCODE_ID_RE.match(positional or ""):
        direct = _opencode_session_by_id(positional)
        if direct:
            return direct
    sys.stderr.write(
        f"No OpenCode session {positional!r} in {os.path.realpath(cwd)}.\n"
        "Run 'jsonl2md.py list-opencode-sessions' to see exact titles.\n"
    )
    sys.exit(1)


def opencode_dialogue(session_id):
    """Every visible human/agent turn from an OpenCode session, in sequence order."""
    with _sqlite_readonly(OPENCODE_DB) as db:
        messages = db.execute(
            """
            SELECT id, type, seq, time_created, data
              FROM session_message
             WHERE session_id = ?
               AND type IN ('user', 'assistant')
             ORDER BY seq ASC, time_created ASC, id ASC
            """,
            (session_id,),
        ).fetchall()
        part_rows = db.execute(
            """
            SELECT message_id, ordinal, data
              FROM session_part
             WHERE session_id = ?
               AND type = 'text'
             ORDER BY message_id, ordinal ASC
            """,
            (session_id,),
        ).fetchall()
    parts_by_msg = {}
    for row in part_rows:
        try:
            pdata = json.loads(row["data"])
        except ValueError:
            continue
        if not isinstance(pdata, dict) or pdata.get("synthetic") or pdata.get("ignored"):
            continue
        txt = pdata.get("text")
        if isinstance(txt, str) and txt.strip():
            parts_by_msg.setdefault(row["message_id"], []).append(txt)

    turns = []
    for msg in messages:
        try:
            mdata = json.loads(msg["data"])
        except ValueError:
            mdata = {}
        if not isinstance(mdata, dict):
            mdata = {}
        part_text = "\n\n".join(parts_by_msg.get(msg["id"], []))
        if msg["type"] == "user":
            if mdata.get("synthetic"):
                continue
            raw = mdata.get("text") if isinstance(mdata.get("text"), str) else ""
            text = opencode_user_speech(raw or part_text)
            if text:
                turns.append(("user", text))
        elif msg["type"] == "assistant":
            raw = part_text or (mdata.get("text") if isinstance(mdata.get("text"), str) else "")
            text = SYSTEM_UPDATE_RE.sub("", SYSTEM_REMINDER_RE.sub("", raw)).strip()
            if text:
                turns.append(("assistant", text))
    return turns


def opencode_prompts(session):
    """Every human turn in one OpenCode session, oldest first."""
    try:
        with _sqlite_readonly(OPENCODE_DB) as db:
            rows = db.execute(
                """
                SELECT id, seq, time_created, data
                  FROM session_message
                 WHERE session_id = ?
                   AND type = 'user'
                 ORDER BY seq ASC, time_created ASC, id ASC
                """,
                (session["id"],),
            ).fetchall()
            part_rows = db.execute(
                """
                SELECT p.message_id, p.data
                  FROM session_part p
                  JOIN session_message m ON m.id = p.message_id
                 WHERE p.session_id = ?
                   AND m.type = 'user'
                   AND p.type = 'text'
                 ORDER BY p.message_id, p.ordinal ASC
                """,
                (session["id"],),
            ).fetchall()
    except (OSError, sqlite3.Error):
        return []
    parts_by_msg = {}
    for row in part_rows:
        try:
            pdata = json.loads(row["data"])
        except ValueError:
            continue
        if isinstance(pdata, dict) and not pdata.get("synthetic") and not pdata.get("ignored"):
            txt = pdata.get("text")
            if isinstance(txt, str) and txt.strip():
                parts_by_msg.setdefault(row["message_id"], []).append(txt)
    out = []
    for row in rows:
        try:
            mdata = json.loads(row["data"])
        except ValueError:
            mdata = {}
        if not isinstance(mdata, dict) or mdata.get("synthetic"):
            continue
        raw = mdata.get("text") if isinstance(mdata.get("text"), str) else ""
        said = opencode_user_speech(raw or "\n\n".join(parts_by_msg.get(row["id"], [])))
        if not said:
            continue
        out.append({
            "when": _ms_to_iso_utc(row["time_created"]),
            "session": session.get("title") or session["id"],
            "runtime": "opencode",
            "path": OPENCODE_DB,
            "line": row["seq"],
            "uuid": row["id"],
            "text": said,
        })
    return out


def cmd_list_opencode_sessions(args):
    rows = list_opencode_sessions(args.cwd, all_projects=getattr(args, "all_projects", False))
    width = max((len(s["title"]) for s in rows), default=0)
    for s in rows:
        print(f'{s["title"]:<{width}}  {s["id"]}  {s["status"]}')


def cmd_export_opencode_session(args):
    all_projects = getattr(args, "all_projects", False)
    if args.all:
        targets = list_opencode_sessions(args.cwd, all_projects=all_projects)
    elif args.title:
        targets = [resolve_opencode_target(args.title, args.cwd, all_projects=all_projects)]
    else:
        print("export-opencode-session: provide a title or --all", file=sys.stderr)
        sys.exit(2)
    to_stdout = _export_to_stdout(args)
    out_dir = args.out or "."
    if not to_stdout:
        os.makedirs(out_dir, exist_ok=True)
    for sess in targets:
        turns = opencode_dialogue(sess["id"])
        if not turns:
            print(
                f"No user/assistant dialogue for {sess['title']!r} ({sess['id']}).",
                file=sys.stderr,
            )
            continue
        if args.tail:
            turns = turns[-args.tail:]
        md = render_blocks(turns, args.compact)
        if to_stdout:
            sys.stdout.write(md)
            continue
        md_path = os.path.join(out_dir, safe_name(sess["title"]) + ".md")
        with open(md_path, "w") as f:
            f.write(md)
        print(md_path)


def resolve_any_target(positional, cwd, kind=None):
    """Resolve one title or id across all four runtimes.

    Returns {"kind": "claude"|"codex"|"opencode"|"antigravity", "id": ..., "label": ...}.
    The four rosters are separate namespaces that can share titles, so a title
    present in more than one runtime fails loud rather than guessing.
    """
    codex_hit = None
    if kind in (None, "codex"):
        try:
            codex_sessions = list_codex_sessions(cwd)
            matches = [s for s in codex_sessions if s["title"] == positional]
            if len(matches) == 1:
                codex_hit = {"kind": "codex", "id": matches[0]["id"], "label": positional}
            elif len(matches) > 1:
                sys.stderr.write(
                    f"Ambiguous Codex task title {positional!r} ({len(matches)} matches). "
                    "Pass a thread id:\n"
                )
                for s in matches:
                    sys.stderr.write(f"  {s['id']}\n")
                sys.exit(1)
            elif UUID_RE.match(positional or ""):
                by_id = [s for s in codex_sessions if s["id"] == positional]
                if by_id:
                    codex_hit = {"kind": "codex", "id": positional, "label": by_id[0]["title"]}
        except FileNotFoundError:
            codex_hit = None
    if kind == "codex":
        if codex_hit:
            return codex_hit
        sys.stderr.write(f"No user-titled Codex task {positional!r} in {os.path.realpath(cwd)}.\n")
        sys.stderr.write("Run 'jsonl2md.py list-codex-sessions' to see exact titles.\n")
        sys.exit(1)

    claude_hit = None
    if kind in (None, "claude"):
        sessions = list_sessions(cwd)
        by_title = [s for s in sessions
                    if s.get("title") == positional and s.get("cliSessionId")]
        if len(by_title) == 1:
            claude_hit = {"kind": "claude", "id": by_title[0]["cliSessionId"],
                          "label": by_title[0].get("title")}
        elif len(by_title) > 1:
            sys.stderr.write(
                f"Ambiguous title {positional!r} ({len(by_title)} matches). "
                "Pass a cliSessionId:\n"
            )
            for s in by_title:
                sys.stderr.write(
                    f"  {s['cliSessionId']}  lastActivityAt={s.get('lastActivityAt')}\n"
                )
            sys.exit(1)
        elif UUID_RE.match(positional or "") and os.path.exists(jsonl_path_for(positional, cwd)):
            claude_hit = {"kind": "claude", "id": positional, "label": positional}
    if kind == "claude":
        if claude_hit:
            return claude_hit
        sys.stderr.write(f"No Claude session {positional!r} in {os.path.realpath(cwd)}.\n")
        sys.stderr.write("Run 'jsonl2md.py list-sessions' to see exact titles.\n")
        sys.exit(1)

    opencode_hit = None
    if kind in (None, "opencode"):
        try:
            oc_sessions = list_opencode_sessions(cwd)
            matches = [s for s in oc_sessions if s["title"] == positional]
            if len(matches) == 1:
                opencode_hit = {"kind": "opencode", "id": matches[0]["id"], "label": matches[0]["title"]}
            elif len(matches) > 1:
                sys.stderr.write(
                    f"Ambiguous OpenCode session title {positional!r} ({len(matches)} matches). "
                    "Pass a session id:\n"
                )
                for s in matches:
                    sys.stderr.write(f"  {s['id']}\n")
                sys.exit(1)
            else:
                by_id = [s for s in oc_sessions if s["id"] == positional]
                if by_id:
                    opencode_hit = {"kind": "opencode", "id": by_id[0]["id"], "label": by_id[0]["title"]}
                elif OPENCODE_ID_RE.match(positional or ""):
                    direct = _opencode_session_by_id(positional)
                    if direct:
                        opencode_hit = {"kind": "opencode", "id": direct["id"], "label": direct["title"]}
        except (FileNotFoundError, sqlite3.Error):
            opencode_hit = None
    if kind == "opencode":
        if opencode_hit:
            return opencode_hit
        sys.stderr.write(f"No OpenCode session {positional!r} in {os.path.realpath(cwd)}.\n")
        sys.stderr.write("Run 'jsonl2md.py list-opencode-sessions' to see exact titles.\n")
        sys.exit(1)

    antigravity_hit = None
    if kind in (None, "antigravity"):
        try:
            agy_sessions = list_antigravity_sessions(cwd)
            matches = [s for s in agy_sessions if s["title"] == positional]
            if len(matches) == 1:
                antigravity_hit = {
                    "kind": "antigravity",
                    "id": matches[0]["id"],
                    "label": matches[0]["title"],
                }
            elif len(matches) > 1:
                sys.stderr.write(
                    f"Ambiguous Antigravity conversation title {positional!r} ({len(matches)} matches). "
                    "Pass a conversation id:\n"
                )
                for s in matches:
                    sys.stderr.write(f"  {s['id']}\n")
                sys.exit(1)
            elif UUID_RE.match(positional or ""):
                by_id = [s for s in agy_sessions if s["id"] == positional]
                if by_id:
                    antigravity_hit = {
                        "kind": "antigravity",
                        "id": positional,
                        "label": by_id[0]["title"],
                    }
        except (FileNotFoundError, sqlite3.Error):
            antigravity_hit = None
    if kind == "antigravity":
        if antigravity_hit:
            return antigravity_hit
        sys.stderr.write(f"No Antigravity conversation {positional!r} in {os.path.realpath(cwd)}.\n")
        sys.stderr.write("Run 'jsonl2md.py list-antigravity-sessions' to see exact titles.\n")
        sys.exit(1)

    hits = [h for h in (claude_hit, codex_hit, opencode_hit, antigravity_hit) if h]
    if len(hits) > 1:
        names = ", ".join(h["kind"] for h in hits)
        sys.stderr.write(
            f"{positional!r} matches multiple runtimes ({names}). They are separate\n"
            f"runtimes with separate rosters; say which:\n"
        )
        for h in hits:
            sys.stderr.write(f"  --kind {h['kind']:<11}  {h['id']}\n")
        sys.exit(1)
    if hits:
        return hits[0]
    sys.stderr.write(
        f"No session, task, or conversation named {positional!r} in {os.path.realpath(cwd)}.\n"
        "Run 'jsonl2md.py board' to see all rosters.\n"
    )
    sys.exit(1)


def cmd_list_codex_sessions(args):
    rows = list_codex_sessions(args.cwd)
    width = max((len(s["title"]) for s in rows), default=0)
    for s in rows:
        print(f'{s["title"]:<{width}}  {s["id"]}')


def cmd_export_codex_session(args):
    sessions = list_codex_sessions(args.cwd)
    if args.all:
        targets = sessions
    elif args.title:
        targets = [resolve_codex_target(args.title, args.cwd)]
    else:
        print("export-codex-session: provide a title or --all", file=sys.stderr)
        sys.exit(2)
    to_stdout = _export_to_stdout(args)
    out_dir = args.out or "."
    if not to_stdout:
        os.makedirs(out_dir, exist_ok=True)
    allow_icloud = getattr(args, "allow_icloud", False)
    for task in targets:
        try:
            turns = codex_dialogue(task["id"], task.get("rollout_path"), allow_icloud=allow_icloud)
        except TranscriptError as exc:
            print(exc, file=sys.stderr)
            continue
        if not turns:
            print(
                f"No projected user/assistant dialogue for {task['title']!r} "
                f"({task['id']}; history mode {task['history_mode']}).",
                file=sys.stderr,
            )
            continue
        if args.tail:
            turns = turns[-args.tail:]
        md = render_blocks(turns, args.compact)
        # --tail, --out -, and redirected stdout with omitted --out emit directly to
        # stdout instead of silently dropping <Title>.md into the current directory.
        if to_stdout:
            sys.stdout.write(md)
            continue
        md_path = os.path.join(out_dir, safe_name(task["title"]) + ".md")
        with open(md_path, "w") as f:
            f.write(md)
        print(md_path)


# --- delta / watch: share only what's new since you last shared ---------------
#
# The cursor anchors on the uuid of the last RECORD seen (any record), not the
# last rendered turn, because ~70% of transcript records are tool_use/thinking/
# tool_result plumbing with no text; anchoring on a rendered turn would desync
# the moment a tool call lands between two turns. The cursor only advances on an
# explicit --commit, so it tracks what you actually relayed, not what you merely
# previewed — the human, not the bookmark, stays the switchboard.

CURSOR_ROOT = os.path.expanduser("~/.jsonl2md/cursors")
FIRST_SHARE_WARN = 40  # records; above this, a cursorless delta needs --first-share
UUID_RE = re.compile(r"^[0-9a-fA-F-]{8,}$")


def iter_records_safe(text):
    """Like iter_records, but stop cleanly at a half-written trailing record
    instead of raising — safe to read a transcript being appended to live (its
    final line is often a partially-flushed JSON object)."""
    decoder = json.JSONDecoder()
    i, n = 0, len(text)
    while i < n:
        while i < n and text[i].isspace():
            i += 1
        if i >= n:
            break
        try:
            obj, end = decoder.raw_decode(text, i)
        except ValueError:
            break  # trailing partial record not yet committed; stop here
        yield obj
        i = end


def last_uuid(records):
    """uuid of the last record that carries one — the cursor anchor."""
    u = None
    for obj in records:
        if obj.get("uuid"):
            u = obj["uuid"]
    return u


def split_after_cursor(records, cursor_uuid):
    """Return (tail, found). tail = records strictly after the one whose
    uuid == cursor_uuid. If cursor_uuid is None or absent (compaction / fork /
    /clear minted a new sessionId), found is False and tail is the whole list."""
    records = list(records)
    if cursor_uuid is None:
        return records, False
    for idx, obj in enumerate(records):
        if obj.get("uuid") == cursor_uuid:
            return records[idx + 1:], True
    return records, False


def render_tail(records, k, compact=0):
    """Render only the last k user+assistant exchanges (2k text turns). Slices
    the list of turns, not the rendered string, so a turn whose own text
    contains the '# User' delimiter can't split wrong."""
    turns = turns_of(records)
    if k and k > 0:
        turns = turns[-2 * k:]
    return render_blocks(turns, compact)


def cursor_path(cli_id):
    return os.path.join(CURSOR_ROOT, f"{cli_id}.json")


def read_cursor(cli_id):
    try:
        with open(cursor_path(cli_id)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def write_cursor(cli_id, uuid, count):
    os.makedirs(CURSOR_ROOT, exist_ok=True)
    tmp = cursor_path(cli_id) + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"uuid": uuid, "count": count}, f)
    os.replace(tmp, cursor_path(cli_id))


def clear_cursor(cli_id):
    try:
        os.remove(cursor_path(cli_id))
    except OSError:
        pass


def resolve_target(positional, cwd):
    """Map a positional (exact user title OR a raw cliSessionId) to
    (cli_session_id, label). Title resolution is restricted to user-titled,
    non-archived sessions, exactly like list-sessions; a raw cliSessionId
    bypasses that filter so untitled/archived sessions stay reachable. Fails
    loud on an ambiguous title rather than silently relaying the wrong thread."""
    sessions = list_sessions(cwd)
    by_title = [s for s in sessions if s.get("title") == positional and s.get("cliSessionId")]
    if len(by_title) == 1:
        return by_title[0]["cliSessionId"], by_title[0].get("title")
    if len(by_title) > 1:
        sys.stderr.write(f"Ambiguous title {positional!r} ({len(by_title)} matches). Pass a cliSessionId:\n")
        for s in by_title:
            sys.stderr.write(f"  {s['cliSessionId']}  lastActivityAt={s.get('lastActivityAt')}\n")
        sys.exit(1)
    if UUID_RE.match(positional) and os.path.exists(jsonl_path_for(positional, cwd)):
        return positional, positional
    sys.stderr.write(f"No user-titled session {positional!r} in {cwd}, and not a known cliSessionId.\n")
    sys.stderr.write("Run 'jsonl2md.py list-sessions' to see titles, or pass a cliSessionId.\n")
    sys.exit(1)


def _read_vscode_item(db_path, key):
    """Read one ItemTable value from a VSCode state.vscdb as parsed JSON. Opened
    read-only so it's safe to read while VSCode holds the DB open (WAL readers
    don't block writers). Returns None on any error or missing key."""
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1.0)
    except sqlite3.Error:
        return None
    try:
        row = con.execute("SELECT value FROM ItemTable WHERE key=?", (key,)).fetchone()
    except sqlite3.Error:
        return None
    finally:
        con.close()
    try:
        return json.loads(row[0]) if row else None
    except (ValueError, TypeError):
        return None


def _iter_open_panel_titles(node):
    """Walk the serialized editor layout (memento/workbench.parts.editor),
    yielding (cliSessionId, tabTitle) for every open Claude webview panel. The
    session id lives in the webview's own persisted state ({"sessionID": ...});
    the tab title is exactly what you renamed the session to, updated the moment
    you rename it — so this is the freshest name for a currently-open session."""
    if isinstance(node, dict):
        if node.get("type") == "leaf":
            for e in node.get("data", {}).get("editors", []) or []:
                try:
                    v = json.loads(e.get("value", ""))
                except (ValueError, TypeError):
                    continue
                if v.get("viewType") != "mainThreadWebview-claudeVSCodePanel":
                    continue
                try:
                    sid = json.loads(v.get("state", "")).get("sessionID")
                except (ValueError, TypeError, AttributeError):
                    sid = None
                if sid and v.get("title"):
                    yield sid, v["title"]
        for v in node.values():
            yield from _iter_open_panel_titles(v)
    elif isinstance(node, list):
        for v in node:
            yield from _iter_open_panel_titles(v)


def vscode_session_names():
    """Read the VSCode extension's own state (every workspace's state.vscdb) and
    return (open_titles, cached_labels), each mapping cliSessionId -> name:

      open_titles   currently-open Claude tabs, keyed by session id from the
                    webview state; the title is your live rename. Small set.
      cached_labels the sessions-sidebar model cache's `label` for every session
                    it remembers — the durable name, used only as a fallback
                    (it can't be told apart from an auto-generated summary, so it
                    never drives which sessions get listed).

    An open tab's title always wins over its cached label."""
    open_titles, cached_labels = {}, {}
    for db in glob.glob(os.path.join(VSCODE_WS_STORAGE, "*", "state.vscdb")):
        cache = _read_vscode_item(db, "agentSessions.model.cache")
        if isinstance(cache, list):
            for e in cache:
                if not isinstance(e, dict):
                    continue
                res, lab = e.get("resource", ""), e.get("label")
                if res.startswith("claude-code:/") and lab:
                    cached_labels.setdefault(res.split("/", 1)[1], lab)
        for sid, title in _iter_open_panel_titles(
                _read_vscode_item(db, "memento/workbench.parts.editor")):
            open_titles[sid] = title
    return open_titles, cached_labels


def peer_addresses():
    """`{sessionId: {"name", "socket", "pid"}}` for every session listening on the
    NATIVE peer channel right now.

    `~/.claude/sessions/<pid>.json` is Claude Code's own registry and it carries the
    same `sessionId` this tool addresses sessions by, so it is the join between the
    two namespaces: the relay knows a session as a title and a uuid, `SendMessage`
    knows it as `name`, and this is where those meet.

    A session is reachable when it has registered a `messagingSocketPath`, that
    socket is still on disk, and its process is still alive. A registry entry
    without one needs to be opened in a current runtime for live delivery."""
    out = {}
    for p in glob.glob(f"{SESSIONS_ROOT}/*.json"):
        try:
            m = json.load(open(p))
        except Exception:
            continue
        sid, sock, pid = m.get("sessionId"), m.get("messagingSocketPath"), m.get("pid")
        if not (sid and sock and os.path.exists(sock)):
            continue
        try:
            os.kill(pid, 0)
        except OSError:
            continue                      # registry outlived the process
        out[sid] = {"name": m.get("name") or sid[:8], "socket": sock, "pid": pid}
    return out


def list_vscode_sessions(target_cwd):
    """VSCode-extension sessions for target_cwd, titled by the name YOU gave them
    in VSCode so they're addressable interchangeably (e.g. `relay Garbage`).

    Membership is the set of sessions you currently have going — running
    claude-vscode processes (~/.claude/sessions/<pid>.json) plus any open Claude
    tab — never the full sidebar history, so the list stays as curated as the
    desktop titled list. Each is named from the VSCode extension's live state:
    the open-tab rename, else the sidebar label, else a synthesized
    'VSCode Extension - <id8>' if it was never named. Shaped like a desktop
    session so export/delta/watch/send treat it identically; lastActivityAt is
    the transcript mtime. A session id whose transcript isn't under target_cwd
    is dropped (that's the cwd filter)."""
    open_titles, cached_labels = vscode_session_names()
    ids = set(open_titles)
    for p in glob.glob(f"{SESSIONS_ROOT}/*.json"):
        try:
            m = json.load(open(p))
        except Exception:
            continue
        if m.get("entrypoint") == "claude-vscode" and m.get("cwd") == target_cwd and m.get("sessionId"):
            ids.add(m["sessionId"])
    out = []
    for sid in ids:
        try:
            last = int(os.path.getmtime(jsonl_path_for(sid, target_cwd)) * 1000)
        except OSError:
            continue  # no transcript under target_cwd -> not this project's session
        out.append({
            "cliSessionId": sid,
            "cwd": target_cwd,
            "title": open_titles.get(sid) or cached_labels.get(sid) or f"VSCode Extension - {sid[:8]}",
            "titleSource": "vscode",
            "isArchived": False,
            "lastActivityAt": last,
        })
    return out


class TranscriptError(Exception):
    """A transcript that could not be read -- a missing or offloaded file.
    Export and delta let it out, because you named one session, and a silent
    empty transcript would read as 'nothing was said'."""


def session_for(cli_id, cwd):
    """The listed session record for an id, or a bare stand-in for one that is
    not listed (a raw id for an untitled or archived session)."""
    for s in list_sessions(cwd):
        if s.get("cliSessionId") == cli_id:
            return s
    return {"cliSessionId": cli_id, "cwd": cwd, "title": cli_id}


def records_of(session, *, allow_icloud=False):
    """Every read verb wants the same thing from a session: its records."""
    cli_id = session.get("cliSessionId")
    path = session.get("jsonlPath") or jsonl_path_for(cli_id, session["cwd"])
    text = _read_text_safe(path, allow_icloud=allow_icloud)
    return list(iter_records_safe(text))


def _claude_session_by_id(cli_id, cwd):
    """Look up any Claude session (active or archived) by exact cliSessionId."""
    for p in glob.glob(f"{META_ROOT}/*/*/local_*.json"):
        try:
            m = json.load(open(p))
        except Exception:
            continue
        if m.get("cliSessionId") == cli_id:
            if not m.get("title"):
                m["title"] = cli_id
            return m
    direct = jsonl_path_for(cli_id, cwd)
    if os.path.exists(direct):
        return {"cliSessionId": cli_id, "cwd": cwd, "title": cli_id, "jsonlPath": direct}
    for hit in glob.glob(os.path.join(JSONL_ROOT, "*", f"{cli_id}.jsonl")):
        return {"cliSessionId": cli_id, "cwd": cwd, "title": cli_id, "jsonlPath": hit}
    return None


def list_sessions(target_cwd):
    out = []
    for p in glob.glob(f"{META_ROOT}/*/*/local_*.json"):
        try:
            m = json.load(open(p))
        except Exception:
            continue
        if m.get("cwd") != target_cwd:
            continue
        if m.get("isArchived"):
            continue
        if m.get("titleSource") != "user":
            continue
        out.append(m)
    # VSCode-extension sessions have no desktop title record; fold them in so
    # they list and export too, deduped against any desktop entry for the same id.
    seen = {m.get("cliSessionId") for m in out}
    out.extend(s for s in list_vscode_sessions(target_cwd) if s["cliSessionId"] not in seen)
    out.sort(key=lambda m: m.get("lastActivityAt", 0), reverse=True)
    return out


def jsonl_path_for(cli_session_id, cwd):
    return os.path.join(JSONL_ROOT, cwd.replace("/", "-"), f"{cli_session_id}.jsonl")


def safe_name(name):
    return re.sub(r"[/\\:]+", "_", name).strip()


def _claude_app_aes_key():
    pw = subprocess.run(
        ["security", "find-generic-password", "-wa", KEYCHAIN_ACCOUNT, "-s", KEYCHAIN_SERVICE],
        capture_output=True, text=True, check=True,
    ).stdout.strip().encode()
    return hashlib.pbkdf2_hmac("sha1", pw, b"saltysalt", 1003, 16)


def _decrypt_cookie(encrypted, key):
    # Chromium v10/v11 format on macOS: 3-byte version prefix, then AES-128-CBC
    # ciphertext (IV = 16 spaces). Plaintext is 32-byte SHA-256 prefix + value.
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.backends import default_backend
    body = encrypted[3:]
    d = Cipher(algorithms.AES(key), modes.CBC(b" " * 16), backend=default_backend()).decryptor()
    pt = d.update(body) + d.finalize()
    return pt[32:-pt[-1]].decode("utf-8", errors="replace")


def _claude_ai_credentials():
    key = _claude_app_aes_key()
    db = sqlite3.connect(COOKIE_DB)
    rows = db.execute(
        "SELECT name, value, encrypted_value FROM cookies WHERE host_key LIKE '%claude.ai%'"
    ).fetchall()
    cookies = {}
    for name, value, enc in rows:
        cookies[name] = value if value else _decrypt_cookie(enc, key)
    return cookies


def _claude_ai_get(path, cookies):
    org = cookies["lastActiveOrg"]
    cookie_header = "; ".join(f"{k}={v}" for k, v in cookies.items())
    url = f"https://claude.ai/api/organizations/{org}{path}"
    req = Request(url, headers={
        "Cookie": cookie_header,
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://claude.ai/",
        "Origin": "https://claude.ai",
    })
    with urlopen(req, timeout=20) as resp:
        return json.loads(resp.read())


def list_chats(limit):
    return _claude_ai_get(f"/chat_conversations?limit={limit}", _claude_ai_credentials())


def fetch_chat(uuid, cookies=None):
    cookies = cookies or _claude_ai_credentials()
    return _claude_ai_get(
        f"/chat_conversations/{uuid}?tree=True&rendering_mode=messages&render_all_tools=true",
        cookies,
    )


def chat_to_records(chat):
    for m in chat.get("chat_messages", []):
        role = "user" if m.get("sender") == "human" else "assistant"
        text = "\n\n".join(c.get("text", "") for c in m.get("content", []) if c.get("type") == "text")
        yield {"message": {"role": role, "content": text}}


def cmd_list_sessions(args):
    peers = peer_addresses()
    rows = list_sessions(args.cwd)
    width = max((len(s["title"]) for s in rows), default=0)
    for s in rows:
        peer = peers.get(s["cliSessionId"])
        if peer:
            print(f'{s["title"]:<{width}}  → SendMessage to: {peer["name"]}')
        else:
            print(f'{s["title"]:<{width}}  → no live receiver')


# --- recent-prompts: what you said last, and where it is ----------------------
#
# The transcripts are the only record of your side of the work that carries a
# timestamp. Reading the last things you asked for, newest first and across
# every session at once, is how you see what you are actually driving at right
# now -- which is not the same question as what any one session is doing.


def iter_located(text):
    """Like iter_records_safe, but yields (record, line) -- the 1-based line the
    record starts on, so a prompt can be pointed at where it lives on disk."""
    decoder = json.JSONDecoder()
    i, n, line = 0, len(text), 1
    while i < n:
        while i < n and text[i].isspace():
            line += text[i] == "\n"
            i += 1
        if i >= n:
            break
        try:
            obj, end = decoder.raw_decode(text, i)
        except ValueError:
            break  # trailing partial record; a live session is mid-write
        yield obj, line
        line += text.count("\n", i, end)
        i = end


def local_time(ts):
    """Transcript timestamps are UTC; you live in one timezone and remember the
    hour you typed something, so they print local."""
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().strftime(
            "%Y-%m-%d %H:%M:%S %z")
    except (AttributeError, ValueError):
        return ts or "(undated)"


def session_prompts(session):
    """Every human turn in one session, oldest first, each with its timestamp
    and its location. A session whose transcript is gone contributes none."""
    path = jsonl_path_for(session["cliSessionId"], session["cwd"])
    if is_dataless(path):
        return []
    try:
        text = open(path, errors="replace").read()
    except OSError:
        return []
    located = iter_located(text)
    out = []
    pending_qop_norm = None
    for obj, line in located:
        obj = claude_midturn(obj)
        otype = obj.get("type")
        if otype == "queue-operation":
            said = _queue_operation_text(obj)
            if not said:
                continue
            pending_qop_norm = _norm(said)
            out.append({
                "when": obj.get("timestamp"),
                "session": session.get("title"),
                "runtime": "claude",
                "path": path,
                "line": line,
                "uuid": obj.get("uuid") or f"qop-{line}",
                "text": said,
            })
            continue
        if otype != "user":
            if otype == "assistant":
                pending_qop_norm = None
            continue
        role, said = extract_message(obj)
        if role != "user" or not said:
            continue
        if pending_qop_norm is not None and _norm(said) == pending_qop_norm:
            pending_qop_norm = None
            continue
        pending_qop_norm = None
        out.append({
            "when": obj.get("timestamp"),
            "session": session.get("title"),
            "runtime": "claude",
            "path": path,
            "line": line,
            "uuid": obj.get("uuid"),
            "text": said,
        })
    return out


DURATION_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*([smhdw]?)$", re.I)
DURATION_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800, "": 3600}


def parse_duration(text):
    """'90m', '2h', '1d', '3600' -> seconds. A bare number is hours, because the
    window this is asked for is almost always an hour."""
    m = DURATION_RE.match(str(text).strip())
    if not m:
        sys.stderr.write(f"unparseable duration {text!r}; use 30s, 90m, 2h, 1d\n")
        sys.exit(2)
    return float(m.group(1)) * DURATION_UNITS[m.group(2).lower()]


def epoch_of(ts):
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def ago(seconds):
    """Compact age: 44s, 12m, 3h07m, 2d04h."""
    if seconds is None:
        return "-"
    s = int(max(0, seconds))
    if s < 90:
        return f"{s}s"
    if s < 5400:
        return f"{s // 60}m"
    if s < 172800:
        return f"{s // 3600}h{(s % 3600) // 60:02d}m"
    return f"{s // 86400}d{(s % 86400) // 3600:02d}h"


def dropped_by(exclude, cli, *names):
    """True when --exclude names this session, by cliSessionId prefix or by any
    name it answers to. A titled session answers to its title; an untitled one
    answers to its peer address, which is the only name the board ever printed
    for it. Both callers share this so that a session cannot be excluded from
    one view of the fleet and survive in another."""
    drop = set(exclude or [])
    if not drop:
        return False
    if any(n and n in drop for n in names):
        return True
    return bool(cli) and any(d and cli.startswith(d) for d in drop)


def select_sessions(cwd, exclude):
    """Titled sessions in cwd, minus any named in --exclude (exact title or a
    cliSessionId prefix). A routine that reads its own session sees its own
    prompts as the human's, and finds work it has already done -- excluding
    itself is what makes an automated caller honest."""
    return [s for s in list_sessions(cwd)
            if not dropped_by(exclude, s.get("cliSessionId") or "", s.get("title"))]


def _prompts_for_named_session(name, cwd):
    """Collect prompts for one named session across Claude, OpenCode, and Antigravity."""
    target = resolve_any_target(name, cwd)
    kind = target["kind"]
    if kind == "claude":
        sess = session_for(target["id"], cwd)
        return session_prompts(sess)
    if kind == "opencode":
        return opencode_prompts({"id": target["id"], "title": target["label"]})
    if kind == "antigravity":
        return antigravity_prompts({"id": target["id"], "title": target["label"]})
    return []


def cmd_recent_prompts(args):
    prompts = []
    if args.session:
        prompts.extend(_prompts_for_named_session(args.session, args.cwd))
    else:
        sessions = (select_sessions(args.cwd, args.exclude)
                    + untitled_sessions(args.cwd, args.exclude))
        for s in sessions:
            if s.get("cliSessionId"):
                prompts.extend(session_prompts(s))
        try:
            for s in list_opencode_sessions(args.cwd):
                if not dropped_by(args.exclude, s["id"], s["title"]):
                    prompts.extend(opencode_prompts(s))
        except (FileNotFoundError, sqlite3.Error):
            pass
        try:
            for s in list_antigravity_sessions(args.cwd):
                if not dropped_by(args.exclude, s["id"], s["title"]):
                    prompts.extend(antigravity_prompts(s))
        except (FileNotFoundError, sqlite3.Error):
            pass
    if args.since:
        floor = time.time() - parse_duration(args.since)
        prompts = [p for p in prompts if (epoch_of(p["when"]) or 0) >= floor]
    prompts.sort(key=lambda p: (epoch_of(p["when"]) or 0, p["when"] or ""), reverse=True)
    if args.limit > 0:
        prompts = prompts[:args.limit]
    if args.json:
        json.dump(prompts, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 0 if prompts else 1
    if not prompts:
        # exit 1, not 0: --since makes this a question with a no answer, and a
        # caller that gates on "did the human say anything" tests the status.
        sys.stderr.write(
            f"no prompts in {args.cwd}"
            + (f" within {args.since}" if args.since else "") + "\n")
        return 1
    for p in prompts:
        text = p["text"]
        if args.chars and len(text) > args.chars:
            text = text[:args.chars].rstrip() + " ..."
        rt = p.get("runtime")
        tag = f"[{rt}] " if rt and rt != "claude" else ""
        print(f'{local_time(p["when"])}  {tag}{p["session"]}')
        print(f'  {p["path"]}:{p["line"]}  {p["uuid"]}')
        for ln in text.split("\n"):
            print(f"  | {ln}" if ln else "  |")
        print()
    return 0


# --- situation: one board, because the two namespaces don't share a name -------
#
# A session is a title to you, a `name` to SendMessage, and a pid to the process
# table, and those three disagree: "Clearances" answers to `homesodamachine-b0`.
# Joining them by name is the mistake waiting to be made, so this joins them by
# cliSessionId, which all three carry. What comes out is the one view an
# automated helper needs before it does anything: who is here, how to reach
# them, whether they are still moving, what they were last asked, and how long
# ago they stopped.


def _peer_idle_module():
    """peer_idle.py is this file's sibling and owns the WORKING/IDLE/FAILED/GONE
    reading. Imported rather than reimplemented; absent, the board still prints
    with the state column blank."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import peer_idle
        return peer_idle
    except Exception:
        return None


def live_states(cwd):
    """Every live session in cwd by id, with the state peer_idle reads off it."""
    pi = _peer_idle_module()
    states = {}
    if pi:
        for sess in pi.live_sessions(cwd):
            row = pi.state_of(sess, cwd)
            if row.get("sessionId"):
                states[row["sessionId"]] = row
    return states


def untitled_sessions(cwd, exclude=None, states=None, peers=None):
    """Live sessions in cwd that were never titled.

    A session is invisible to list-sessions until it is named. That is the right
    default for listing work and the wrong one for every question about who is
    here: it is still a worker, still reachable, and the human still talks to it
    -- a new session is untitled until it earns a name, so the freshest thing he
    said is the likeliest to live in one. Both callers that ask such a question
    read this, and both run it through the same --exclude: a helper is untitled
    by construction, so an exclusion reaching only titled rows would fail for the
    one caller that depends on it, and the helper would read itself as a peer."""
    states = live_states(cwd) if states is None else states
    peers = peer_addresses() if peers is None else peers
    known = {s.get("cliSessionId") for s in list_sessions(cwd)}
    out = []
    for sid in sorted(set(states) | set(peers)):
        if sid in known:
            continue
        name = ((peers.get(sid) or {}).get("name")
                or (states.get(sid) or {}).get("name"))
        if dropped_by(exclude, sid, name):
            continue
        out.append({"cliSessionId": sid, "cwd": cwd, "titleSource": "process",
                    "title": "(" + (name or sid[:8]) + ")"})
    return out


def situation(cwd, exclude=None):
    states = live_states(cwd)
    peers = peer_addresses()
    now = time.time()
    untitled = untitled_sessions(cwd, exclude, states, peers)
    rows = []
    for s in select_sessions(cwd, exclude) + untitled:
        cli = s.get("cliSessionId")
        if not cli:
            continue
        prompts = session_prompts(s)
        last = prompts[-1] if prompts else None
        st = states.get(cli, {})
        rows.append({
            "title": s.get("title"),
            "cliSessionId": cli,
            "address": (peers.get(cli) or {}).get("name"),
            "state": st.get("state", "-"),
            "idle_for": st.get("idle_for") if st.get("state") not in (None, "working") else None,
            "asked_ago": (now - epoch_of(last["when"])) if last and epoch_of(last["when"]) else None,
            "prompts": len(prompts),
            "last_ask": (last or {}).get("text", ""),
            "tail": st.get("tail", ""),
        })
    rows.sort(key=lambda r: (r["asked_ago"] is None, r["asked_ago"] or 0))
    return rows


def cmd_situation(args):
    rows = situation(args.cwd, args.exclude)
    if args.json:
        json.dump(rows, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 0 if rows else 1
    if not rows:
        sys.stderr.write(f"no titled sessions in {args.cwd}\n")
        return 1
    def address_of(row):
        return row["address"] or "(relay only)"

    tw = max(len(r["title"] or "") for r in rows)
    aw = max(len(address_of(r)) for r in rows)
    print(f'{"SESSION":<{tw}}  {"ADDRESS":<{aw}}  {"STATE":<8} {"STOPPED":>8} {"ASKED":>8}  LAST')
    for r in rows:
        state = {"working": "working", "idle": "STOPPED", "failed": "FAILED",
                 "gone": "GONE", "unknown": "?"}.get(r["state"], "-")
        stopped = ago(r["idle_for"]) if r["idle_for"] is not None else "-"
        gist = " ".join((r["tail"] or r["last_ask"] or "").split())[:70]
        print(f'{r["title"]:<{tw}}  {address_of(r):<{aw}}  '
              f'{state:<8} {stopped:>8} {ago(r["asked_ago"]):>8}  {gist}')
    return 0


def cmd_board(args):
    """Every agent in this project across all four runtimes, its state, and how to reach it.

    `situation` answers "who else is here" for Claude. This answers the first
    question in a four-client tree: what is the whole address space across
    Claude Code, Codex, OpenCode, and Antigravity, whether each session is
    working or idle, and which verb reaches it.
    """
    peers = peer_addresses()
    states = live_states(args.cwd)
    exclude = args.exclude or []
    rows = []

    for s in list_sessions(args.cwd):
        cli = s.get("cliSessionId")
        peer = peers.get(cli) if cli else None
        title = s.get("title") or (cli[:8] if cli else "")
        if not cli or dropped_by(exclude, cli, title, (peer or {}).get("name")):
            continue
        if peer:
            reach = (f'SendMessage to: {peer["name"]}' if caller_has_peer_channel()
                     else f'send "{title}" (live)')
            status = (states.get(cli) or {}).get("state", "idle")
        else:
            reach = "(no live receiver)"
            status = (states.get(cli) or {}).get("state", "-")
        rows.append(("claude", cli, status, title, reach,
                     _ms_stamp(s.get("lastActivityAt"))))

    try:
        for t in list_codex_sessions(args.cwd):
            if dropped_by(exclude, t["id"], t["title"]):
                continue
            reach = (f'send_message_to_thread threadId: {t["id"]}' if caller_is_codex()
                     else "(no live relay route; read: export-codex-session)")
            rows.append(("codex", t["id"], "-", t["title"], reach,
                         _ms_stamp(t.get("recency_at_ms"))))
    except FileNotFoundError:
        sys.stderr.write("[board] no Codex state db found; skipping Codex.\n")

    try:
        oc_sessions = list_opencode_sessions(args.cwd)
    except (FileNotFoundError, sqlite3.Error):
        oc_sessions = []
    if oc_sessions:
        oc_live = bool(opencode_service_url())
        oc_counts = {}
        for s in oc_sessions:
            oc_counts[s["title"]] = oc_counts.get(s["title"], 0) + 1
        for s in oc_sessions:
            if dropped_by(exclude, s["id"], s["title"]):
                continue
            target_ref = s["id"] if oc_counts[s["title"]] > 1 else s["title"]
            reach = f'send "{target_ref}"' if oc_live else "(service stopped; read-only)"
            rows.append(("opencode", s["id"], s["status"], s["title"], reach,
                         _ms_stamp(s.get("time_updated"))))

    try:
        agy_sessions = list_antigravity_sessions(args.cwd)
    except (FileNotFoundError, sqlite3.Error):
        agy_sessions = []
    for s in agy_sessions:
        if dropped_by(exclude, s["id"], s["title"]):
            continue
        agy_reach = (f'your send_message tool, Recipient={s["id"]}' if caller_is_antigravity()
                     else "(no relay route; read: export-antigravity-session)")
        rows.append(("antigravity", s["id"], s["status"], s["title"], agy_reach,
                     _ms_stamp(s.get("last_modified_ms") or s.get("last_modified_time"))))

    if args.json:
        json.dump(
            [{"runtime": r, "id": sid, "status": st, "title": t, "reach": a, "last": w}
             for r, sid, st, t, a, w in rows],
            sys.stdout, indent=2,
        )
        sys.stdout.write("\n")
        return 0 if rows else 1
    if not rows:
        sys.stderr.write(f"nothing titled in {args.cwd}\n")
        return 1
    rw = max([len(r[0]) for r in rows] + [len("RUNTIME")])
    sw = max([len(r[2]) for r in rows] + [len("STATUS")])
    tw = max([len(r[3]) for r in rows] + [len("TITLE")])
    aw = max([len(r[4]) for r in rows] + [len("REACH IT WITH")])
    print(f'{"RUNTIME":<{rw}}  {"STATUS":<{sw}}  {"TITLE":<{tw}}  {"REACH IT WITH":<{aw}}  LAST')
    for runtime, _sid, status, title, reach, when in rows:
        print(f"{runtime:<{rw}}  {status:<{sw}}  {title:<{tw}}  {reach:<{aw}}  {when}")
    return 0


def _ms_stamp(ms):
    """Epoch-ms (Codex `recency_at_ms`, Claude `lastActivityAt`) to a readable stamp.

    Claude metadata has carried `lastActivityAt` as both an int and an ISO string
    across builds, so a non-numeric value is passed through rather than dropped.
    """
    if not ms:
        return ""
    if isinstance(ms, str):
        if not ms.isdigit():
            return ms[:16].replace("T", " ")
        ms = int(ms)
    try:
        return datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


def cmd_list_chats(args):
    for c in list_chats(args.limit):
        print(c.get("name") or "(untitled)")


def cmd_export_session(args):
    sessions = list_sessions(args.cwd)
    if args.all:
        targets = sessions
    elif args.title:
        targets = [s for s in sessions if s["title"] == args.title]
        if not targets:
            # fall back to a raw cliSessionId (full or unique prefix) — how you
            # name a VSCode-extension session without typing its synthesized title
            targets = [s for s in sessions if s.get("cliSessionId", "").startswith(args.title)]
            if len(targets) > 1:
                print(f"{args.title!r} matches {len(targets)} sessions by id prefix; be more specific:", file=sys.stderr)
                for s in targets:
                    print(f"  {s.get('cliSessionId')}  {s['title']}", file=sys.stderr)
                sys.exit(1)
        if not targets and UUID_RE.match(args.title):
            archived_hit = _claude_session_by_id(args.title, args.cwd)
            if archived_hit:
                targets = [archived_hit]
        if not targets:
            print(f"No session titled {args.title!r} (or with that cliSessionId) in {args.cwd}", file=sys.stderr)
            sys.exit(1)
    else:
        print("export-session: provide a title or --all", file=sys.stderr)
        sys.exit(2)
    to_stdout = _export_to_stdout(args)
    out_dir = args.out or "."
    if not to_stdout:
        os.makedirs(out_dir, exist_ok=True)
    allow_icloud = getattr(args, "allow_icloud", False)
    for s in targets:
        cli_id = s.get("cliSessionId")
        if not cli_id:
            print(f"missing cliSessionId in metadata: {s.get('title')!r}", file=sys.stderr)
            continue
        try:
            records = records_of(s, allow_icloud=allow_icloud)
        except TranscriptError as exc:
            print(exc, file=sys.stderr)
            continue
        md = render_md(records, args.compact)
        if to_stdout:
            sys.stdout.write(md)
            continue
        base = safe_name(s["title"])
        md_path = os.path.join(out_dir, base + ".md")
        with open(md_path, "w") as f:
            f.write(md)
        print(md_path)


def cmd_export_chat(args):
    cookies = _claude_ai_credentials()
    chats = list_chats(args.limit)
    if args.all:
        targets = chats
    elif args.name:
        targets = [c for c in chats if (c.get("name") or "") == args.name]
        if not targets:
            print(
                f"No chat named {args.name!r} in the top {args.limit}. "
                f"Try 'jsonl2md.py list-chats --limit N' to widen the search.",
                file=sys.stderr,
            )
            sys.exit(1)
    else:
        print("export-chat: provide a name or --all", file=sys.stderr)
        sys.exit(2)
    to_stdout = _export_to_stdout(args)
    out_dir = args.out or "."
    if not to_stdout:
        os.makedirs(out_dir, exist_ok=True)
    for c in targets:
        chat = fetch_chat(c["uuid"], cookies)
        md = render_md(chat_to_records(chat))
        if to_stdout:
            sys.stdout.write(md)
            continue
        base = safe_name(c.get("name") or c["uuid"])
        md_path = os.path.join(out_dir, base + ".md")
        with open(md_path, "w") as f:
            f.write(md)
        print(md_path)


def cmd_list_chrome_chats(args):
    try:
        rows = list_chrome_chats(site=args.site, limit=args.limit, browser=args.browser)
    except ChromeError as exc:
        print(exc, file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    if not rows:
        return 0
    s_width = max(len(r["site"]) for r in rows)
    t_width = max(len(r["title"]) for r in rows)
    for r in rows:
        print(f'{r["site"]:<{s_width}}  {r["title"]:<{t_width}}  {r["url"]}')
    return 0


def cmd_export_chrome_chat(args):
    try:
        if args.all:
            targets = list_chrome_chats(site=args.site, limit=args.limit, browser=args.browser)
        elif args.target:
            targets = [
                resolve_chrome_target(
                    args.target,
                    site=args.site,
                    limit=args.limit,
                    browser=args.browser,
                )
            ]
        else:
            print("export-chrome-chat: provide a URL, exact title, id prefix, or --all", file=sys.stderr)
            return 2
    except ChromeError as exc:
        print(exc, file=sys.stderr)
        return 1

    to_stdout = _export_to_stdout(args)
    out_dir = args.out or "."
    if not to_stdout:
        os.makedirs(out_dir, exist_ok=True)

    had_error = False
    for item in targets:
        try:
            chat = fetch_chrome_chat(
                item["url"],
                site=item["site"],
                browser=args.browser,
                timeout_s=args.timeout,
            )
        except ChromeError as exc:
            print(exc, file=sys.stderr)
            had_error = True
            continue
        turns = chat["turns"]
        if args.from_turn:
            turns = slice_from_turn(turns, args.from_turn)
        if not turns:
            print(
                f"No user/assistant dialogue found for {item.get('title') or item['url']!r}.",
                file=sys.stderr,
            )
            had_error = True
            continue
        if args.tail:
            turns = turns[-args.tail:]
        md = render_blocks(turns, args.compact)
        if to_stdout:
            sys.stdout.write(md)
            continue
        title = item.get("title") or chat.get("title") or item.get("id") or f"{item['site']}-chat"
        md_path = os.path.join(out_dir, safe_name(title) + ".md")
        with open(md_path, "w") as f:
            f.write(md)
        print(md_path)
    return 1 if had_error else 0


def cmd_render(args):
    if args.path:
        try:
            text = _read_text_safe(args.path, allow_icloud=getattr(args, "allow_icloud", False))
        except TranscriptError as exc:
            sys.stderr.write(f"{exc}\n")
            return 1
    else:
        text = sys.stdin.read()
    sys.stdout.write(render_md(iter_records(text), args.compact))


def cmd_delta(args):
    cli_id, label = resolve_target(args.title, args.cwd)
    try:
        records = records_of(session_for(cli_id, args.cwd), allow_icloud=getattr(args, "allow_icloud", False))
    except TranscriptError as exc:
        sys.stderr.write(f"{exc}\n")
        sys.exit(1)
    total = len(records)
    file_last = last_uuid(records)

    if args.reset:
        clear_cursor(cli_id)

    if args.tail is not None:
        md = render_tail(records, args.tail, args.compact)
        sys.stdout.write(md + ("\n" if md and not md.endswith("\n") else ""))
        sys.stderr.write(f"[tail {args.tail}] {label} — cursor untouched ({cli_id})\n")
        return

    cur = None if args.reset else read_cursor(cli_id)
    cursor_uuid = cur.get("uuid") if cur else None
    tail, found = split_after_cursor(records, cursor_uuid)

    if cursor_uuid is None and not args.reset and total > FIRST_SHARE_WARN and not args.first_share:
        sys.stderr.write(
            f"No cursor for {label} ({cli_id}); a delta now would emit the ENTIRE "
            f"{total}-record transcript.\n"
            f"  --first-share  emit it all and set this as the baseline\n"
            f"  --tail K       just grab the last K exchanges instead\n")
        sys.exit(2)
    if cursor_uuid is not None and not found:
        sys.stderr.write(
            f"Cursor {cursor_uuid} not in {label} (compaction / fork / clear?); "
            f"emitting the whole transcript. Re-run with --reset to rebaseline.\n")

    md = render_md(tail, args.compact)
    if md.strip():
        sys.stdout.write(md + ("\n" if not md.endswith("\n") else ""))
    else:
        sys.stderr.write(f"(no new user/assistant turns since last share; cursor at {cursor_uuid})\n")

    if args.commit:
        write_cursor(cli_id, file_last, total)
        sys.stderr.write(f"[committed] {label} cursor -> {file_last} ({total} records)\n")
    else:
        sys.stderr.write(
            f"[preview] {label} not marked shared. To mark these as relayed: "
            f"jsonl2md.py delta {args.title!r} --commit\n")


def cmd_watch(args):
    cli_id, label = resolve_target(args.title, args.cwd)
    jsonl = jsonl_path_for(cli_id, args.cwd)
    if not os.path.exists(jsonl):
        sys.stderr.write(f"missing transcript: {jsonl}\n")
        sys.exit(1)
    if is_dataless(jsonl):
        sys.stderr.write(f"transcript is offloaded in iCloud (dataless): {jsonl}\n")
        sys.exit(1)

    cur = read_cursor(cli_id)
    cursor_uuid = cur.get("uuid") if cur else None
    if cursor_uuid is None:
        cursor_uuid = last_uuid(list(iter_records_safe(open(jsonl).read())))
        sys.stderr.write(f"[watch] {label}: no cursor; streaming only NEW turns from now. Ctrl-C to stop.\n")
    else:
        sys.stderr.write(f"[watch] {label}: resuming from saved cursor. Ctrl-C to stop.\n")

    last_size = -1
    try:
        while True:
            try:
                size = os.path.getsize(jsonl)
            except OSError:
                size = -1
            if size != last_size:
                last_size = size
                records = list(iter_records_safe(open(jsonl).read()))
                file_last = last_uuid(records)
                tail, found = split_after_cursor(records, cursor_uuid)
                if found and tail:
                    md = render_md(tail)
                    if md.strip():
                        sys.stdout.write(md + ("\n" if not md.endswith("\n") else ""))
                        sys.stdout.flush()
                cursor_uuid = file_last  # advance in-memory only; watch never writes the cursor
            time.sleep(args.interval)
    except KeyboardInterrupt:
        sys.stderr.write(f"\n[watch] {label}: stopped (cursor not committed).\n")


def _label_for_id(any_id, cwd):
    """Best-effort title for a session, task, or conversation id. Never fatal."""
    if not any_id:
        return None
    if OPENCODE_ID_RE.match(any_id):
        sess = _opencode_session_by_id(any_id)
        if sess:
            return sess["title"]
    try:
        for s in list_sessions(cwd):
            if s.get("cliSessionId") == any_id:
                return s.get("title")
    except Exception:
        pass
    try:
        for s in list_codex_sessions(cwd):
            if s.get("id") == any_id:
                return s.get("title")
    except Exception:
        pass
    try:
        _, title = _antigravity_root(any_id)
        if title:
            return title
    except Exception:
        pass
    return None


def caller_has_peer_channel():
    """Claude callers can prefer their native SendMessage tool."""
    return bool(os.environ.get("CLAUDECODE"))


def caller_is_codex():
    """A Codex shell; tool availability is checked by the agent, not this process.

    A Claude process launched under Codex can inherit CODEX_THREAD_ID, so its
    own runtime marker takes precedence. --force-relay covers Codex callers
    whose tool list does not expose native task messaging.
    """
    return bool(os.environ.get("CODEX_THREAD_ID")) and not caller_has_peer_channel()


def caller_is_antigravity():
    """An Antigravity conversation's shell; its own send_message tool reaches Antigravity peers."""
    return (bool(os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
                 or os.environ.get("ANTIGRAVITY_ROOT_CONVERSATION_ID")
                 or os.environ.get("ANTIGRAVITY_AGENT"))
            and not caller_has_peer_channel() and not caller_is_codex())


def _antigravity_env_root():
    """Root conversation id exported by Antigravity for subagents and nested shells."""
    root = os.environ.get("ANTIGRAVITY_ROOT_CONVERSATION_ID", "").strip()
    if root:
        return root
    raw = os.environ.get("ANTIGRAVITY_SOURCE_METADATA", "").strip()
    if raw:
        try:
            meta = json.loads(raw)
            val = meta.get("rootConversationId")
            if isinstance(val, str) and val.strip():
                return val.strip()
        except ValueError:
            pass
    return ""


def _antigravity_root(aid, *, env_root=None):
    """(root_conversation_id, title) walking parent_conversation_id, conversation_parents, and env_root."""
    db_path = os.path.join(_antigravity_app_dir(), "conversation_summaries.db")
    title = None
    current = aid
    seen = set()
    try:
        with _sqlite_readonly(db_path) as db:
            for _ in range(8):
                if not current or current in seen:
                    break
                seen.add(current)
                row = db.execute(
                    "SELECT title, parent_conversation_id FROM conversation_summaries WHERE conversation_id = ?",
                    (current,),
                ).fetchone()
                parent = ""
                if row:
                    if isinstance(row["title"], str) and row["title"].strip():
                        title = row["title"].strip()
                    parent = (row["parent_conversation_id"] or "").strip()
                if not parent:
                    try:
                        prow = db.execute(
                            "SELECT parent_id FROM conversation_parents WHERE conversation_id = ?",
                            (current,),
                        ).fetchone()
                        if prow and prow["parent_id"]:
                            parent = prow["parent_id"].strip()
                    except sqlite3.OperationalError:
                        pass
                if not parent and env_root and env_root not in seen and (current == aid or not title):
                    parent = env_root
                if not parent:
                    break
                current = parent
            if not title and current:
                try:
                    frow = db.execute(
                        "SELECT title FROM conversations_fts WHERE conversation_id = ? AND chunk_index = -1 AND trim(title) <> '' LIMIT 1",
                        (current,),
                    ).fetchone()
                    if frow and frow["title"]:
                        title = frow["title"].strip()
                except sqlite3.OperationalError:
                    pass
    except (OSError, sqlite3.Error):
        if env_root and current == aid:
            current = env_root
        title = None
    return current, (title if isinstance(title, str) and title.strip() else None)


def _antigravity_active_session(cwd):
    """Fallback when inside Antigravity without an explicit conversation id env var.

    Active (`working` / `not_fully_idle`) conversations strictly outrank idle ones so a
    cross-repo active conversation (e.g. Expand running in bomcad while committing in
    another repo) never resolves to an idle conversation from hours earlier.
    """
    try:
        sessions = list_antigravity_sessions(cwd, all_projects=True)
    except (OSError, sqlite3.Error):
        return None
    if not sessions:
        return None
    real_cwd = os.path.realpath(os.path.expanduser(cwd))

    def _cwd_rank(workspaces):
        best = 0
        for ws in workspaces:
            if real_cwd == ws:
                return 2
            if real_cwd.startswith(ws + os.sep) or ws.startswith(real_cwd + os.sep):
                best = max(best, 1)
        return best

    def _activity_epoch(sess):
        ts = (sess.get("last_modified_ms") or 0) / 1000.0
        path = _antigravity_transcript_path(sess["id"], allow_dataless=False)
        if path:
            try:
                ts = max(ts, os.path.getmtime(path))
            except OSError:
                pass
        return ts

    best = max(
        sessions,
        key=lambda s: (
            1 if s.get("status") == "working" else 0,
            _cwd_rank(s.get("workspaces") or ()),
            _activity_epoch(s),
        ),
    )
    return best["id"]


def _antigravity_caller_id(cwd):
    """Best-effort Antigravity conversation id for the current process, or '' outside Antigravity."""
    aid = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    if aid:
        return aid
    env_root = _antigravity_env_root()
    if env_root:
        return env_root
    if any(os.environ.get(k, "").strip() for k in ("ANTIGRAVITY_AGENT", "ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_TRAJECTORY_ID")):
        return _antigravity_active_session(cwd) or ""
    return ""


def _antigravity_model(aid, *, env_root=None):
    """(model, effort) from the newest PLANNER_RESPONSE record in an Antigravity transcript."""
    app_dir = _antigravity_app_dir()
    root_id, _ = _antigravity_root(aid, env_root=env_root)
    candidates = []
    for cid in ([aid] + ([root_id] if root_id and root_id != aid else [])):
        logs = os.path.join(app_dir, "brain", cid, ".system_generated", "logs")
        candidates += [os.path.join(logs, "transcript.jsonl"), os.path.join(logs, "transcript_full.jsonl")]
    raw = None
    for path in candidates:
        if is_dataless(path):
            continue
        try:
            with open(path, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 400_000))
                tail = f.read().decode("utf-8", "replace")
        except OSError:
            continue
        for row in reversed(tail.splitlines()):
            if '"PLANNER_RESPONSE"' not in row or '"model"' not in row:
                continue
            try:
                rec = json.loads(row)
            except ValueError:
                continue
            if rec.get("type") == "PLANNER_RESPONSE" and isinstance(rec.get("model"), str) and rec["model"].strip():
                raw = rec["model"].strip()
                break
        if raw:
            break
    if not raw:
        return None, None
    m = re.match(r"^(.*)-(low|medium|high|xhigh|max)$", raw)
    if m:
        return m.group(1), m.group(2)
    return raw, None


def _title_in_transcript(sid):
    """The title Claude Code writes into the session's own transcript: the only one in a cloud
    container. A title you set outranks the app's, and the latest of each counts."""
    titles = {}
    for path in glob.glob(os.path.expanduser(f"~/.claude/projects/*/{sid}.jsonl")):
        with open(path, encoding="utf-8", errors="replace") as lines:
            for line in lines:
                if '-title"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict) and rec.get("type") in ("custom-title", "ai-title"):
                    titles[rec["type"]] = rec.get("customTitle") or rec.get("aiTitle")
    if titles.get("custom-title"):
        return titles["custom-title"]
    return f'{titles["ai-title"]} (auto-generated)' if titles.get("ai-title") else None


@functools.lru_cache(maxsize=None)
def _desktop_records(cli_id, root):
    """The desktop app's records for one Claude session id.

    Each record is its own file and there are thousands, so a file is parsed only when its
    text holds the id, and whoami's two questions share one pass.
    """
    needle, records = cli_id.encode(), []
    for p in glob.glob(f"{root}/*/*/local_*.json"):
        try:
            with open(p, "rb") as f:
                raw = f.read()
            m = json.loads(raw) if needle in raw else None
        except (OSError, ValueError):
            continue
        if isinstance(m, dict) and m.get("cliSessionId") == cli_id:
            records.append(m)
    return records


def own_session_name(cwd=DEFAULT_CWD):
    """The calling agent's own session, by the title you see for it.

    Claude Code exports CLAUDE_CODE_SESSION_ID to every command it runs, and the desktop
    app's record for that id holds the sidebar title. titleSource "user" marks a title you
    set; any other title is the app's own and comes back marked "(auto-generated)". A
    VSCode-extension session takes its title from the extension's state. Codex exports
    CODEX_THREAD_ID, and the thread's name is the task title. OpenCode's shell tool exports
    OPENCODE_SESSION_ID, and its database holds the title; a subagent's session answers
    with the title of the session that started it. Antigravity exports
    ANTIGRAVITY_CONVERSATION_ID (and ANTIGRAVITY_ROOT_CONVERSATION_ID for subagents), and
    conversation_summaries.db holds its title (walking parent_conversation_id,
    conversation_parents, and ANTIGRAVITY_ROOT_CONVERSATION_ID). A session titled nowhere
    comes back as its id. Outside an agent session the answer is None.
    """
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip()
    tid = os.environ.get("CODEX_THREAD_ID", "").strip()
    oid = os.environ.get("OPENCODE_SESSION_ID", "").strip()
    aid = _antigravity_caller_id(cwd)
    if sid and (caller_has_peer_channel() or (not tid and not aid)):
        for m in _desktop_records(sid, META_ROOT):
            if m.get("title"):
                if m.get("titleSource") == "user":
                    return m["title"]
                return f'{m["title"]} (auto-generated)'
        try:
            for s in list_vscode_sessions(cwd):
                if s.get("cliSessionId") == sid and s.get("title"):
                    return s["title"]
        except Exception:
            pass
        return _title_in_transcript(sid) or sid
    if tid:
        try:
            with _sqlite_readonly(CODEX_STATE_DB) as db:
                row = db.execute("SELECT name FROM threads WHERE id = ?", (tid,)).fetchone()
        except (OSError, sqlite3.Error):
            row = None
        if row and row["name"]:
            return row["name"]
        return tid
    if oid:
        title = None
        try:
            with _sqlite_readonly(OPENCODE_DB) as db:
                current = oid
                for _ in range(8):
                    row = db.execute(
                        "SELECT title, parent_id FROM session_v2 WHERE id = ?", (current,)).fetchone()
                    if not row:
                        break
                    title = row["title"]
                    if not row["parent_id"]:
                        break
                    current = row["parent_id"]
        except (OSError, sqlite3.Error):
            title = None
        return title or oid
    if aid:
        root_id, title = _antigravity_root(aid, env_root=_antigravity_env_root())
        return title or root_id or aid
    return None


def _transcript_model(sid):
    """The model on the last main-thread assistant line of a Claude Code transcript."""
    for path in glob.glob(os.path.join(JSONL_ROOT, "*", f"{sid}.jsonl")):
        if is_dataless(path):
            continue
        try:
            with open(path, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 400_000))
                tail = f.read().decode("utf-8", "replace")
        except OSError:
            continue
        for row in reversed(tail.splitlines()):
            if '"assistant"' not in row:
                continue
            try:
                rec = json.loads(row)
            except ValueError:
                continue
            model = (rec.get("message") or {}).get("model")
            if rec.get("type") == "assistant" and not rec.get("isSidechain") and model and model != "<synthetic>":
                return model
    return None


def _jsonc(text):
    """JSON with comments and trailing commas, as OpenCode's settings file is written."""
    out, i, in_string = [], 0, False
    while i < len(text):
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\":
                out.append(text[i + 1:i + 2])
                i += 1
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
            out.append(ch)
        elif text.startswith("//", i):
            i = text.find("\n", i)
            if i < 0:
                break
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = len(text) if end < 0 else end + 2
            continue
        else:
            out.append(ch)
        i += 1
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", "".join(out)))


def _opencode_settings_effort(provider, model):
    """The effort OpenCode's settings send for a model on every request, over the picker's choice."""
    path = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                        "opencode", "opencode.jsonc")
    try:
        with open(path) as f:
            settings = _jsonc(f.read())
        return settings["providers"][provider]["models"][model]["body"]["output_config"]["effort"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def own_session_model(cwd=DEFAULT_CWD):
    """The calling agent's app, model and effort, read from the session's own record.

    The desktop app's record for CLAUDE_CODE_SESSION_ID names the session's model; a session
    with no such record is read from the last assistant line of its transcript. CLAUDE_EFFORT
    in the caller's environment is the caller's own effort. A Claude Code helper's shell
    carries its lead's session id, so the model named there is the lead's. Codex's thread row
    holds `model` and `reasoning_effort`. OpenCode's session row holds the model id; its effort
    is the one the settings file sends for that model on every request, or else the one the
    run named, which the row holds as `variant`. A part no record holds is left out. Outside
    an agent session the answer is None.
    """
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip()
    tid = os.environ.get("CODEX_THREAD_ID", "").strip()
    oid = os.environ.get("OPENCODE_SESSION_ID", "").strip()
    aid = _antigravity_caller_id(cwd)
    app = model = effort = None
    if sid and (caller_has_peer_channel() or (not tid and not aid)):
        app = "Claude Code"
        for m in _desktop_records(sid, META_ROOT)[:1]:
            model, effort = m.get("model"), m.get("effort")
        model = model or _transcript_model(sid)
        effort = os.environ.get("CLAUDE_EFFORT", "").strip() or effort
    elif tid:
        app = "Codex"
        try:
            with _sqlite_readonly(CODEX_STATE_DB) as db:
                row = db.execute("SELECT model, reasoning_effort FROM threads WHERE id = ?", (tid,)).fetchone()
            if row:
                model, effort = row["model"], row["reasoning_effort"]
        except (OSError, sqlite3.Error):
            pass
    elif oid:
        app = "OpenCode"
        try:
            with _sqlite_readonly(OPENCODE_DB) as db:
                row = db.execute("SELECT model FROM session_v2 WHERE id = ?", (oid,)).fetchone()
            spec = json.loads(row["model"]) if row and row["model"] else {}
            model = spec.get("id")
            effort = _opencode_settings_effort(spec.get("providerID"), model) or (
                spec.get("variant") if spec.get("variant") != "default" else None)
        except (OSError, sqlite3.Error, ValueError, AttributeError):
            pass
    elif aid:
        app = "Antigravity"
        model, effort = _antigravity_model(aid, env_root=_antigravity_env_root())
    if not app:
        return None
    return ", ".join([app] + ([model] if model else []) + ([f"{effort} effort"] if effort else []))


def cmd_whoami(args):
    name = own_session_name(args.cwd)
    if not name:
        sys.stderr.write("No CLAUDE_CODE_SESSION_ID, CODEX_THREAD_ID, OPENCODE_SESSION_ID or "
                         "ANTIGRAVITY_CONVERSATION_ID here: this process is not inside an agent session.\n")
        return 1
    print(name)
    print(f"Model: {own_session_model(args.cwd)}")
    return 0


def _delivery_failed(target, exc):
    status = ("Delivery outcome is unknown; inspect the receiver before retrying."
              if exc.uncertain else "Nothing was queued for later delivery.")
    sys.stderr.write(f"[relay] {target['label']!r}: {exc}\n[relay] {status}\n")
    return 2 if exc.uncertain else 1


def _send_codex(args, target):
    """Native tool redirect, or direct input through the running desktop app."""
    if caller_is_codex() and not args.force_relay:
        native_args = json.dumps({"threadId": target["id"],
                                  "prompt": "From <your task title>: <your message>"})
        sys.stderr.write(
            f"[relay] {target['label']!r} is a Codex task and you are a Codex caller.\n"
            f"[relay] Prefer native task messaging:\n"
            f"[relay]   mcp__codex_app__send_message_to_thread({native_args})\n"
            f"[relay] Confirm the target with list_threads; use its hostId when supplied.\n"
            f"[relay] Include your own task title and threadId if you need an answer.\n"
            f"[relay] Nothing was sent. If that tool is unavailable, re-run with --force-relay.\n"
        )
        return 1
    reply_label = _label_for_id(args.reply_to, args.cwd) if args.reply_to else None
    text = codex_envelope(args.text, args.sender, args.reply_to, reply_label)
    try:
        receipt = send_codex(target["id"], text, CODEX_HOME)
    except DeliveryError as exc:
        return _delivery_failed(target, exc)
    landed = "accepted into the active turn" if receipt["status"] == "steered" else "started a new turn"
    sys.stderr.write(f"[relay] {target['label']!r}: {landed}; agent reading is not confirmed.\n")
    print(json.dumps(receipt))
    return 0


def _send_opencode(args, target):
    """Deliver a message to an OpenCode session through the running background service."""
    reply_label = _label_for_id(args.reply_to, args.cwd) if args.reply_to else None
    text = codex_envelope(args.text, args.sender, args.reply_to, reply_label)
    try:
        receipt = send_opencode(target["id"], text)
    except DeliveryError as exc:
        return _delivery_failed(target, exc)
    delivery = receipt.get("delivery", "steer")
    sys.stderr.write(
        f"[relay] {target['label']!r}: submitted to OpenCode ({delivery}); "
        "agent reading is not confirmed.\n"
    )
    print(json.dumps(receipt))
    return 0


def _send_antigravity(args, target):
    """Relay has no route into Antigravity; Antigravity conversations message each other natively."""
    if caller_is_antigravity():
        sys.stderr.write(
            f"[relay] {target['label']!r} is an Antigravity conversation and so are you.\n"
            f"[relay] Use your own send_message tool: Recipient={target['id']}\n"
            f"[relay] Nothing was sent.\n"
        )
        return 1
    read_cmd = f"jsonl2md.py export-antigravity-session {shlex.quote(target['label'])}"
    return _delivery_failed(
        target,
        DeliveryError(
            "relay has no route into Antigravity conversations; tell the user it cannot be "
            f"reached from another app. Read its transcript with: {read_cmd}"
        ),
    )


def cmd_send(args):
    if not args.text.strip():
        sys.stderr.write("[relay] Message is empty. Nothing was sent.\n")
        return 1
    target = resolve_any_target(args.title, args.cwd, getattr(args, "kind", None))
    if target["kind"] == "codex":
        return _send_codex(args, target)
    if target["kind"] == "opencode":
        return _send_opencode(args, target)
    if target["kind"] == "antigravity":
        return _send_antigravity(args, target)
    cli_id, label = target["id"], target["label"]
    peer = peer_addresses().get(cli_id)
    if peer and not args.force_relay and caller_has_peer_channel():
        sys.stderr.write(
            f"[relay] {label} is reachable through your native peer channel:\n"
            f"[relay]   SendMessage(to: {json.dumps(peer['name'])}, message: \"...\")\n"
            f"[relay] Nothing was sent. If that tool is unavailable, re-run with --force-relay.\n"
        )
        return 1
    if not peer:
        return _delivery_failed(target, DeliveryError(
            "no live Claude peer receiver. Open the session in a current Claude app"))
    reply_label = _label_for_id(args.reply_to, args.cwd) if args.reply_to else None
    text = codex_envelope(args.text, args.sender, args.reply_to, reply_label or args.reply_to)
    try:
        receipt = send_claude(peer, text, args.sender, SESSIONS_ROOT, mode=getattr(args, "from_mode", None) or "bypass")
    except DeliveryError as exc:
        return _delivery_failed(target, exc)
    sys.stderr.write(f"[relay] {label!r}: submitted to the live Claude receiver; "
                     "agent reading is not confirmed.\n")
    print(json.dumps(receipt))
    return 0


EPILOG = """\
examples:
  # Codex desktop tasks: complete visible dialogue, no tools/reasoning/system context
  jsonl2md.py list-codex-sessions
  jsonl2md.py export-codex-session "Manager 2" --out /tmp

  # OpenCode sessions: complete visible dialogue from opencode.db
  jsonl2md.py list-opencode-sessions
  jsonl2md.py export-opencode-session "Fitted clearances" --out /tmp
  jsonl2md.py export-opencode-session "Fitted clearances" --tail 40

  # Antigravity conversations: complete visible dialogue from transcript_full.jsonl
  jsonl2md.py list-antigravity-sessions
  jsonl2md.py export-antigravity-session "Mobile App Modernization Strategy" --out /tmp
  jsonl2md.py export-antigravity-session "Mobile App Modernization Strategy" --tail 40

  # Claude Code sessions (current project on disk)
  jsonl2md.py list-sessions
  jsonl2md.py list-sessions --cwd /path/to/other/project
  jsonl2md.py export-session "Professor - done"
  jsonl2md.py export-session "Professor - done" --out ~/Desktop
  jsonl2md.py export-session --all --out ./exports
  jsonl2md.py export-session "VSCode Extension - 303f72e5"  # a VSCode-ext session
  jsonl2md.py export-session 303f72e5                       # ...or by id prefix

  # The last things YOU asked for, newest first, across every session at once
  jsonl2md.py recent-prompts                  # top 5, in full, with timestamp + location
  jsonl2md.py recent-prompts -n 20 --chars 300
  jsonl2md.py recent-prompts --session "PCB clean"
  jsonl2md.py recent-prompts -n 0 --json      # every prompt, machine-readable

  # Is the human here? Exits 1 when nothing was said in the window, so it gates.
  jsonl2md.py recent-prompts --since 1h -n 0 --exclude "My Own Session" || exit 0

  # Who is here, how to reach them, and whether they are still moving
  jsonl2md.py situation
  jsonl2md.py situation --exclude "My Own Session" --json

  # From inside an agent session: that session's own title and Model: trailer
  jsonl2md.py whoami

  # Hold the rules the automated callers depend on. Prints N/N, exits 1 on failure.
  jsonl2md.py selftest

  # Read every session at once: your turns whole, each agent run cut in the middle
  jsonl2md.py export-session --all --compact --out ./compact
  jsonl2md.py export-session --all --compact 3 --out ./tighter
  jsonl2md.py delta "PCB clean" --tail 40 --compact

  # Claude.ai chats (desktop app sidebar)
  jsonl2md.py list-chats
  jsonl2md.py list-chats --limit 50
  jsonl2md.py export-chat "Go to Market Strategy"
  jsonl2md.py export-chat --all --limit 10 --out ./chat-exports

  # Chrome web chats (Claude.ai, Gemini, ChatGPT via `browse` in a background tab)
  jsonl2md.py list-chrome-chats --site gemini --limit 20
  jsonl2md.py export-chrome-chat "https://gemini.google.com/app/<id>" --out /tmp
  jsonl2md.py export-chrome-chat "https://claude.ai/chat/<uuid>" --tail 6
  jsonl2md.py export-chrome-chat "My Thread Title" --site gemini --from-turn 3 --out -

  # Share only what's new since you last shared (the Salon delta flow)
  jsonl2md.py delta "PCB clean"            # preview new turns; cursor untouched
  jsonl2md.py delta "PCB clean" --commit   # same, and mark them shared
  jsonl2md.py delta "PCB clean" --tail 2   # just the last 2 exchanges
  jsonl2md.py watch "PCB clean"            # stream new turns live as they land

  # Resolve across all four runtimes, then deliver directly to the live receiver.
  # Same-runtime Claude/Codex callers are directed to their native tool when available.
  jsonl2md.py board
  jsonl2md.py send "Condenser" "The dimensions are ready to review." --from "Funnel mold"
  jsonl2md.py send "Condenser" "..." --kind opencode   # disambiguate colliding titles
  jsonl2md.py send "Condenser" "..." --force-relay     # live script transport

  # A return address lets the receiver answer through the same live routes.
  jsonl2md.py send "Build time" "Can you check the fit?" --from "Funnel mold" --reply-to "Funnel mold"

  # Standalone: any Claude Code .jsonl on disk
  jsonl2md.py render path/to/session.jsonl > out.md
  cat session.jsonl | jsonl2md.py render > out.md
"""


# --- selftest ----------------------------------------------------------------

def cmd_selftest(args):
    """Check speech, session exclusion, and message routing without live delivery."""
    cases, failed = [], []

    def check(name, got, want):
        cases.append(name)
        if got != want:
            failed.append(f"{name}\n    want: {want!r}\n    got:  {got!r}")

    # user_speech: what the human typed survives, what was typed for them does not.
    plain = {"message": {"role": "user", "content": "hello"}}
    check("plain prose is speech", user_speech(plain, "hello"), "hello")
    check("tool result is not speech",
          user_speech({"toolUseResult": {}}, "ok"), "")
    check("sidechain is not speech",
          user_speech({"isSidechain": True}, "ok"), "")
    check("task notification is not speech",
          user_speech({}, "<task-notification>done</task-notification>"), "")
    check("peer message is not speech",
          user_speech({}, "Another Claude session sent a message: hi"), "")
    check("system reminder is cut",
          user_speech({}, "keep <system-reminder>drop</system-reminder>"), "keep")
    check("command envelope renders as the typed line",
          user_speech({}, "<command-name>/relay</command-name>"
                          "<command-args>Corbel</command-args>"), "/relay Corbel")

    # The regression: an unexpanded slash command is flagged isMeta and carries
    # no envelope, so the flag alone cannot tell it from an expanded body.
    check("unexpanded slash command is speech",
          user_speech({"isMeta": True}, "/relay"), "/relay")
    check("unexpanded slash command with args is speech",
          user_speech({"isMeta": True}, "/loop 1h /relay"), "/loop 1h /relay")
    check("expanded command body is not speech",
          user_speech({"isMeta": True}, "# /loop\n\nParse the input below"), "")
    check("meta prose is not speech",
          user_speech({"isMeta": True}, "Caveat: the messages below were generated"), "")
    check("a path is not a slash command",
          user_speech({"isMeta": True}, "/Users/derek/Developer/x.py"), "")
    check("a meta tagged envelope is not speech",
          user_speech({"isMeta": True}, "<local-command-stdout>ok</local-command-stdout>"), "")

    # dropped_by: one rule, so a session cannot be excluded from one view and
    # survive in another.
    check("id prefix excludes", dropped_by(["1820de5e"], "1820de5e-c938-4", None), True)
    check("full id excludes",
          dropped_by(["1820de5e-c938-4"], "1820de5e-c938-4", None), True)
    check("title excludes", dropped_by(["Corbel"], "abc123", "Corbel"), True)
    check("address excludes",
          dropped_by(["homesodamachine-35"], "abc123", None, "homesodamachine-35"), True)
    check("unrelated survives", dropped_by(["Thick"], "abc123", "Corbel"), False)
    check("empty exclude drops nothing", dropped_by([], "abc123", "Corbel"), False)
    check("a name is not a prefix of the id",
          dropped_by(["abc"], "abc123", "Corbel"), True)

    # situation(): the untitled fold-in obeys --exclude. The helper is untitled
    # by construction, so this is the only path its own exclusion travels.
    import types, io, tempfile
    saved = (globals()["list_sessions"], globals()["peer_addresses"],
             globals()["_peer_idle_module"], globals()["session_prompts"],
             globals()["list_opencode_sessions"],
             globals()["list_antigravity_sessions"])
    try:
        globals()["list_sessions"] = lambda cwd: []
        globals()["peer_addresses"] = lambda: {"deadbeef-0000": {"name": "helper-35"}}
        globals()["_peer_idle_module"] = lambda: None
        globals()["session_prompts"] = lambda s: []
        globals()["list_opencode_sessions"] = lambda cwd: []
        globals()["list_antigravity_sessions"] = lambda cwd: []
        check("untitled row appears with no exclusion",
              [r["title"] for r in situation("/tmp")], ["(helper-35)"])
        check("untitled row is excluded by id",
              [r["title"] for r in situation("/tmp", ["deadbeef"])], [])
        check("untitled row is excluded by address",
              [r["title"] for r in situation("/tmp", ["helper-35"])], [])
        # recent-prompts asks whether the human is here, so it has to look
        # where he talks. A session is untitled until it earns a name.
        check("untitled sessions are offered to callers",
              [s["title"] for s in untitled_sessions("/tmp")], ["(helper-35)"])
        check("untitled sessions honour --exclude by id",
              untitled_sessions("/tmp", ["deadbeef"]), [])
        check("untitled sessions honour --exclude by address",
              untitled_sessions("/tmp", ["helper-35"]), [])

        globals()["session_prompts"] = lambda s: (
            [{"when": "2026-01-01T00:00:00.000Z", "text": "/relay",
              "session": s.get("title"), "path": "x", "line": 1, "uuid": "u"}]
            if s.get("cliSessionId") == "deadbeef-0000" else [])
        buf, real = io.StringIO(), sys.stdout
        ns = types.SimpleNamespace(cwd="/tmp", exclude=None, session=None,
                                   since=None, limit=5, json=False, chars=200)
        try:
            sys.stdout = buf
            rc = cmd_recent_prompts(ns)
        finally:
            sys.stdout = real
        check("the gate reads an untitled session's prompts", rc, 0)
        check("and reports what was typed there",
              "/relay" in buf.getvalue(), True)
    finally:
        (globals()["list_sessions"], globals()["peer_addresses"],
         globals()["_peer_idle_module"], globals()["session_prompts"],
         globals()["list_opencode_sessions"],
         globals()["list_antigravity_sessions"]) = saved

    # Redirects send nothing. Cross-runtime sends use live receivers.
    from contextlib import redirect_stderr, redirect_stdout
    from unittest.mock import patch
    routing_cases = [
        ("Codex to Codex redirects", {"CODEX_THREAD_ID": "caller"}, "codex", False, 1, 0, 0, 0),
        ("Codex forced live send", {"CODEX_THREAD_ID": "caller"}, "codex", True, 0, 1, 0, 0),
        ("Claude to Codex steers", {"CLAUDECODE": "1"}, "codex", False, 0, 1, 0, 0),
        ("shell to Codex steers", {}, "codex", False, 0, 1, 0, 0),
        ("nested Claude to Codex steers", {"CLAUDECODE": "1", "CODEX_THREAD_ID": "caller"},
         "codex", False, 0, 1, 0, 0),
        ("Codex to Claude sends live", {"CODEX_THREAD_ID": "caller"}, "claude", False, 0, 0, 1, 0),
        ("Claude peer redirects", {"CLAUDECODE": "1"}, "claude", False, 1, 0, 0, 0),
        ("Claude forced live send", {"CLAUDECODE": "1"}, "claude", True, 0, 0, 1, 0),
        ("shell to OpenCode sends live", {}, "opencode", False, 0, 0, 0, 1),
        ("Antigravity live send refused cleanly", {}, "antigravity", False, 1, 0, 0, 0),
        ("Antigravity to Antigravity redirects", {"ANTIGRAVITY_CONVERSATION_ID": "caller"},
         "antigravity", False, 1, 0, 0, 0),
    ]
    for name, runtime_env, kind, force, want_rc, want_codex, want_claude, want_oc in routing_cases:
        target = {"kind": kind, "id": "target-id", "label": "Target"}
        ns = types.SimpleNamespace(title="Target", cwd="/tmp", kind=None,
                                   force_relay=force, text="routing check",
                                   sender="Caller", reply_to=None)
        output = io.StringIO()
        with patch.dict(os.environ, runtime_env, clear=True), \
                patch.dict(globals(), {
                    "resolve_any_target": lambda *a: target,
                    "peer_addresses": lambda: {"target-id": {"name": "Target"}},
                }), \
                patch(__name__ + ".send_codex", return_value={"status": "steered"}) as codex, \
                patch(__name__ + ".send_claude", return_value={"status": "submitted"}) as claude, \
                patch(__name__ + ".send_opencode", return_value={"status": "submitted", "delivery": "steer"}) as oc, \
                redirect_stdout(output), redirect_stderr(output):
            rc = cmd_send(ns)
            check(name + ": result", rc, want_rc)
            check(name + ": Codex count", codex.call_count, want_codex)
            check(name + ": Claude count", claude.call_count, want_claude)
            check(name + ": OpenCode count", oc.call_count, want_oc)
            if want_codex:
                check(name + ": destination", codex.call_args.args[0], "target-id")
            if want_oc:
                check(name + ": OpenCode destination", oc.call_args.args[0], "target-id")
            if kind == "codex" and want_rc == 1:
                check(name + ": native address", '\"threadId\": \"target-id\"' in output.getvalue(), True)
            if kind == "antigravity":
                expect = ("send_message" if runtime_env.get("ANTIGRAVITY_CONVERSATION_ID")
                          else "no route into Antigravity")
                check(name + ": names the route", expect in output.getvalue(), True)

    # Antigravity + OpenCode speech cleaning and synthetic DB/transcript fixtures.
    check("Antigravity extracts USER_REQUEST",
          antigravity_user_speech("<USER_REQUEST>\nFix it.\n</USER_REQUEST>\n<ADDITIONAL_METADATA>now</ADDITIONAL_METADATA>"),
          "Fix it.")
    check("Antigravity strips wrappers without USER_REQUEST",
          antigravity_user_speech("Plain ask<ADDITIONAL_METADATA>x</ADDITIONAL_METADATA>"),
          "Plain ask")
    check("Antigravity drops synthetic approval boilerplate",
          antigravity_user_speech("Comments on artifact URI: file:///tmp/plan.md\n\nThe user has approved this document.\n\n<USER_REQUEST>\n\n</USER_REQUEST>"),
          "")
    check("Antigravity drops bare synthetic approval string",
          antigravity_user_speech("The user has approved this document."),
          "")
    check("Antigravity keeps real comments attached to approval",
          antigravity_user_speech("Comments on artifact URI: file:///tmp/plan.md\n\nThe user has approved this document.\n\nKeep the bold strokes."),
          "Comments on artifact URI: file:///tmp/plan.md\n\nThe user has approved this document.\n\nKeep the bold strokes.")
    check("OpenCode strips system-update",
          opencode_user_speech("Ship it <system-update>internal</system-update>"),
          "Ship it")
    check("OpenCode drops relay envelope",
          opencode_user_speech("Agent message from Peer · sent now\n\nhi"), "")

    with tempfile.TemporaryDirectory(prefix="jsonl2md-self-") as tmpdir:
        proj = os.path.realpath(os.path.join(tmpdir, "proj"))
        os.makedirs(proj)
        # Synthetic Antigravity DB + transcript_full.jsonl
        agy_dir = os.path.join(tmpdir, "agy")
        os.makedirs(agy_dir)
        agy_db = os.path.join(agy_dir, "conversation_summaries.db")
        with contextlib.closing(sqlite3.connect(agy_db)) as db:
            db.execute("""CREATE TABLE conversation_summaries (
                conversation_id text PRIMARY KEY, title text, status text,
                parent_conversation_id text, nesting_depth integer,
                workspace_uris text, last_modified_time text,
                last_user_input_time text, step_count integer,
                not_fully_idle integer, killed integer)""")
            db.execute("CREATE TABLE conversations_fts (conversation_id text, chunk_index integer, archived integer)")
            uri = json.dumps([f"file://{proj}"])
            db.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       ("agy-11111111", "AGY Active", "CASCADE_RUN_STATUS_RUNNING", "", 0, uri,
                        "2026-12-05 01:00:00+00:00", "2026-12-05 00:59:00+00:00", 4, 1, 0))
            db.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       ("agy-22222222", "AGY Sub", "CASCADE_RUN_STATUS_IDLE", "agy-11111111", 1, uri,
                        "2026-12-05 01:00:00+00:00", "2026-12-05 00:59:00+00:00", 2, 0, 0))
            db.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       ("agy-33333333", "AGY Archived", "CASCADE_RUN_STATUS_IDLE", "", 0, uri,
                        "2026-12-05 01:00:00+00:00", "2026-12-05 00:59:00+00:00", 2, 0, 0))
            db.execute("INSERT INTO conversations_fts VALUES ('agy-33333333', -1, 1)")
            db.commit()
        logs = os.path.join(agy_dir, "brain", "agy-11111111", ".system_generated", "logs")
        os.makedirs(logs)
        with open(os.path.join(logs, "transcript_full.jsonl"), "w") as fh:
            for rec in (
                {"type": "USER_INPUT", "step_index": 0, "created_at": "2026-12-05T01:00:00Z",
                 "content": "<USER_REQUEST>\nHello AGY\n</USER_REQUEST><ADDITIONAL_METADATA>t</ADDITIONAL_METADATA>"},
                {"type": "PLANNER_RESPONSE", "step_index": 1, "thinking": "secret", "tool_calls": [{"name": "read_file"}]},
                {"type": "GENERIC", "step_index": 2, "content": "tool result"},
                {"type": "PLANNER_RESPONSE", "step_index": 3, "thinking": "more", "content": "AGY reply"},
            ):
                fh.write(json.dumps(rec) + "\n")

        # Synthetic OpenCode DB
        oc_db = os.path.join(tmpdir, "opencode.db")
        with contextlib.closing(sqlite3.connect(oc_db)) as db:
            db.execute("""CREATE TABLE session_v2 (
                id text PRIMARY KEY, parent_id text, directory text, title text,
                time_created integer, time_updated integer, time_busy integer,
                time_idle integer, time_archived integer, idle_outcome text)""")
            db.execute("""CREATE TABLE session_message (
                id text PRIMARY KEY, session_id text, type text, seq integer,
                time_created integer, data text)""")
            db.execute("""CREATE TABLE session_part (
                message_id text, session_id text, ordinal integer, type text, data text)""")
            db.execute("INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?)",
                       ("ses_abc123", None, proj, "OC Active", 1700000000000, 1700000002000,
                        1700000002000, 1700000001000, None, None))
            db.execute("INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?)",
                       ("ses_child1", "ses_abc123", proj, "OC Child", 1700000000000, 1700000002000,
                        None, None, None, None))
            db.execute("INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?)",
                       ("ses_arch01", None, proj, "OC Archived", 1700000000000, 1700000002000,
                        None, None, 1700000003000, None))
            db.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?)",
                       ("msg_1", "ses_abc123", "user", 1, 1700000001000,
                        json.dumps({"text": "Hello OC <system-update>drop</system-update>"})))
            db.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?)",
                       ("msg_2", "ses_abc123", "synthetic", 2, 1700000001500,
                        json.dumps({"text": "Instructions from: AGENTS.md"})))
            db.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?)",
                       ("msg_3", "ses_abc123", "assistant", 3, 1700000002000, json.dumps({})))
            db.execute("INSERT INTO session_part VALUES (?,?,?,?,?)",
                       ("msg_3", "ses_abc123", 0, "reasoning", json.dumps({"text": "hidden"})))
            db.execute("INSERT INTO session_part VALUES (?,?,?,?,?)",
                       ("msg_3", "ses_abc123", 1, "tool", json.dumps({"name": "bash"})))
            db.execute("INSERT INTO session_part VALUES (?,?,?,?,?)",
                       ("msg_3", "ses_abc123", 2, "text", json.dumps({"type": "text", "text": "OC reply"})))
            db.commit()

        with patch.dict(os.environ, {"ANTIGRAVITY_APP_DATA_DIR": agy_dir}), \
                patch.dict(globals(), {"OPENCODE_DB": oc_db}):
            agy_rows = list_antigravity_sessions(proj)
            check("Antigravity lists only active top-level non-archived",
                  [(r["title"], r["status"]) for r in agy_rows], [("AGY Active", "working")])
            check("Antigravity dialogue strips thinking/tools/wrappers",
                  antigravity_dialogue("agy-11111111"),
                  [("user", "Hello AGY"), ("assistant", "AGY reply")])
            oc_rows = list_opencode_sessions(proj)
            check("OpenCode lists only active top-level non-archived",
                  [(r["title"], r["status"]) for r in oc_rows], [("OC Active", "working")])
            check("OpenCode dialogue strips synthetic/reasoning/tools",
                  opencode_dialogue("ses_abc123"),
                  [("user", "Hello OC"), ("assistant", "OC reply")])

            board_out = io.StringIO()
            board_ns = types.SimpleNamespace(cwd=proj, exclude=[], json=True)
            with patch.dict(os.environ, {"ANTIGRAVITY_APP_DATA_DIR": agy_dir}, clear=True), \
                    patch.dict(globals(), {
                        "list_sessions": lambda c: [{"cliSessionId": "c1", "title": "Claude One", "lastActivityAt": 1700000000000}],
                        "list_codex_sessions": lambda c: [{"id": "x1", "title": "Codex One", "recency_at_ms": 1700000000000}],
                        "peer_addresses": lambda: {},
                        "live_states": lambda c: {},
                        "opencode_service_url": lambda: "http://127.0.0.1:49374",
                    }), redirect_stdout(board_out):
                rc = cmd_board(board_ns)
            parsed_board = json.loads(board_out.getvalue())
            check("board exits 0 with all 4 runtimes", rc, 0)
            check("board includes all 4 runtimes",
                  [r["runtime"] for r in parsed_board],
                  ["claude", "codex", "opencode", "antigravity"])
            codex_row = next(r for r in parsed_board if r["runtime"] == "codex")
            check("board marks Codex read-only for non-Codex caller",
                  codex_row["reach"], "(no live relay route; read: export-codex-session)")

            # whoami resolves Antigravity subagents via ANTIGRAVITY_ROOT_CONVERSATION_ID
            with patch.dict(os.environ, {
                "ANTIGRAVITY_APP_DATA_DIR": agy_dir,
                "ANTIGRAVITY_CONVERSATION_ID": "agy-unflushed-sub",
                "ANTIGRAVITY_ROOT_CONVERSATION_ID": "agy-11111111",
            }, clear=True):
                check("whoami walks ANTIGRAVITY_ROOT_CONVERSATION_ID for subagent",
                      own_session_name(proj), "AGY Active")
            # export-antigravity-session writes to stdout on --out - or redirected stdout without --out
            out_dash = io.StringIO()
            with redirect_stdout(out_dash):
                cmd_export_antigravity_session(types.SimpleNamespace(
                    title="AGY Active", all=False, cwd=proj, all_projects=False,
                    tail=None, compact=0, out="-", allow_icloud=False,
                ))
            check("export-antigravity-session --out - writes markdown to stdout",
                  "Hello AGY" in out_dash.getvalue(), True)
            out_pipe = io.StringIO()
            with redirect_stdout(out_pipe):
                cmd_export_antigravity_session(types.SimpleNamespace(
                    title="AGY Active", all=False, cwd=proj, all_projects=False,
                    tail=None, compact=0, out=None, allow_icloud=False,
                ))
            check("export-antigravity-session redirected stdout with omitted --out avoids CWD file",
                  "Hello AGY" in out_pipe.getvalue(), True)

    for prefix in RELAY_PREFIXES + ("<cross-session-message",):
        check("peer envelope is not human speech: " + prefix,
              user_speech({}, prefix + " hello"), "")
    envelope = codex_envelope("message", "Sender", "Title 'quoted'", None, sent_at=0)
    check("send time is visible", "sent 1970-01-01 00:00:00 UTC" in envelope, True)
    check("reply does not request another reply", "--reply-to" in envelope, False)
    check("short source label", envelope.startswith("Agent message from Sender"), True)

    # Hardening regressions: Claude queue-operation, Codex attachment prompts,
    # SF_DATALESS guard, and Antigravity conversations_fts fallback.
    check("Claude queue-operation enqueue is speech",
          turns_of([
              {"type": "queue-operation", "operation": "enqueue", "content": "Ship it"},
              {"type": "queue-operation", "operation": "enqueue", "content": "<task-notification>x</task-notification>"},
              {"type": "assistant", "message": {"role": "assistant", "content": "Done"}},
          ]),
          [("user", "Ship it"), ("assistant", "Done")])
    check("Claude queue-operation deduplicates identical following user turn",
          turns_of([
              {"type": "queue-operation", "operation": "enqueue", "content": "Ship it"},
              {"type": "user", "message": {"role": "user", "content": "Ship it"}},
              {"type": "assistant", "message": {"role": "assistant", "content": "Done"}},
          ]),
          [("user", "Ship it"), ("assistant", "Done")])
    mid = {"type": "attachment", "attachment": {
        "type": "queued_command", "commandMode": "prompt", "humanTurn": True,
        "origin": {"kind": "human"}, "prompt": [{"type": "text", "text": "One other thing"}]}}
    check("A mid-turn prompt counts once with or without an enqueue",
          turns_of([mid, {"type": "assistant", "message": {"content": "Reading."}},
                    {"type": "queue-operation", "operation": "enqueue", "content": "One other thing"},
                    mid, {**mid, "attachment": {**mid["attachment"], "origin": {"kind": "peer"}}}]),
          [("user", "One other thing"), ("assistant", "Reading."), ("user", "One other thing")])
    check("Codex attachment prompt preserves My request",
          _clean_codex_user_text(
              "\n# Files mentioned by the user:\n\n## Shot.png: /tmp/Shot.png\n\n"
              "Distinguish instructions.\n\n## My request:\nFix the bezel."
          ),
          "[Attached: Shot.png]\n\nFix the bezel.")
    check("Codex trailing file manifest without My request strips cleanly",
          _clean_codex_user_text("Keep this\n# Files mentioned by the user:\n## a.txt: /tmp/a.txt"),
          "Keep this")

    check("Codex reply with empty request",
          _clean_codex_user_text(
              '# Response annotations:\n<response-annotations>\n[{"text":"A","annotation":"Yes."}]'
              '\n</response-annotations>\n\n## My request:'),
          "> A\n\nYes.")
    check("Antigravity dialogue keeps a quote beside the reply",
          antigravity_user_speech(
              "<USER_REQUEST>@[Quote] Yes.</USER_REQUEST>\n<ADDITIONAL_METADATA>\n"
              "@[Quote] is a [Text Block]:\nA\n</ADDITIONAL_METADATA>"),
          "> A\n\nYes.")

    # Antigravity conversations_fts fallback when transcript JSONL is absent or dataless.
    with tempfile.TemporaryDirectory(prefix="jsonl2md-fts-") as tmpdir:
        agy_db = os.path.join(tmpdir, "conversation_summaries.db")
        with contextlib.closing(sqlite3.connect(agy_db)) as db:
            db.execute(
                "CREATE TABLE conversations_fts "
                "(conversation_id text, chunk_index integer, archived integer, user_body text, agent_body text)"
            )
            db.execute("INSERT INTO conversations_fts VALUES ('c-fts-1', -1, 1, '', '')")
            db.execute("INSERT INTO conversations_fts VALUES ('c-fts-1', 0, 0, 'FTS user ask', 'FTS agent reply')")
            db.commit()
        index = os.path.join(tmpdir, "index.db")
        with contextlib.closing(sqlite3.connect(index)) as db:
            db.execute("CREATE TABLE turns(session_key,seq,role,text,reply)")
            db.executemany("INSERT INTO turns VALUES ('antigravity:quoted',?,?,?,?)", [
                (1, "user", "@[Quote] Yes.", "> A\n\nYes."),
                (2, "tool_summary", "tool", None),
                (3, "assistant", "Done.", None)])
            db.commit()
        with patch.dict(os.environ, {"ANTIGRAVITY_APP_DATA_DIR": tmpdir, "TRANSCRIPT_INDEX_DB": index}):
            check("Antigravity can export quotes from a cold archive",
                  antigravity_dialogue("quoted"), [("user", "> A\n\nYes."), ("assistant", "Done.")])
            check("Antigravity falls back to local conversations_fts",
                  antigravity_dialogue("c-fts-1"),
                  [("user", "FTS user ask"), ("assistant", "FTS agent reply")])

    # SF_DATALESS guard refuses dataless file unless allow_icloud=True.
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as tf:
        tf.write('{"type":"user","message":{"role":"user","content":"hi"}}\n')
        tf_path = tf.name
    try:
        with patch(__name__ + ".is_dataless", return_value=True):
            try:
                _read_text_safe(tf_path, allow_icloud=False)
                refused = False
            except TranscriptError as exc:
                refused = "dataless" in str(exc)
            check("SF_DATALESS guard blocks silent iCloud read", refused, True)
            with patch(__name__ + "._evict_icloud") as evict_mock:
                got = _read_text_safe(tf_path, allow_icloud=True)
                check("allow_icloud reads and re-evicts", ("hi" in got, evict_mock.call_count), (True, 1))
    finally:
        os.unlink(tf_path)

    # Chrome web chat URL detection, execute parsing, cleaning, and turn slicing (offline).
    check("Chrome URL detection (gemini /u/0)",
          detect_site("https://gemini.google.com/u/0/app/abc123def"),
          ("gemini", "https://gemini.google.com/u/0/app/abc123def", "abc123def"))
    check("Chrome URL detection (claude)",
          detect_site("https://claude.ai/chat/11111111-2222-3333-4444-555555555555"),
          ("claude", "https://claude.ai/chat/11111111-2222-3333-4444-555555555555", "11111111-2222-3333-4444-555555555555"))
    check("Chrome URL detection (chatgpt)",
          detect_site("https://chatgpt.com/c/6a000000-0000-0000-0000-000000000001"),
          ("chatgpt", "https://chatgpt.com/c/6a000000-0000-0000-0000-000000000001", "6a000000-0000-0000-0000-000000000001"))
    check("browse execute output strips tab prefix",
          parse_execute_output('tab: 42\n\n{"ok": true}\n'),
          {"ok": True})
    chrome_turns = normalize_extracted_turns("gemini", [
        {"role": "user", "text": "Quoted line\nYou said Quoted…\n\nActual question"},
        {"role": "assistant", "text": "Gemini said\n\nActual answer"},
        {"role": "user", "text": "You said Follow up\n\nFollow up"},
        {"role": "assistant", "text": "Gemini said\n\nSecond answer"},
    ])
    check("Gemini cleaner preserves quote and strips SR chrome",
          chrome_turns[:2],
          [("user", "> [Quote] Quoted line\n\nActual question"), ("assistant", "Actual answer")])
    check("slice_from_turn starts at requested 1-indexed user turn",
          slice_from_turn(chrome_turns, 2),
          [("user", "Follow up"), ("assistant", "Second answer")])

    for f in failed:
        sys.stderr.write("FAIL " + f + "\n")
    print(f"{len(cases) - len(failed)}/{len(cases)}")
    return 1 if failed else 0


def cmd_search(search_args):
    """Delegate cross-runtime historical search to transcript-index search."""
    candidates = [
        os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))),
                     "transcript-index", "transcript_index.py"),
        os.path.expanduser("~/.local/bin/transcript-index"),
    ]
    script = next((p for p in candidates if os.path.exists(p)), None)
    if not script:
        sys.stderr.write("transcript-index not found; run ~/Developer/harness/install.sh\n")
        return 1
    cmd = [sys.executable, script, "search"] + list(search_args)
    return subprocess.run(cmd).returncode


def main():
    # Let transcript-index parse flags on either side of the search text.
    if sys.argv[1:2] == ["search"]:
        return cmd_search(sys.argv[2:])
    ap = argparse.ArgumentParser(
        description=__doc__,
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = ap.add_subparsers(
        dest="cmd",
        metavar="{search,list-codex-sessions,export-codex-session,list-opencode-sessions,export-opencode-session,list-antigravity-sessions,export-antigravity-session,list-sessions,situation,board,recent-prompts,export-session,list-chats,export-chat,list-chrome-chats,export-chrome-chat,render,delta,watch,send,whoami,selftest}",
    )

    sub.add_parser(
        "search",
        help="search indexed historical transcripts across all runtimes (delegates to transcript-index search)",
    )

    p_cls = sub.add_parser(
        "list-codex-sessions",
        help="list user-titled, non-archived Codex desktop tasks",
    )
    p_cls.add_argument("--cwd", default=DEFAULT_CWD,
                       help=f"project path to filter by (default: {DEFAULT_CWD})")
    p_cls.set_defaults(func=cmd_list_codex_sessions)

    p_ces = sub.add_parser(
        "export-codex-session",
        help="export complete visible dialogue from Codex task(s) to .md",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_ces.add_argument(
        "title",
        nargs="?",
        help="exact task title, or a thread id / unique prefix "
             "(use 'list-codex-sessions' to see them); omit when using --all",
    )
    p_ces.add_argument("--all", action="store_true",
                       help="export every visible user-titled task in the target cwd")
    p_ces.add_argument("--cwd", default=DEFAULT_CWD,
                       help=f"project path to filter by (default: {DEFAULT_CWD})")
    p_ces.add_argument("--tail", type=int, metavar="K",
                       help="emit only the last K turns, to stdout instead of a file "
                            "(the relay's shortcut for a long task)")
    p_ces.add_argument("--compact", nargs="?", type=int, const=6, default=0, metavar="N",
                       help="coalesce each run of consecutive agent turns and cut its middle, "
                            "keeping N lines at either end (default 6); your own turns are never cut")
    p_ces.add_argument("--out", default=None,
                       help="output directory, or '-' for stdout (default: stdout when redirected, else current dir)")
    p_ces.add_argument("--allow-icloud", action="store_true",
                       help="hydrate a dataless iCloud rollout if needed, then re-evict it")
    p_ces.set_defaults(func=cmd_export_codex_session)

    p_los = sub.add_parser(
        "list-opencode-sessions",
        help="list non-archived, top-level OpenCode sessions",
    )
    p_los.add_argument("--cwd", default=DEFAULT_CWD,
                       help=f"project path to filter by (default: {DEFAULT_CWD})")
    p_los.add_argument("--all-projects", action="store_true",
                       help="list sessions across all project directories")
    p_los.set_defaults(func=cmd_list_opencode_sessions)

    p_eos = sub.add_parser(
        "export-opencode-session",
        help="export complete visible dialogue from OpenCode session(s) to .md",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_eos.add_argument(
        "title",
        nargs="?",
        help="exact session title, or a session id / unique prefix "
             "(use 'list-opencode-sessions' to see them); omit when using --all",
    )
    p_eos.add_argument("--all", action="store_true",
                       help="export every visible OpenCode session in the target cwd")
    p_eos.add_argument("--cwd", default=DEFAULT_CWD,
                       help=f"project path to filter by (default: {DEFAULT_CWD})")
    p_eos.add_argument("--all-projects", action="store_true",
                       help="search across all project directories")
    p_eos.add_argument("--tail", type=int, metavar="K",
                       help="emit only the last K turns, to stdout instead of a file")
    p_eos.add_argument("--compact", nargs="?", type=int, const=6, default=0, metavar="N",
                       help="coalesce each run of consecutive agent turns and cut its middle, "
                            "keeping N lines at either end (default 6); your own turns are never cut")
    p_eos.add_argument("--out", default=None,
                       help="output directory, or '-' for stdout (default: stdout when redirected, else current dir)")
    p_eos.set_defaults(func=cmd_export_opencode_session)

    p_las = sub.add_parser(
        "list-antigravity-sessions",
        help="list non-archived, top-level Antigravity conversations",
    )
    p_las.add_argument("--cwd", default=DEFAULT_CWD,
                       help=f"project path to filter by (default: {DEFAULT_CWD})")
    p_las.add_argument("--all-projects", action="store_true",
                       help="list conversations across all workspaces")
    p_las.set_defaults(func=cmd_list_antigravity_sessions)

    p_eas = sub.add_parser(
        "export-antigravity-session",
        help="export complete visible dialogue from Antigravity conversation(s) to .md",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_eas.add_argument(
        "title",
        nargs="?",
        help="exact conversation title, or a conversation id / unique prefix "
             "(use 'list-antigravity-sessions' to see them); omit when using --all",
    )
    p_eas.add_argument("--all", action="store_true",
                       help="export every visible Antigravity conversation in the target cwd")
    p_eas.add_argument("--cwd", default=DEFAULT_CWD,
                       help=f"project path to filter by (default: {DEFAULT_CWD})")
    p_eas.add_argument("--all-projects", action="store_true",
                       help="search across all workspaces")
    p_eas.add_argument("--tail", type=int, metavar="K",
                       help="emit only the last K turns, to stdout instead of a file")
    p_eas.add_argument("--compact", nargs="?", type=int, const=6, default=0, metavar="N",
                       help="coalesce each run of consecutive agent turns and cut its middle, "
                            "keeping N lines at either end (default 6); your own turns are never cut")
    p_eas.add_argument("--out", default=None,
                       help="output directory, or '-' for stdout (default: stdout when redirected, else current dir)")
    p_eas.add_argument("--allow-icloud", action="store_true",
                       help="hydrate a dataless iCloud transcript instead of falling back to conversations_fts, then re-evict")
    p_eas.set_defaults(func=cmd_export_antigravity_session)

    p_ls = sub.add_parser("list-sessions", help="list titled desktop + VSCode-extension Claude Code sessions")
    p_ls.add_argument("--cwd", default=DEFAULT_CWD,
                     help=f"project path to filter by (default: {DEFAULT_CWD})")
    p_ls.set_defaults(func=cmd_list_sessions)

    p_who = sub.add_parser(
        "whoami",
        help="from inside an agent session: that session's own title")
    p_who.add_argument("--cwd", default=DEFAULT_CWD,
                       help=f"project a VSCode-extension session is found in (default: {DEFAULT_CWD})")
    p_who.set_defaults(func=cmd_whoami)

    p_rp = sub.add_parser(
        "recent-prompts",
        help="what you last asked for, newest first, across every session in --cwd",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_rp.add_argument("-n", "--limit", type=int, default=5,
                      help="how many prompts to show (default: 5; 0 = all)")
    p_rp.add_argument("--session", default=None,
                      help="only this session (exact title or a cliSessionId); "
                           "default is every session in --cwd")
    p_rp.add_argument("--chars", type=int, default=0, metavar="N",
                      help="truncate each prompt to N characters (default: print in full)")
    p_rp.add_argument("--json", action="store_true",
                      help="emit the records as JSON instead of the readable listing")
    p_rp.add_argument("--since", default=None, metavar="DUR",
                      help="only prompts newer than DUR (30s, 90m, 2h, 1d; a bare "
                           "number is hours). Exits 1 when the window is empty, so a "
                           "caller can gate on whether the human is around")
    p_rp.add_argument("--exclude", action="append", default=[], metavar="SESSION",
                      help="leave a session out by title or cliSessionId prefix; "
                           "repeatable. An automated caller passes its own")
    p_rp.add_argument("--cwd", default=DEFAULT_CWD,
                      help=f"project path to filter by (default: {DEFAULT_CWD})")
    p_rp.set_defaults(func=cmd_recent_prompts)

    p_sit = sub.add_parser(
        "situation",
        help="one board: every session, how to reach it, whether it is still moving",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_sit.add_argument("--exclude", action="append", default=[], metavar="SESSION",
                       help="leave a session out by title or cliSessionId prefix; repeatable")
    p_sit.add_argument("--json", action="store_true",
                       help="emit the rows as JSON, each with its full last prompt")
    p_sit.add_argument("--cwd", default=DEFAULT_CWD,
                       help=f"project path to filter by (default: {DEFAULT_CWD})")
    p_sit.set_defaults(func=cmd_situation)

    p_board = sub.add_parser(
        "board",
        help="all four runtimes in one roster: Claude, Codex, OpenCode, and Antigravity, "
             "their live status, and the call that reaches each",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_board.add_argument("--exclude", action="append", default=[], metavar="SESSION",
                         help="leave a session out by title or id prefix; repeatable")
    p_board.add_argument("--json", action="store_true", help="emit the rows as JSON")
    p_board.add_argument("--cwd", default=DEFAULT_CWD,
                         help=f"project path to filter by (default: {DEFAULT_CWD})")
    p_board.set_defaults(func=cmd_board)

    p_es = sub.add_parser(
        "export-session",
        help="export Claude Code session(s) to .md",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_es.add_argument("title", nargs="?",
                     help="exact session title, or a cliSessionId / unique prefix "
                          "(use 'list-sessions' to see them); omit when using --all")
    p_es.add_argument("--all", action="store_true",
                     help="export every visible session in the target cwd")
    p_es.add_argument("--cwd", default=DEFAULT_CWD,
                     help=f"project path to filter by (default: {DEFAULT_CWD})")
    p_es.add_argument("--out", default=None,
                     help="output directory, or '-' for stdout (default: stdout when redirected, else current dir)")
    p_es.add_argument("--compact", nargs="?", type=int, const=6, default=0, metavar="N",
                     help="coalesce each run of consecutive assistant turns and cut its middle, keeping N lines at either end (default 6 when N is omitted); your own turns are never cut")
    p_es.add_argument("--allow-icloud", action="store_true",
                     help="hydrate a dataless iCloud transcript if offloaded, then re-evict it")
    p_es.set_defaults(func=cmd_export_session)

    p_lc = sub.add_parser("list-chats", help="list main Claude.ai chats from the desktop app sidebar")
    p_lc.add_argument("--limit", type=int, default=30,
                     help="how many recent chats to fetch (default: 30)")
    p_lc.set_defaults(func=cmd_list_chats)

    p_ec = sub.add_parser(
        "export-chat",
        help="export Claude.ai chat(s) to .md",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_ec.add_argument("name", nargs="?",
                     help="exact chat name (use 'list-chats' to see them); omit when using --all")
    p_ec.add_argument("--all", action="store_true",
                     help="export every chat in the top --limit window")
    p_ec.add_argument("--limit", type=int, default=30,
                     help="how many recent chats to consider (default: 30)")
    p_ec.add_argument("--out", default=None,
                     help="output directory, or '-' for stdout (default: stdout when redirected, else current dir)")
    p_ec.set_defaults(func=cmd_export_chat)

    p_lcc = sub.add_parser(
        "list-chrome-chats",
        help="list recent Claude.ai, Gemini, or ChatGPT web chats from Chrome via `browse`",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_lcc.add_argument("--site", choices=("all", *CHROME_SITES), default="all",
                       help="which web chat host to list (default: all)")
    p_lcc.add_argument("--limit", type=int, default=30,
                       help="maximum chats per site (default: 30)")
    p_lcc.add_argument("--browser", default=None,
                       help="connected `browse` browser id or name (default: browse's default)")
    p_lcc.add_argument("--json", action="store_true",
                       help="emit results as JSON")
    p_lcc.set_defaults(func=cmd_list_chrome_chats)

    p_ecc = sub.add_parser(
        "export-chrome-chat",
        help="export Claude.ai, Gemini, or ChatGPT web chat(s) from Chrome via `browse` to .md",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_ecc.add_argument("target", nargs="?",
                       help="full chat URL, exact title, or chat id prefix; omit when using --all")
    p_ecc.add_argument("--site", choices=("all", *CHROME_SITES), default="all",
                       help="site to search when targeting by title/id or --all (auto-detected for URLs)")
    p_ecc.add_argument("--all", action="store_true",
                       help="export every chat in the top --limit window for --site")
    p_ecc.add_argument("--limit", type=int, default=30,
                       help="how many recent chats per site to consider (default: 30)")
    p_ecc.add_argument("--from-turn", type=int, default=0, metavar="K",
                       help="start exporting at the K-th user turn (1-indexed)")
    p_ecc.add_argument("--tail", type=int, metavar="K",
                       help="emit only the last K turns to stdout instead of writing a file")
    p_ecc.add_argument("--compact", nargs="?", type=int, const=6, default=0, metavar="N",
                       help="coalesce each run of consecutive assistant turns and cut its middle, "
                            "keeping N lines at either end (default 6); your own turns are never cut")
    p_ecc.add_argument("--out", default=None,
                       help="output directory, or '-' for stdout (default: stdout when redirected, else current dir)")
    p_ecc.add_argument("--browser", default=None,
                       help="connected `browse` browser id or name (default: browse's default)")
    p_ecc.add_argument("--timeout", type=int, default=90, metavar="S",
                       help="per-chat extraction timeout in seconds (default: 90)")
    p_ecc.set_defaults(func=cmd_export_chrome_chat)

    p_ren = sub.add_parser("render", help="render a JSONL file or stdin to markdown on stdout")
    p_ren.add_argument("path", nargs="?",
                      help="path to a .jsonl file (omit to read from stdin)")
    p_ren.add_argument("--compact", nargs="?", type=int, const=6, default=0, metavar="N",
                      help="coalesce each run of consecutive assistant turns and cut its middle, keeping N lines at either end (default 6 when N is omitted); your own turns are never cut")
    p_ren.add_argument("--allow-icloud", action="store_true",
                      help="hydrate a dataless iCloud file if offloaded, then re-evict it")
    p_ren.set_defaults(func=cmd_render)

    p_delta = sub.add_parser(
        "delta",
        help="emit only the user/assistant turns added since you last shared",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_delta.add_argument("title", help="exact session title (see list-sessions) or a cliSessionId")
    p_delta.add_argument("--cwd", default=DEFAULT_CWD, help=f"project path (default: {DEFAULT_CWD})")
    p_delta.add_argument("--commit", action="store_true",
                        help="advance the saved cursor to the file tail (mark these turns as shared)")
    p_delta.add_argument("--tail", type=int, metavar="K",
                        help="ignore the cursor; emit only the last K exchanges (cursor untouched)")
    p_delta.add_argument("--reset", action="store_true",
                        help="delete the saved cursor and share from the start")
    p_delta.add_argument("--first-share", action="store_true",
                        help="confirm emitting a whole transcript when no cursor exists yet")
    p_delta.add_argument("--compact", nargs="?", type=int, const=6, default=0, metavar="N",
                        help="coalesce each run of consecutive assistant turns and cut its middle, keeping N lines at either end (default 6 when N is omitted); your own turns are never cut")
    p_delta.add_argument("--allow-icloud", action="store_true",
                        help="hydrate a dataless iCloud transcript if offloaded, then re-evict it")
    p_delta.set_defaults(func=cmd_delta)

    p_watch = sub.add_parser("watch", help="stream new user/assistant turns as the session grows")
    p_watch.add_argument("title", help="exact session title (see list-sessions) or a cliSessionId")
    p_watch.add_argument("--cwd", default=DEFAULT_CWD, help=f"project path (default: {DEFAULT_CWD})")
    p_watch.add_argument("--interval", type=float, default=1.0, help="poll seconds (default: 1.0)")
    p_watch.set_defaults(func=cmd_watch)

    p_send = sub.add_parser(
        "send",
        help="deliver directly to a live agent, steering or waking it",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_send.add_argument("title", help="exact title (see board) or a session/task/conversation id")
    p_send.add_argument("text", help="the message to deliver into that session")
    p_send.add_argument("--from", dest="sender", default=None,
                        help="optional label for who is sending (shown to the receiving agent)")
    p_send.add_argument("--reply-to", dest="reply_to", default=None,
                        help="your OWN session/task id or title, given to the receiver as a return address")
    p_send.add_argument("--kind", choices=["claude", "codex", "opencode", "antigravity"], default=None,
                        help="disambiguate when one title names a session in multiple runtimes "
                             "(default: resolve across all four and fail loud on a collision)")
    p_send.add_argument("--force-relay", action="store_true",
                        help="use the live script transport instead of redirecting to a native tool")
    p_send.add_argument("--from-mode", dest="from_mode", choices=["bypass", "prompting"], default=None,
                        help="the permission class to assert, which must be the RECEIVER's for it to deliver unasked "
                             "(default: bypass)")
    p_send.add_argument("--cwd", default=DEFAULT_CWD, help=f"project path (default: {DEFAULT_CWD})")
    p_send.set_defaults(func=cmd_send)

    p_self = sub.add_parser(
        "selftest",
        help="hold the rules the automated callers depend on; prints N/N, exits 1 on failure")
    p_self.set_defaults(func=cmd_selftest)

    args = ap.parse_args()
    if not args.cmd:
        ap.print_help()
        return 0
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
