#!/usr/bin/env python3
"""Unified local SQLite + FTS5 search index for Claude Code, Codex, Antigravity,
OpenCode, Markdown archives, and web chat exports.

Raw multi-gigabyte transcripts stay cold in iCloud Drive while clean spoken
dialogue, session metadata, compact tool ledgers (commands/files touched),
speaker provenance flags, and exact raw byte offsets live in one local SQLite
database (~/.local/share/transcript-index/index.db) for full-text search with
zero accidental iCloud downloads.

Requires only the Python 3 standard library (plus `zstd` for .jsonl.zst and
macOS `brctl` for explicit batched backfill or single-file drilldown).
"""

import argparse
from collections import Counter
from datetime import datetime, timezone
import glob
from itertools import islice, product
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "jsonl2md"))
from quoted_replies import antigravity_request, claude_midturn, codex_request

SF_DATALESS = 0x40000000
DEFAULT_DB = Path(
    os.environ.get(
        "TRANSCRIPT_INDEX_DB",
        os.path.expanduser("~/.local/share/transcript-index/index.db"),
    )
)
ICLOUD_ROOT = Path.home() / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
AGENT_TRANSCRIPTS = ICLOUD_ROOT / "Agent transcripts"
CLAUDE_PROJECTS = Path.home() / ".claude" / "projects"
CLAUDE_APP_SESSIONS = (
    Path.home() / "Library" / "Application Support" / "Claude" / "claude-code-sessions"
)
CODEX_HOME = Path.home() / ".codex"
ANTIGRAVITY_DIR = Path(
    os.environ.get("ANTIGRAVITY_APP_DATA_DIR", os.path.expanduser("~/.gemini/antigravity"))
)
ANTIGRAVITY_CLI_DIR = ANTIGRAVITY_DIR.with_name("antigravity-cli")
# CLI input can come from a person or a script. Derek opens CLI conversations in
# his own folders. Readers and checks started by scripts run in scratch folders
# or with no workspace.
PERSONAL_CLI_ROOT = Path.home() / "Developer"
OPENCODE_DB = Path.home() / ".local" / "share" / "opencode" / "opencode.db"
SOURCES_CONFIG = Path(
    os.environ.get(
        "TRANSCRIPT_INDEX_SOURCES",
        os.path.expanduser("~/.config/transcript-index/sources.json"),
    )
)
DEFAULT_SPOKEN_LEXICON = (
    Path(__file__).resolve().parents[1] / "tools" / "charm-lint" / "spoken_lexicon.json"
)
LOCAL_SPOKEN_LEXICON = Path(
    os.environ.get(
        "TRANSCRIPT_INDEX_LEXICON",
        os.path.expanduser("~/.config/transcript-index/spoken_lexicon.json"),
    )
)
LOCAL_MD_SAMPLES = Path.home() / "jsonl2md" / "samples"
MAY_CHAT_DIRS = (
    ICLOUD_ROOT / "Archive" / "Developer" / "may20chats",
    ICLOUD_ROOT / "Archive" / "Developer" / "may24chats",
)

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
SYSTEM_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
SYSTEM_UPDATE_RE = re.compile(r"<system-update>.*?</system-update>", re.S)
COMMAND_NAME_RE = re.compile(r"<command-name>\s*(.*?)\s*</command-name>", re.S)
COMMAND_ARGS_RE = re.compile(r"<command-args>\s*(.*?)\s*</command-args>", re.S)
ATTACH_MARK_RE = re.compile(r"^<!--\s*attach\s*-->[ \t]*\n?", re.M)
BARE_COMMAND_RE = re.compile(r"^/[A-Za-z0-9][\w:-]*(?:[ \t]+\S.*)?$")
AGY_USER_REQUEST_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.S)
AGY_WRAPPER_RE = re.compile(
    r"<(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|EPHEMERAL_MESSAGE)>.*?</(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|EPHEMERAL_MESSAGE)>",
    re.S,
)
BASE64_DATA_URI_RE = re.compile(r"data:[^;\s\"']+;base64,[A-Za-z0-9+/=]{128,}")

RELAY_PREFIXES = (
    "Agent message from ",
    "\U0001f4ec RELAYED MESSAGE",
    "<cross-session-message",
    "Another Claude session sent a message:",
    "<codex_delegation>",
)
CLAUDE_DROP_PREFIXES = (
    "<task-notification>",
    "<local-command-stdout>",
    "<local-command-caveat>",
)
CODEX_DROP_PREFIXES = (
    "<environment_context>",
    "<recommended_plugins>",
    "<skill>",
    "<user_instructions>",
)
HUMAN_ORIGINS = ("human", "queue_op", "attachment")
GENERATED_PREFIXES = (
    "<heartbeat>", "<side-sessions-event>", "<scheduled-task ", "<task-notification>",
    "<local-command-caveat>", "<local-command-stdout>", "[Cross-session delivery notice]",
    "[Cross-session idle notice]", "[Request interrupted by user]", "[Request interrupted by user for tool use]",
    "This session is being continued from a previous conversation that ran out of context.",
    "<artifact-content-authored-by-others/>\nThe summarized conversation included Artifact content",
)
BRIEF_PREFIXES = (
    "[Workflow harness — computed task]", "<fork-boilerplate>",
    "Background (from the session that started this one):",
)
UI_CONTEXT_RE = re.compile(
    r"^<(in-app-browser-context|artifact-view-context)\b[^>]*>.*?</\1>\s*(?:## My request:\s*)?", re.S
)
CLAUDE_REPLY_RE = re.compile(r"^<!-- reply(?: \d+)? -->\s*$")
CLAUDE_NOTE_RE = re.compile(
    r'<task-id>(a[0-9a-f]{16})</task-id>.*?<summary>[^"<]*"(.+?)"[^"<]*</summary>', re.S
)
# A workflow's log line for one finished worker: its role, then its conversation id.
AGY_WORKER_RE = re.compile(r"^- \[agent:[^\]]+\] (.+?): [a-z]+ \(([0-9a-f-]{36})\)", re.M)

TURN_UPDATE_TRIGGER = """
CREATE TRIGGER IF NOT EXISTS turns_au AFTER UPDATE OF text ON turns BEGIN
    INSERT INTO turns_fts(turns_fts, rowid, text) VALUES ('delete', old.id, old.text);
    INSERT INTO turns_fts(rowid, text) VALUES (new.id, new.text);
END;
"""

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS sources (
    source_key TEXT PRIMARY KEY,
    runtime TEXT NOT NULL,
    raw_path TEXT,
    raw_mtime REAL,
    raw_size INTEGER,
    indexed_at REAL NOT NULL,
    is_subagent INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sessions (
    session_key TEXT PRIMARY KEY,
    runtime TEXT NOT NULL,
    session_id TEXT NOT NULL,
    parent_id TEXT,
    is_subagent INTEGER NOT NULL DEFAULT 0,
    title TEXT,
    project TEXT,
    cwd TEXT,
    git_branch TEXT,
    model TEXT,
    started_at TEXT,
    ended_at TEXT,
    archived INTEGER NOT NULL DEFAULT 0,
    raw_path TEXT,
    raw_size INTEGER,
    turn_count INTEGER NOT NULL DEFAULT 0,
    user_chars INTEGER NOT NULL DEFAULT 0,
    assistant_chars INTEGER NOT NULL DEFAULT 0
);

-- What a parent called the job it gave a helper. Either one's file can be read first.
CREATE TABLE IF NOT EXISTS jobs (
    session_key TEXT PRIMARY KEY,
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_key TEXT NOT NULL REFERENCES sessions(session_key) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    role TEXT NOT NULL,
    origin TEXT NOT NULL,
    timestamp TEXT,
    text TEXT NOT NULL,
    raw_path TEXT,
    byte_offset INTEGER,
    byte_length INTEGER
);

CREATE INDEX IF NOT EXISTS idx_sessions_runtime ON sessions(runtime);
CREATE INDEX IF NOT EXISTS idx_sessions_project ON sessions(project);
CREATE INDEX IF NOT EXISTS idx_sessions_started ON sessions(started_at);
CREATE INDEX IF NOT EXISTS idx_sessions_ended ON sessions(ended_at);
CREATE INDEX IF NOT EXISTS idx_turns_session_seq ON turns(session_key, seq);
CREATE INDEX IF NOT EXISTS idx_turns_role_origin ON turns(role, origin);
CREATE INDEX IF NOT EXISTS idx_turns_timestamp ON turns(timestamp);

CREATE VIRTUAL TABLE IF NOT EXISTS turns_fts USING fts5(
    text,
    content='turns',
    content_rowid='id',
    tokenize='porter unicode61 remove_diacritics 2'
);

CREATE TRIGGER IF NOT EXISTS turns_ai AFTER INSERT ON turns BEGIN
    INSERT INTO turns_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TRIGGER IF NOT EXISTS turns_ad AFTER DELETE ON turns BEGIN
    INSERT INTO turns_fts(turns_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;

""" + TURN_UPDATE_TRIGGER + """

CREATE VIRTUAL TABLE IF NOT EXISTS sessions_fts USING fts5(
    title,
    project,
    cwd,
    content='sessions',
    content_rowid='rowid',
    tokenize='porter unicode61 remove_diacritics 2'
);

CREATE TRIGGER IF NOT EXISTS sessions_ai AFTER INSERT ON sessions BEGIN
    INSERT INTO sessions_fts(rowid, title, project, cwd)
    VALUES (new.rowid, COALESCE(new.title, ''), COALESCE(new.project, ''), COALESCE(new.cwd, ''));
END;

CREATE TRIGGER IF NOT EXISTS sessions_ad AFTER DELETE ON sessions BEGIN
    INSERT INTO sessions_fts(sessions_fts, rowid, title, project, cwd)
    VALUES ('delete', old.rowid, COALESCE(old.title, ''), COALESCE(old.project, ''), COALESCE(old.cwd, ''));
END;

CREATE TRIGGER IF NOT EXISTS sessions_au AFTER UPDATE ON sessions BEGIN
    INSERT INTO sessions_fts(sessions_fts, rowid, title, project, cwd)
    VALUES ('delete', old.rowid, COALESCE(old.title, ''), COALESCE(old.project, ''), COALESCE(old.cwd, ''));
    INSERT INTO sessions_fts(rowid, title, project, cwd)
    VALUES (new.rowid, COALESCE(new.title, ''), COALESCE(new.project, ''), COALESCE(new.cwd, ''));
END;
"""


# ---- Utility helpers --------------------------------------------------------


def is_dataless(path):
    """True if path (or its resolved symlink target) has macOS SF_DATALESS set."""
    if not path:
        return False
    try:
        real = os.path.realpath(path)
        st = os.lstat(real)
    except OSError:
        return False
    return bool(getattr(st, "st_flags", 0) & SF_DATALESS)


def safe_lstat(path):
    """lstat the resolved target without hydrating it, or return None."""
    try:
        return os.lstat(os.path.realpath(path))
    except OSError:
        return None


def free_disk_gib(mount="/System/Volumes/Data"):
    try:
        st = os.statvfs(mount if os.path.exists(mount) else "/")
        return (st.f_bavail * st.f_frsize) / (1024 ** 3)
    except OSError:
        return 999.0


def _norm(text):
    return " ".join((text or "").replace("\\", "").split())


def _iso_from_epoch(val):
    if val is None or val == "":
        return None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        if re.match(r"^\d{4}-\d{2}-\d{2}", s):
            return s.replace(" ", "T", 1)
        try:
            val = float(s)
        except ValueError:
            return s
    try:
        v = float(val)
    except (TypeError, ValueError):
        return None
    if v > 1e12:
        v /= 1000.0
    if v <= 0:
        return None
    return datetime.fromtimestamp(v, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _project_from_cwd(cwd):
    if not cwd:
        return ""
    s = str(cwd).rstrip("/")
    if not s:
        return ""
    return os.path.basename(s) or s


def _project_from_claude_dir(dirname):
    """Best-effort project name from Claude's encoded project directory name."""
    if not dirname:
        return ""
    m = re.search(r"-Developer-(.+)$", dirname)
    if m:
        return m.group(1)
    m = re.search(r"-derekbredensteiner-(.+)$", dirname)
    if m:
        return m.group(1)
    return dirname.lstrip("-")


def _strip_b64(text):
    if not text or "base64," not in text:
        return text
    return BASE64_DATA_URI_RE.sub("[base64-media]", text)


def _trunc(text, limit=240):
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def open_db(db_path=DEFAULT_DB):
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path), timeout=30.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("PRAGMA synchronous = NORMAL")
    con.execute("PRAGMA busy_timeout = 30000")
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA_SQL)
    if con.execute("PRAGMA user_version").fetchone()[0] < 1:
        _upgrade_user_turns(con)
    if con.execute("PRAGMA user_version").fetchone()[0] < 2:
        _upgrade_replies(con)
    return con


def _user_turn(text, origin, *, is_subagent=False):
    """Use explicit client envelopes and session metadata, never writing style."""
    if origin not in HUMAN_ORIGINS:
        return text, origin
    if text.startswith(("<agent-message ", "<realtime_delegation>", *RELAY_PREFIXES)):
        return text, "relay"
    if text.startswith(GENERATED_PREFIXES):
        return text, "system"
    if is_subagent or text.startswith(BRIEF_PREFIXES):
        return text, "agent_brief"
    if text.startswith("<send_user_message_question_reply>"):
        try:
            answers = json.loads(text.split(">", 1)[1].split("</send_user_message_question_reply>")[0])
            body = "\n\n".join(a["answer"] for a in answers if a.get("answer")).strip()
        except (ValueError, TypeError, AttributeError):
            body = ""
        return (body, origin) if body else (text, "system")
    body = UI_CONTEXT_RE.sub("", text)
    if body.startswith("<!-- reply"):
        lines = body.splitlines()
        if CLAUDE_REPLY_RE.fullmatch(lines[0]):
            body = "\n".join(line for line in lines
                             if not line.startswith(">") and not CLAUDE_REPLY_RE.fullmatch(line)).strip()
    return (body, origin) if body else (text, "system")


def _upgrade_user_turns(con):
    """Repair already indexed messages in place, preserving raw offsets and turn numbers."""
    with con:
        con.execute("BEGIN IMMEDIATE")
        if con.execute("PRAGMA user_version").fetchone()[0] >= 1:
            return
        con.execute("DROP TRIGGER turns_au")
        con.execute(TURN_UPDATE_TRIGGER)
        rows = con.execute("""
            SELECT t.id, t.session_key, t.origin, t.text, s.is_subagent
              FROM turns t JOIN sessions s USING(session_key)
             WHERE t.role='user' AND t.origin IN ('human','queue_op','attachment')
        """).fetchall()
        for tid, key, origin, text, sub in rows:
            cleaned, label = _user_turn(text, origin, is_subagent=sub)
            if cleaned != text:
                con.execute("UPDATE turns SET text=?, origin=? WHERE id=?", (cleaned, label, tid))
                con.execute("UPDATE sessions SET user_chars=user_chars+? WHERE session_key=?",
                            (len(cleaned) - len(text), key))
            elif label != origin:
                con.execute("UPDATE turns SET origin=? WHERE id=?", (label, tid))
        con.execute("PRAGMA user_version = 1")


def _upgrade_replies(con):
    """Separate old Codex selections in place, even with the source offloaded."""
    with con:
        con.execute("BEGIN IMMEDIATE")
        if con.execute("PRAGMA user_version").fetchone()[0] >= 2:
            return
        con.execute("ALTER TABLE turns ADD COLUMN reply TEXT")
        rows = con.execute("""
            SELECT id, session_key, text FROM turns WHERE role='user'
              AND session_key LIKE 'codex:%' AND text LIKE '# Response annotations:%'
        """).fetchall()
        for tid, key, text in rows:
            words, reply, _ = codex_request(text)
            if reply:
                con.execute("UPDATE turns SET text=?, reply=? WHERE id=?", (words, reply, tid))
                con.execute("UPDATE sessions SET user_chars=user_chars+? WHERE session_key=?",
                            (len(words) - len(text), key))
        # Older parsers discarded selections with files and Antigravity metadata.
        # Let the next local sync re-read these sources. Never hydrate here.
        con.execute("""
            UPDATE sources SET raw_mtime=-1 WHERE source_key IN (
                SELECT session_key FROM turns WHERE role='user' AND (
                    (session_key LIKE 'codex:%' AND origin='attachment' AND text LIKE '[Attached: %')
                    OR (session_key LIKE 'antigravity:%' AND (instr(text, '@[Quote]')
                        OR text LIKE '[Continuing Antigravity Desktop conversation %'))
                )
            )
        """)
        con.execute("PRAGMA user_version = 2")


def _source_current(con, source_key, raw_mtime, raw_size):
    row = con.execute(
        "SELECT raw_mtime, raw_size FROM sources WHERE source_key = ?",
        (source_key,),
    ).fetchone()
    if not row:
        return False
    if raw_size is not None and row["raw_size"] != raw_size:
        return False
    if raw_mtime is not None and row["raw_mtime"] is not None:
        if abs(float(row["raw_mtime"]) - float(raw_mtime)) > 0.01:
            return False
    return True


def upsert_session(con, source_key, session, turns):
    """Atomically replace one session's metadata + turns and record its source watermark."""
    skey = session["session_key"]
    for turn in turns:
        if turn["role"] == "user":
            if not turn.get("reply"):
                turn["text"], turn["origin"] = _user_turn(
                    turn["text"], turn["origin"], is_subagent=session.get("is_subagent")
                )
            elif session.get("is_subagent") and turn["origin"] in HUMAN_ORIGINS:
                turn["origin"] = "agent_brief"
            if session.get("cli_input") and turn["origin"] in HUMAN_ORIGINS:
                turn["origin"] = "cli_input"
    user_chars = sum(len(t["text"]) for t in turns if t["role"] == "user")
    asst_chars = sum(len(t["text"]) for t in turns if t["role"] == "assistant")

    # Delete existing turns first so FTS5 delete triggers run cleanly.
    con.execute("DELETE FROM turns WHERE session_key = ?", (skey,))
    con.execute(
        """
        INSERT INTO sessions (
            session_key, runtime, session_id, parent_id, is_subagent,
            title, project, cwd, git_branch, model,
            started_at, ended_at, archived, raw_path, raw_size,
            turn_count, user_chars, assistant_chars
        ) VALUES (
            :session_key, :runtime, :session_id, :parent_id, :is_subagent,
            :title, :project, :cwd, :git_branch, :model,
            :started_at, :ended_at, :archived, :raw_path, :raw_size,
            :turn_count, :user_chars, :assistant_chars
        )
        ON CONFLICT(session_key) DO UPDATE SET
            parent_id = COALESCE(excluded.parent_id, sessions.parent_id),
            is_subagent = excluded.is_subagent,
            title = COALESCE(NULLIF(NULLIF(excluded.title, ''), excluded.session_id), sessions.title),
            project = COALESCE(NULLIF(excluded.project, ''), sessions.project),
            cwd = COALESCE(NULLIF(excluded.cwd, ''), sessions.cwd),
            git_branch = COALESCE(NULLIF(excluded.git_branch, ''), sessions.git_branch),
            model = COALESCE(NULLIF(excluded.model, ''), sessions.model),
            started_at = COALESCE(excluded.started_at, sessions.started_at),
            ended_at = COALESCE(excluded.ended_at, sessions.ended_at),
            archived = excluded.archived,
            raw_path = COALESCE(excluded.raw_path, sessions.raw_path),
            raw_size = COALESCE(excluded.raw_size, sessions.raw_size),
            turn_count = excluded.turn_count,
            user_chars = excluded.user_chars,
            assistant_chars = excluded.assistant_chars
        """,
        {
            "session_key": skey,
            "runtime": session["runtime"],
            "session_id": session["session_id"],
            "parent_id": session.get("parent_id"),
            "is_subagent": 1 if session.get("is_subagent") else 0,
            "title": session.get("title") or "",
            "project": session.get("project") or "",
            "cwd": session.get("cwd") or "",
            "git_branch": session.get("git_branch") or "",
            "model": session.get("model") or "",
            "started_at": session.get("started_at"),
            "ended_at": session.get("ended_at"),
            "archived": 1 if session.get("archived") else 0,
            "raw_path": session.get("raw_path") or "",
            "raw_size": session.get("raw_size"),
            "turn_count": len(turns),
            "user_chars": user_chars,
            "assistant_chars": asst_chars,
        },
    )
    if turns:
        con.executemany(
            """
            INSERT INTO turns (
                session_key, seq, role, origin, timestamp, text, raw_path, byte_offset, byte_length, reply
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    skey,
                    idx,
                    t["role"],
                    t["origin"],
                    t.get("timestamp"),
                    t["text"],
                    t.get("raw_path") or session.get("raw_path") or "",
                    t.get("byte_offset"),
                    t.get("byte_length"),
                    _strip_b64(t.get("reply")),
                )
                for idx, t in enumerate(turns, 1)
            ],
        )
    con.execute(
        """
        INSERT INTO sources (source_key, runtime, raw_path, raw_mtime, raw_size, indexed_at, is_subagent)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(source_key) DO UPDATE SET
            raw_path = excluded.raw_path,
            raw_mtime = excluded.raw_mtime,
            raw_size = excluded.raw_size,
            indexed_at = excluded.indexed_at,
            is_subagent = excluded.is_subagent
        """,
        (
            source_key,
            session["runtime"],
            session.get("raw_path") or "",
            session.get("raw_mtime"),
            session.get("raw_size"),
            time.time(),
            1 if session.get("is_subagent") else 0,
        ),
    )
    save_jobs(con, {**session.get("jobs", {}), skey: session.get("job")})


# ---- Helpers' names ---------------------------------------------------------
# Apps file a helper under an id. Its parent gave the job a short name, and that
# name with the parent's title says what the helper was for.

INITIALS = {word.lower(): word for word in (
    "3D 3MF AI API BOM CAD CI CLI CO2 CPU CSS FDM GLB GPU HTML HUD iOS JSON LED MCP OCR "
    "PCB PCBA PDF PNG PSU QA SDK SQL STL SVG UI URL USB UX XLSX"
).split()}
COMPUTED_TASK_RE = re.compile(
    r"\A\[Workflow harness — computed task\].*?The computed task text follows:\s*", re.S
)


def _plain_job(name):
    """Say a name written for a machine (`seam_audit`, `check:wall-fit`) in words."""
    name = " ".join((name or "").split())
    if re.fullmatch(r"[\w:>→-]+", name):
        name = re.sub(r"(?<=[a-z])(\d+):", r" \1:", name)
        name = re.sub(r"->|→", " → ", name).replace(":", ": ")
        name = " ".join(INITIALS.get(word, word) for word in re.split(r"[\s_]+|(?<=\w)-(?=\w)", name.strip()))
    # `iOS` and a path keep their own first letter.
    return name[:1].upper() + name[1:] if re.match(r"[a-z][a-z0-9'’-]*[,:]?(?: |$)", name) else name


def save_jobs(con, jobs):
    named = [(key, plain) for key, name in jobs.items() if (plain := _plain_job(name))]
    if named:
        con.executemany(
            "INSERT INTO jobs VALUES (?, ?) ON CONFLICT(session_key) DO UPDATE SET name=excluded.name", named
        )


def _named(con):
    return {key for key, in con.execute("SELECT session_key FROM jobs")}


def _name_line(text, limit=80):
    """The first line of a title or a brief, ended at a whole word."""
    line = " ".join(re.sub(r"^#+\s", "", (text or "").strip()).partition("\n")[0].split())
    return line if len(line) <= limit else line[:limit + 1].rsplit(" ", 1)[0].rstrip(" ,;:—–-(") + "…"


def _own_sentences(con, keys):
    """The first thing each helper was told that the others of its parent were not."""
    told = {}
    for key in keys:
        briefs = [text for text, in con.execute(
            "SELECT text FROM turns WHERE session_key=? AND role='user' ORDER BY seq LIMIT 2", (key,)
        ) if not text.startswith("[Workflow harness — user request]")]
        text = COMPUTED_TASK_RE.sub("", briefs[0]) if briefs else ""
        told[key] = [part for part in (raw.strip(" \t*#>-") for raw in re.split(r"(?<=[.!?])\s|\n", text)) if part]
    shared = Counter(part for parts in told.values() for part in set(parts))
    return {key: _name_line(next((p for p in parts if shared[p] == 1), parts[0]).rstrip("."))
            for key, parts in told.items() if parts}


def name_helpers(con):
    """Title each helper “its job · its parent's title”.

    Rebuilding from both names follows a parent that was renamed. Reading is cheap
    enough for every lookup, and only a changed title is written.
    """
    rows = {row["session_key"]: row for row in con.execute("""
        SELECT s.session_key, s.title, j.name AS job, p.session_key AS parent,
               CASE WHEN p.title <> p.session_id THEN trim(p.title) END AS parent_title
          FROM sessions s
          LEFT JOIN jobs j USING(session_key)
          LEFT JOIN sessions p ON p.session_key = s.runtime || ':' || s.parent_id
         WHERE s.is_subagent
    """)}
    jobs = {key: row["job"] for key, row in rows.items()}
    unnamed, twins = {}, {}
    for key, job in jobs.items():
        if not job:
            unnamed.setdefault(rows[key]["parent"], []).append(key)
    for keys in unnamed.values():
        jobs.update(_own_sentences(con, keys))
    for key, job in jobs.items():
        if job and rows[key]["parent"]:
            twins.setdefault((rows[key]["parent"], job), []).append(key)
    for keys in twins.values():
        if len(keys) > 1:
            began = {key: con.execute(
                "SELECT COALESCE(MIN(timestamp), '') FROM turns WHERE session_key=?", (key,)
            ).fetchone()[0] for key in keys}
            for n, key in enumerate(sorted(keys, key=lambda k: (began[k], k))[1:], 2):
                jobs[key] += f" ({n})"

    def title(key, below=()):
        parent, below = rows[key]["parent"], (*below, key)
        if parent not in rows:
            above = _name_line(rows[key]["parent_title"])
        else:
            above = title(parent, below) if parent not in below else ""
        return " · ".join(filter(None, (jobs[key], above)))

    changed = [(name, key) for key, row in rows.items() if (name := title(key)) and name != row["title"]]
    if changed:
        con.executemany("UPDATE sessions SET title=? WHERE session_key=?", changed)
    return len(changed)


# ---- Claude Code parser -----------------------------------------------------


def load_claude_desktop_meta():
    """Map cliSessionId -> {title, cwd, archived, created_at, last_activity} from local_*.json."""
    meta = {}
    if not CLAUDE_APP_SESSIONS.is_dir():
        return meta
    for p in CLAUDE_APP_SESSIONS.glob("*/*/local_*.json"):
        try:
            rec = json.loads(p.read_text(errors="replace"))
        except (OSError, ValueError):
            continue
        cid = rec.get("cliSessionId")
        if not cid:
            continue
        meta[cid] = {
            "title": (rec.get("title") or "").strip(),
            "cwd": rec.get("cwd") or "",
            "archived": bool(rec.get("isArchived")),
            "created_at": _iso_from_epoch(rec.get("createdAt")),
            "last_activity": _iso_from_epoch(rec.get("lastActivityAt")),
        }
    return meta


def _summarize_claude_tool_use(block):
    name = block.get("name") or "tool"
    inp = block.get("input") if isinstance(block.get("input"), dict) else {}
    if name in ("Bash", "bash", "run_command"):
        cmd = inp.get("command") or inp.get("CommandLine") or ""
        return f"{name}: {_trunc(str(cmd), 220)}" if cmd else name
    for k in ("file_path", "path", "Path", "TargetFile", "pattern", "query", "url", "description", "prompt"):
        if inp.get(k):
            return f"{name}: {_trunc(str(inp[k]), 200)}"
    return name


def _extract_wrap_up_actions(blocks):
    """Collect button messages offered by mcp__ccd_turn__wrap_up so clicks are flagged."""
    out = set()
    for b in blocks:
        if not isinstance(b, dict) or b.get("type") != "tool_use":
            continue
        if "wrap_up" not in (b.get("name") or ""):
            continue
        inp = b.get("input") or {}
        actions = inp.get("actions") if isinstance(inp, dict) else None
        if isinstance(actions, list):
            for a in actions:
                if isinstance(a, dict):
                    for k in ("message", "prompt", "label", "text"):
                        v = a.get(k)
                        if isinstance(v, str) and v.strip():
                            out.add(_norm(v))
    return out


def _clean_claude_user(obj, raw_text, *, is_subagent=False, wrap_up_actions=None):
    """Return (cleaned_text, origin) or ('', '') if noise/tool_result."""
    if "toolUseResult" in obj:
        return "", ""
    if obj.get("isSidechain") and not is_subagent:
        return "", ""
    text = SYSTEM_REMINDER_RE.sub("", raw_text or "").strip()
    text = _strip_b64(text)
    if not text:
        return "", ""
    if obj.get("isMeta"):
        if BARE_COMMAND_RE.match(text):
            return text, "human"
        return "", ""
    if text.startswith(CLAUDE_DROP_PREFIXES):
        return "", ""
    if text.startswith(RELAY_PREFIXES):
        return text, "relay"
    cmd_name = COMMAND_NAME_RE.search(text)
    if cmd_name:
        cmd_args = COMMAND_ARGS_RE.search(text)
        rendered = f"{cmd_name.group(1)} {cmd_args.group(1) if cmd_args else ''}".strip()
        origin = "relay" if cmd_name.group(1).strip() in ("/relay", "/relay-send") else "human"
        return rendered, origin
    cleaned = ATTACH_MARK_RE.sub("", text).strip()
    if not cleaned:
        return "", ""
    if wrap_up_actions and _norm(cleaned) in wrap_up_actions:
        return cleaned, "wrap_up_button"
    return cleaned, "human"


def _claude_job(path):
    """Newer versions keep the name a helper was given in a small file beside its transcript."""
    note = Path(path).with_suffix(".meta.json")
    if is_dataless(note):
        return None
    try:
        return json.loads(note.read_text()).get("description")
    except (OSError, ValueError, AttributeError):
        return None


def _claude_jobs(obj, calls):
    """Pair the names in a parent's Agent calls with the helper ids in their results."""
    msg = obj.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
    for b in blocks:
        if b.get("type") == "tool_use" and b.get("name") in ("Agent", "Task") and isinstance(b.get("input"), dict):
            calls[b.get("id")] = b["input"].get("description")
    result = obj.get("toolUseResult")
    if isinstance(result, dict) and result.get("agentId"):
        name = result.get("description") or next(
            (calls[b.get("tool_use_id")] for b in blocks if b.get("tool_use_id") in calls), None)
        return {result["agentId"]: name}
    # A helper sent to the background reports by id and name when it finishes.
    note = obj.get("content") if isinstance(obj.get("content"), str) else content
    if isinstance(note, str) and note.startswith("<task-notification>"):
        return dict(CLAUDE_NOTE_RE.findall(note))
    return {}


def parse_claude_jsonl(path, desktop_meta=None, *, is_subagent=False, parent_id=None, project_hint=""):
    """Parse one local Claude Code .jsonl file (main session or subagent)."""
    real = os.path.realpath(path)
    st = os.lstat(real)
    if getattr(st, "st_flags", 0) & SF_DATALESS:
        raise RuntimeError(f"Refusing to read dataless iCloud file: {path}")

    p = Path(path)
    stem = p.stem
    if is_subagent:
        session_id = f"{parent_id}/{stem}" if parent_id else stem
    else:
        session_id = stem

    meta = (desktop_meta or {}).get(parent_id if is_subagent else stem, {})
    title = meta.get("title") or ""
    cwd = meta.get("cwd") or ""
    git_branch = ""
    model = ""
    archived = meta.get("archived", False)
    started_at = meta.get("created_at")
    ended_at = meta.get("last_activity")

    turns = []
    calls, jobs = {}, {}
    pending_qop_norm = None
    queued_turn = None
    last_wrap_up = set()
    first_user_seen = False

    with open(real, "rb") as fh:
        while True:
            offset = fh.tell()
            raw_line = fh.readline()
            if not raw_line:
                break
            length = len(raw_line)
            line = raw_line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue

            for agent, name in _claude_jobs(obj, calls).items():
                jobs[f"claude:{parent_id if is_subagent else stem}/agent-{agent}"] = name
            obj = claude_midturn(obj)
            ts = _iso_from_epoch(obj.get("timestamp"))
            if ts:
                if not started_at or ts < started_at:
                    started_at = ts
                if not ended_at or ts > ended_at:
                    ended_at = ts
            if not cwd and isinstance(obj.get("cwd"), str) and obj["cwd"]:
                cwd = obj["cwd"]
            if not git_branch and isinstance(obj.get("gitBranch"), str) and obj["gitBranch"]:
                git_branch = obj["gitBranch"]

            otype = obj.get("type")
            if otype in ("custom-title", "ai-title"):
                cand = (obj.get("customTitle") or obj.get("aiTitle") or obj.get("title") or "").strip()
                if cand and (otype == "custom-title" or not title):
                    title = cand
                continue

            if otype == "queue-operation":
                if obj.get("operation") != "enqueue":
                    continue
                content = obj.get("content")
                if isinstance(content, str):
                    raw_text = content
                elif isinstance(content, list):
                    raw_text = "\n\n".join(
                        b.get("text", "") for b in content
                        if isinstance(b, dict) and b.get("type") == "text"
                    )
                else:
                    continue
                cleaned, origin = _clean_claude_user(
                    {}, raw_text, is_subagent=is_subagent, wrap_up_actions=last_wrap_up
                )
                if not cleaned:
                    continue
                if origin == "human":
                    origin = "agent_brief" if (is_subagent and not first_user_seen) else "queue_op"
                first_user_seen = True
                pending_qop_norm = _norm(cleaned)
                last_wrap_up = set()
                turns.append({
                    "role": "user",
                    "origin": origin,
                    "timestamp": ts,
                    "text": cleaned,
                    "raw_path": str(real),
                    "byte_offset": offset,
                    "byte_length": length,
                })
                queued_turn = turns[-1]
                continue

            if otype == "user":
                msg = obj.get("message") or {}
                content = msg.get("content")
                if isinstance(content, str):
                    raw_text = content
                elif isinstance(content, list):
                    raw_text = "\n\n".join(
                        b.get("text", "") for b in content
                        if isinstance(b, dict) and b.get("type") == "text"
                    )
                else:
                    raw_text = ""
                # Enqueue carries bare text. The delivery record identifies scheduled and synthetic inputs.
                if (obj.get("turnOrigin") in ("scheduled", "host_synthetic", "auto_continuation")
                        or obj.get("wakeupSource") == "schedule_wakeup"):
                    if queued_turn and pending_qop_norm == _norm(raw_text):
                        queued_turn["origin"] = "system"
                        pending_qop_norm = None
                    continue
                cleaned, origin = _clean_claude_user(
                    obj, raw_text, is_subagent=is_subagent, wrap_up_actions=last_wrap_up
                )
                if not cleaned:
                    continue
                if pending_qop_norm is not None and _norm(cleaned) == pending_qop_norm:
                    pending_qop_norm = None
                    continue
                pending_qop_norm = None
                last_wrap_up = set()
                if is_subagent and not first_user_seen and origin == "human":
                    origin = "agent_brief"
                first_user_seen = True
                turns.append({
                    "role": "user",
                    "origin": origin,
                    "timestamp": ts,
                    "text": cleaned,
                    "raw_path": str(real),
                    "byte_offset": offset,
                    "byte_length": length,
                })
                continue

            if otype == "assistant":
                pending_qop_norm = None
                msg = obj.get("message") or {}
                m_val = msg.get("model")
                if isinstance(m_val, str) and m_val and m_val != "<synthetic>":
                    model = m_val
                content = msg.get("content")
                text_parts = []
                tool_summaries = []
                if isinstance(content, str):
                    if content.strip():
                        text_parts.append(content.strip())
                elif isinstance(content, list):
                    wrap_actions = _extract_wrap_up_actions(content)
                    if wrap_actions:
                        last_wrap_up = wrap_actions
                    for b in content:
                        if not isinstance(b, dict):
                            continue
                        btype = b.get("type")
                        if btype == "text" and b.get("text"):
                            text_parts.append(b["text"].strip())
                        elif btype == "tool_use":
                            tool_summaries.append(_summarize_claude_tool_use(b))
                vis = "\n\n".join(t for t in text_parts if t).strip()
                if vis:
                    turns.append({
                        "role": "assistant",
                        "origin": "assistant",
                        "timestamp": ts,
                        "text": _strip_b64(vis),
                        "raw_path": str(real),
                        "byte_offset": offset,
                        "byte_length": length,
                    })
                if tool_summaries:
                    turns.append({
                        "role": "tool_summary",
                        "origin": "tool",
                        "timestamp": ts,
                        "text": "\n".join(tool_summaries),
                        "raw_path": str(real),
                        "byte_offset": offset,
                        "byte_length": length,
                    })

    if not started_at:
        started_at = _iso_from_epoch(getattr(st, "st_birthtime", None) or st.st_mtime)
    if not ended_at:
        ended_at = _iso_from_epoch(st.st_mtime)

    project = _project_from_cwd(cwd) or _project_from_claude_dir(project_hint)
    if is_subagent or not title:
        title = session_id

    if not archived and str(real).startswith(str(AGENT_TRANSCRIPTS)):
        archived = True

    session = {
        "session_key": f"claude:{session_id}",
        "runtime": "claude",
        "session_id": session_id,
        "parent_id": parent_id if is_subagent else None,
        "is_subagent": is_subagent,
        "title": title,
        "job": _claude_job(path) if is_subagent else None,
        "jobs": jobs,
        "project": project,
        "cwd": cwd,
        "git_branch": git_branch,
        "model": model,
        "started_at": started_at,
        "ended_at": ended_at,
        "archived": archived,
        "raw_path": str(real),
        "raw_mtime": st.st_mtime,
        "raw_size": st.st_size,
    }
    return session, turns


def discover_claude_files(*, local_only=False):
    """Find every unique Claude .jsonl across ~/.claude/projects AND iCloud Agent transcripts
    (catching the 1,036 orphaned subagents whose local symlinks were pruned).
    Returns list of dicts: {source_key, path, real_path, is_subagent, parent_id, project_dir, dataless, mtime, size}.
    """
    seen_real = {}
    roots = [CLAUDE_PROJECTS]
    if not local_only:
        roots.append(AGENT_TRANSCRIPTS / "claude" / "projects")
    for root in roots:
        if not root.is_dir():
            continue
        for proj_dir in sorted(root.iterdir()):
            if proj_dir.is_symlink() or not proj_dir.is_dir():
                continue
            for dirpath, dirs, names in os.walk(proj_dir):
                dirs[:] = [d for d in dirs if d not in ("tool-results", "memory")]
                for name in names:
                    if not name.endswith(".jsonl") or name == "journal.jsonl":
                        continue
                    p = Path(dirpath) / name
                    try:
                        if local_only and p.is_symlink():
                            continue
                        real = os.path.realpath(p)
                        st = os.lstat(real)
                    except OSError:
                        continue
                    if real in seen_real:
                        continue
                    rel = p.relative_to(proj_dir)
                    parts = rel.parts
                    is_sub = "subagents" in parts
                    parent_id = None
                    if is_sub:
                        for part in parts:
                            if UUID_RE.fullmatch(part):
                                parent_id = part
                                break
                    stem = p.stem
                    sid = f"{parent_id}/{stem}" if (is_sub and parent_id) else stem
                    seen_real[real] = {
                        "source_key": f"claude:{sid}",
                        "path": str(p),
                        "real_path": real,
                        "is_subagent": is_sub,
                        "parent_id": parent_id,
                        "project_dir": proj_dir.name,
                        "dataless": bool(getattr(st, "st_flags", 0) & SF_DATALESS),
                        "mtime": st.st_mtime,
                        "size": st.st_size,
                    }
    return list(seen_real.values())


def ingest_claude(con, *, force=False, recent=False):
    desktop_meta = None
    indexed = skipped = dataless = failed = 0
    items, named = discover_claude_files(local_only=recent), _named(con)
    with con:
        save_jobs(con, {item["source_key"]: _claude_job(item["path"]) for item in items
                        if item["is_subagent"] and item["source_key"] not in named})
    for item in items:
        if item["dataless"]:
            dataless += 1
            continue
        if not force and _source_current(con, item["source_key"], item["mtime"], item["size"]):
            skipped += 1
            continue
        try:
            if desktop_meta is None:
                desktop_meta = load_claude_desktop_meta()
            session, turns = parse_claude_jsonl(
                item["path"], desktop_meta, is_subagent=item["is_subagent"],
                parent_id=item["parent_id"], project_hint=item["project_dir"],
            )
            with con:
                upsert_session(con, item["source_key"], session, turns)
            indexed += 1
        except Exception as exc:
            failed += 1
            sys.stderr.write(f"warn: claude {item['path']}: {exc}\n")
    return {"indexed": indexed, "skipped": skipped, "dataless_pending": dataless, "failed": failed}


# ---- Codex parser (local SQLite + single-file rollout) ----------------------


def _clean_codex_user(text, *, is_subagent=False):
    text = (text or "").strip()
    if not text or text.startswith(CODEX_DROP_PREFIXES):
        return "", "", None
    if text.startswith(RELAY_PREFIXES):
        return _strip_b64(text), "relay", None
    words, reply, files = codex_request(text)
    origin = "agent_brief" if is_subagent else "attachment" if files else "human"
    return _strip_b64(words), origin, reply


def _summarize_codex_item(itype, item):
    if itype == "commandExecution":
        cmd = item.get("command") or ""
        ec = item.get("exitCode")
        suffix = f" [exit {ec}]" if ec is not None else ""
        return f"cmd{suffix}: {_trunc(str(cmd), 220)}"
    if itype == "fileChange":
        changes = item.get("changes") or []
        parts = []
        for c in changes[:10]:
            if isinstance(c, dict):
                kind = c.get("kind") or "edit"
                path = c.get("path") or ""
                if path:
                    parts.append(f"{kind}:{path}")
        if len(changes) > 10:
            parts.append(f"+{len(changes) - 10} more")
        return "files: " + ", ".join(parts) if parts else ""
    if itype == "mcpToolCall":
        srv = item.get("server") or "mcp"
        tool = item.get("tool") or ""
        return f"mcp:{srv}.{tool}" if tool else f"mcp:{srv}"
    if itype == "webSearch":
        q = item.get("query") or ""
        return f"webSearch: {_trunc(str(q), 200)}" if q else "webSearch"
    if itype == "imageView":
        p = item.get("path") or ""
        return f"imageView: {p}" if p else ""
    return ""


def _codex_spawn(source):
    """A helper thread's (parent thread, job name)."""
    if isinstance(source, str) and source.startswith("{"):
        try:
            source = json.loads(source)
        except ValueError:
            return None, None
    if isinstance(source, dict):
        agent = source.get("subagent")
        if isinstance(agent, dict) and isinstance(agent.get("thread_spawn"), dict):
            spawn = agent["thread_spawn"]
            # /root/seam_audit/wall_fit is the job wall_fit under seam_audit.
            return spawn.get("parent_thread_id"), (spawn.get("agent_path") or "").rpartition("/")[2]
    return None, None


def ingest_codex_sqlite(con, *, force=False, recent=False):
    """Incrementally index ALL Codex threads from local state_5.sqlite + thread_history_1.sqlite.
    Zero iCloud downloads!
    """
    state_db = CODEX_HOME / "state_5.sqlite"
    hist_db = CODEX_HOME / "thread_history_1.sqlite"
    if not hist_db.is_file():
        return {"indexed": 0, "skipped": 0}

    # Load titles from session_index.jsonl as secondary title fallback
    idx_titles = {}
    sidx = CODEX_HOME / "session_index.jsonl"
    if sidx.is_file():
        for line in sidx.read_text(errors="replace").splitlines():
            try:
                o = json.loads(line)
                if o.get("id") and o.get("thread_name"):
                    idx_titles[o["id"]] = o["thread_name"]
            except ValueError:
                pass

    threads_meta = {}
    parent_map = {}
    if state_db.is_file():
        scon = sqlite3.connect(f"file:{state_db}?mode=ro", uri=True, timeout=5.0)
        scon.row_factory = sqlite3.Row
        try:
            for row in scon.execute(
                """
                SELECT id, rollout_path, created_at, updated_at, source, cwd,
                       title, name, model, reasoning_effort, git_branch, archived
                  FROM threads
                """
            ):
                threads_meta[row["id"]] = dict(row)
            try:
                for row in scon.execute(
                    "SELECT parent_thread_id, child_thread_id FROM thread_spawn_edges"
                ):
                    parent_map[row["child_thread_id"]] = row["parent_thread_id"]
            except sqlite3.Error:
                pass
        finally:
            scon.close()

    hcon = sqlite3.connect(f"file:{hist_db}?mode=ro", uri=True, timeout=10.0)
    hcon.row_factory = sqlite3.Row
    indexed = skipped = 0
    try:
        # Checking the entire multi-GB item history on each search defeats the index.
        # Reconcile all counts hourly, and check live, new and changed threads on lookup.
        if recent and threads_meta and not force:
            known = dict(con.execute(
                "SELECT substr(source_key,7), raw_mtime FROM sources WHERE runtime='codex'"
            ))
            todo = {tid for tid, tm in threads_meta.items()
                    if not tm["archived"] or tm["updated_at"] != known.get(tid)}
            try:
                todo.update(tid for tid, in hcon.execute(
                    "SELECT thread_id FROM thread_history_projection_state"
                ) if tid not in known)
            except sqlite3.OperationalError:
                pass
            counts = {tid: hcon.execute("SELECT COUNT(*) FROM thread_items WHERE thread_id=?",
                                        (tid,)).fetchone()[0] for tid in todo}
        else:
            counts = dict(hcon.execute("SELECT thread_id, COUNT(*) FROM thread_items GROUP BY thread_id"))

        named = _named(con)
        with con:
            save_jobs(con, {f"codex:{tid}": _codex_spawn(tm["source"])[1]
                            for tid, tm in threads_meta.items() if f"codex:{tid}" not in named})

        # A prior parser could omit image-only inputs even at the correct item count.
        missing_inputs = set()
        if not recent and not force:
            indexed_inputs = dict(con.execute("""
                SELECT substr(session_key,7), COUNT(*) FROM turns
                 WHERE role='user' AND session_key LIKE 'codex:%' GROUP BY session_key
            """))
            missing_inputs = {tid for tid, n in hcon.execute("""
                SELECT thread_id, COUNT(*) FROM thread_items WHERE item_type='userMessage' GROUP BY thread_id
            """) if n > indexed_inputs.get(tid, 0)}

        for tid, icount in sorted(counts.items()):
            if icount == 0:
                continue
            tm = threads_meta.get(tid, {})
            updated = tm.get("updated_at")
            if not updated:
                updated = (hcon.execute(
                    "SELECT MAX(created_at_ms) FROM thread_items WHERE thread_id=?", (tid,)
                ).fetchone()[0] or 0) / 1000.0
            source_key = f"codex:{tid}"
            if not force and tid not in missing_inputs and _source_current(con, source_key, updated, icount):
                skipped += 1
                continue

            spawned_by, job = _codex_spawn(tm.get("source"))
            parent_id = parent_map.get(tid) or spawned_by
            is_sub = bool(parent_id)

            rollout_path = tm.get("rollout_path") or ""
            if rollout_path and os.path.islink(rollout_path):
                rollout_path = os.path.realpath(rollout_path)

            try:
                turn_offsets = dict(hcon.execute(
                    "SELECT turn_id, rollout_byte_offset FROM thread_turns WHERE thread_id=?", (tid,)
                ))
            except sqlite3.OperationalError:
                turn_offsets = {}
            rows = hcon.execute(
                """
                SELECT turn_id, item_type, created_at_ms, item_json
                  FROM thread_items
                 WHERE thread_id = ?
                   AND item_type IN (
                       'userMessage', 'agentMessage',
                       'commandExecution', 'fileChange', 'mcpToolCall', 'webSearch', 'imageView'
                   )
                 ORDER BY rollout_ordinal ASC
                """,
                (tid,),
            )

            turns = []
            pending_tools = []
            pending_tool_ts = None
            pending_tool_off = None
            started_at = _iso_from_epoch(tm.get("created_at"))
            ended_at = _iso_from_epoch(tm.get("updated_at"))
            first_user_seen = False

            def flush_tools():
                nonlocal pending_tools, pending_tool_ts, pending_tool_off
                if pending_tools:
                    turns.append({
                        "role": "tool_summary",
                        "origin": "tool",
                        "timestamp": pending_tool_ts,
                        "text": "\n".join(pending_tools[:40])
                        + (f"\n[+{len(pending_tools) - 40} more actions]" if len(pending_tools) > 40 else ""),
                        "raw_path": rollout_path or str(hist_db),
                        "byte_offset": pending_tool_off,
                        "byte_length": None,
                    })
                    pending_tools = []
                    pending_tool_ts = None
                    pending_tool_off = None

            for row in rows:
                itype = row["item_type"]
                ts = _iso_from_epoch(row["created_at_ms"])
                if ts:
                    if not started_at or ts < started_at:
                        started_at = ts
                    if not ended_at or ts > ended_at:
                        ended_at = ts
                off = turn_offsets.get(row["turn_id"])
                try:
                    item = json.loads(row["item_json"])
                except ValueError:
                    continue

                if itype == "userMessage":
                    flush_tools()
                    parts = item.get("content") or []
                    text_chunks = [
                        p.get("text", "")
                        for p in parts
                        if isinstance(p, dict) and p.get("type") == "text" and p.get("text")
                    ]
                    has_img = any(
                        isinstance(p, dict) and p.get("type") in ("image", "localImage")
                        for p in parts
                    )
                    raw_text = "\n\n".join(text_chunks).strip()
                    cleaned, origin, reply = _clean_codex_user(
                        raw_text, is_subagent=(is_sub and not first_user_seen)
                    )
                    if has_img and not (cleaned or reply):
                        cleaned, origin = "[Attached image]", "attachment"
                    if has_img and origin == "human":
                        origin = "attachment"
                    if not (cleaned or reply):
                        continue
                    first_user_seen = True
                    turns.append({
                        "role": "user",
                        "origin": origin,
                        "timestamp": ts,
                        "reply": reply,
                        "text": cleaned,
                        "raw_path": rollout_path or str(hist_db),
                        "byte_offset": off,
                        "byte_length": None,
                    })
                elif itype == "agentMessage":
                    flush_tools()
                    text = _strip_b64((item.get("text") or "").strip())
                    if not text:
                        continue
                    turns.append({
                        "role": "assistant",
                        "origin": "assistant",
                        "timestamp": ts,
                        "text": text,
                        "raw_path": rollout_path or str(hist_db),
                        "byte_offset": off,
                        "byte_length": None,
                    })
                else:
                    summary = _summarize_codex_item(itype, item)
                    if summary:
                        if pending_tool_ts is None:
                            pending_tool_ts = ts
                            pending_tool_off = off
                        pending_tools.append(summary)
            flush_tools()

            title = (tm.get("name") or tm.get("title") or idx_titles.get(tid) or "").strip()
            cwd = tm.get("cwd") or ""
            model = tm.get("model") or ""
            effort = tm.get("reasoning_effort") or ""
            if model and effort:
                model = f"{model} ({effort})"
            session = {
                "session_key": source_key,
                "runtime": "codex",
                "session_id": tid,
                "parent_id": parent_id,
                "is_subagent": is_sub,
                "title": tid if is_sub else title or tid,
                "job": title or job if is_sub else None,
                "project": _project_from_cwd(cwd),
                "cwd": cwd,
                "git_branch": tm.get("git_branch") or "",
                "model": model,
                "started_at": started_at,
                "ended_at": ended_at,
                "archived": bool(tm.get("archived", True)),
                "raw_path": rollout_path or str(hist_db),
                "raw_mtime": updated,
                "raw_size": icount,
            }
            upsert_session(con, source_key, session, turns)
            indexed += 1
            if indexed % 50 == 0:
                con.commit()
        con.commit()
    finally:
        hcon.close()
    return {"indexed": indexed, "skipped": skipped}


def parse_codex_rollout(path):
    """Parse one local Codex rollout (.jsonl or .jsonl.zst), used by offload pre-evict hook."""
    real = os.path.realpath(path)
    st = os.lstat(real)
    if getattr(st, "st_flags", 0) & SF_DATALESS:
        raise RuntimeError(f"Refusing to read dataless iCloud file: {path}")

    m = UUID_RE.findall(os.path.basename(real))
    tid = m[-1] if m else Path(real).stem
    parent_id = job = None
    cwd = ""
    model = ""
    started_at = ended_at = None
    turns = []
    pending_tools = []
    pending_ts = None
    pending_off = None

    def flush_tools():
        nonlocal pending_tools, pending_ts, pending_off
        if pending_tools:
            turns.append({
                "role": "tool_summary",
                "origin": "tool",
                "timestamp": pending_ts,
                "text": "\n".join(pending_tools[:40]),
                "raw_path": real,
                "byte_offset": pending_off,
                "byte_length": None,
            })
            pending_tools = []
            pending_ts = pending_off = None

    def iter_lines_with_offset():
        if real.endswith(".zst"):
            zstd = shutil.which("zstd") or "/opt/homebrew/bin/zstd"
            proc = subprocess.Popen([zstd, "-dc", real], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                assert proc.stdout is not None
                for raw in proc.stdout:
                    yield None, len(raw), raw
            finally:
                if proc.stdout:
                    proc.stdout.close()
                proc.wait()
        else:
            with open(real, "rb") as fh:
                while True:
                    off = fh.tell()
                    raw = fh.readline()
                    if not raw:
                        break
                    yield off, len(raw), raw

    for offset, length, raw in iter_lines_with_offset():
        line = raw.strip()
        if not line:
            continue
        try:
            obj = json.loads(line.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        ts = _iso_from_epoch(obj.get("timestamp"))
        if ts:
            if not started_at or ts < started_at:
                started_at = ts
            if not ended_at or ts > ended_at:
                ended_at = ts
        otype = obj.get("type")
        payload = obj.get("payload") or {}
        if otype == "session_meta":
            tid = payload.get("id") or tid
            cwd = payload.get("cwd") or cwd
            parent_id, job = _codex_spawn(payload.get("source"))
            continue
        if otype == "turn_context":
            model = payload.get("model") or model
            cwd = payload.get("cwd") or cwd
            continue
        if otype != "response_item":
            continue
        ptype = payload.get("type")
        if ptype == "message":
            role = payload.get("role")
            parts = payload.get("content") or []
            raw_text = "\n\n".join(
                p.get("text") or p.get("input_text") or p.get("output_text") or ""
                for p in parts
                if isinstance(p, dict)
            ).strip()
            if role == "user":
                flush_tools()
                cleaned, origin, reply = _clean_codex_user(raw_text, is_subagent=bool(parent_id))
                if not (cleaned or reply) and any(isinstance(p, dict) and p.get("type") == "input_image" for p in parts):
                    cleaned, origin = "[Attached image]", "attachment"
                if cleaned or reply:
                    turns.append({
                        "role": "user",
                        "origin": origin,
                        "timestamp": ts,
                        "reply": reply,
                        "text": cleaned,
                        "raw_path": real,
                        "byte_offset": offset,
                        "byte_length": length,
                    })
            elif role == "assistant":
                flush_tools()
                if raw_text:
                    turns.append({
                        "role": "assistant",
                        "origin": "assistant",
                        "timestamp": ts,
                        "text": _strip_b64(raw_text),
                        "raw_path": real,
                        "byte_offset": offset,
                        "byte_length": length,
                    })
        elif ptype in ("function_call", "custom_tool_call"):
            tname = payload.get("name") or ptype
            args = _trunc(str(payload.get("arguments") or payload.get("input") or ""), 180)
            if pending_ts is None:
                pending_ts, pending_off = ts, offset
            pending_tools.append(f"{tname}: {args}" if args else tname)
    flush_tools()

    session = {
        "session_key": f"codex:{tid}",
        "runtime": "codex",
        "session_id": tid,
        "parent_id": parent_id,
        "is_subagent": bool(parent_id),
        "title": tid,
        "job": job,
        "project": _project_from_cwd(cwd),
        "cwd": cwd,
        "git_branch": "",
        "model": model,
        "started_at": started_at or _iso_from_epoch(st.st_mtime),
        "ended_at": ended_at or _iso_from_epoch(st.st_mtime),
        "archived": True,
        "raw_path": real,
        "raw_mtime": st.st_mtime,
        "raw_size": st.st_size,
    }
    return session, turns


# ---- Antigravity parser (local JSONL + local conversations_fts fallback) ----


AGY_SYNTHETIC_APPROVAL_RE = re.compile(
    r"^(?:Comments on artifact URI:\s*\S+\s*)?The user has approved this document\.?$",
    re.I | re.S,
)


def _clean_agy_user(content):
    if not isinstance(content, str) or not content.strip():
        return "", ""
    m = AGY_USER_REQUEST_RE.search(content)
    text = m.group(1) if m else AGY_WRAPPER_RE.sub("", content)
    text = SYSTEM_REMINDER_RE.sub("", text).strip()
    if not text or AGY_SYNTHETIC_APPROVAL_RE.match(text):
        return "", ""
    if text.startswith(RELAY_PREFIXES):
        return text, "relay"
    return text, "human"


def _agy_workspace_cwd(raw):
    if not raw:
        return ""
    s = str(raw).strip()
    if s.startswith("["):
        try:
            arr = json.loads(s)
            s = arr[0] if arr else ""
        except ValueError:
            pass
    if s.startswith("file://"):
        from urllib.parse import unquote, urlparse
        s = unquote(urlparse(s).path)
    return s


def parse_antigravity_jsonl(path, conv_id=None, summary_meta=None):
    real = os.path.realpath(path)
    st = os.lstat(real)
    if getattr(st, "st_flags", 0) & SF_DATALESS:
        raise RuntimeError(f"Refusing to read dataless iCloud file: {path}")

    if not conv_id:
        for part in Path(path).parts:
            if UUID_RE.fullmatch(part):
                conv_id = part
                break
    conv_id = conv_id or Path(path).stem
    meta = summary_meta or {}
    parent_id = meta.get("parent_conversation_id") or None
    is_sub = _agy_is_agent(meta)

    turns = []
    model = ""
    started_at = ended_at = None

    with open(real, "rb") as fh:
        while True:
            offset = fh.tell()
            raw_line = fh.readline()
            if not raw_line:
                break
            length = len(raw_line)
            line = raw_line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            ts = _iso_from_epoch(rec.get("created_at"))
            if ts:
                if not started_at or ts < started_at:
                    started_at = ts
                if not ended_at or ts > ended_at:
                    ended_at = ts
            kind = rec.get("type")
            if kind == "USER_INPUT":
                content = rec.get("content") or ""
                cleaned, origin = _clean_agy_user(content)
                cleaned, reply = antigravity_request(content, cleaned)
                media = rec.get("media") or []
                media_names = [
                    os.path.basename(m.get("uri") or "")
                    for m in media
                    if isinstance(m, dict) and m.get("uri")
                ]
                if media_names:
                    prefix = f"[Attached: {', '.join(media_names)}]"
                    cleaned = f"{prefix}\n\n{cleaned}" if cleaned else prefix
                    if reply:
                        reply = f"{prefix}\n\n{reply}"
                    if origin == "human":
                        origin = "attachment"
                if not cleaned:
                    continue
                if is_sub and origin in HUMAN_ORIGINS:
                    origin = "agent_brief"
                turns.append({
                    "role": "user",
                    "origin": origin or "human",
                    "timestamp": ts,
                    "reply": reply,
                    "text": cleaned,
                    "raw_path": real,
                    "byte_offset": offset,
                    "byte_length": length,
                })
            elif kind == "PLANNER_RESPONSE":
                if isinstance(rec.get("model"), str) and rec["model"]:
                    model = rec["model"]
                content = (rec.get("content") or "").strip()
                if content:
                    turns.append({
                        "role": "assistant",
                        "origin": "assistant",
                        "timestamp": ts,
                        "text": _strip_b64(content),
                        "raw_path": real,
                        "byte_offset": offset,
                        "byte_length": length,
                    })
                tcalls = rec.get("tool_calls") or []
                if isinstance(tcalls, list) and tcalls:
                    summaries = []
                    for tc in tcalls:
                        if not isinstance(tc, dict):
                            continue
                        tname = tc.get("name") or "tool"
                        args = tc.get("arguments") or tc.get("args") or {}
                        detail = ""
                        if isinstance(args, dict):
                            for k in ("CommandLine", "Path", "Query", "Url", "Prompt", "Role"):
                                if args.get(k):
                                    detail = _trunc(str(args[k]), 200)
                                    break
                        elif isinstance(args, str) and args:
                            detail = _trunc(args, 180)
                        summaries.append(f"{tname}: {detail}" if detail else tname)
                    if summaries:
                        turns.append({
                            "role": "tool_summary",
                            "origin": "tool",
                            "timestamp": ts,
                            "text": "\n".join(summaries),
                            "raw_path": real,
                            "byte_offset": offset,
                            "byte_length": length,
                        })

    cwd = _agy_workspace_cwd(meta.get("workspace_uris"))
    session = {
        "session_key": f"antigravity:{conv_id}",
        "runtime": "antigravity",
        "cli_input": Path(path).is_relative_to(ANTIGRAVITY_CLI_DIR),
        "session_id": conv_id,
        "parent_id": parent_id,
        "is_subagent": is_sub,
        "title": conv_id if is_sub else (meta.get("title") or conv_id).strip(),
        "job": meta.get("job") or _agy_job(meta) if is_sub else None,
        "project": _project_from_cwd(cwd),
        "cwd": cwd,
        "git_branch": "",
        "model": model,
        "started_at": started_at or _iso_from_epoch(meta.get("last_user_input_time")) or _iso_from_epoch(st.st_mtime),
        "ended_at": ended_at or _iso_from_epoch(meta.get("last_modified_time")) or _iso_from_epoch(st.st_mtime),
        "archived": bool(meta.get("archived")),
        "raw_path": real,
        "raw_mtime": st.st_mtime,
        "raw_size": st.st_size,
    }
    return session, turns


def _agy_is_agent(meta):
    # Self-delegated jobs can have depth zero and no parent. An untitled chat
    # alone is no evidence of delegation.
    return bool(meta.get("agent_name") or meta.get("parent_conversation_id")
                or (meta.get("nesting_depth") or 0) > 0)


def _proto(blob):
    """Read one protobuf message as {field number: last value}. Nested messages stay bytes."""
    fields, at = {}, 0

    def varint():
        nonlocal at
        value = shift = 0
        while True:
            byte = blob[at]
            at += 1
            value |= (byte & 127) << shift
            shift += 7
            if byte < 128:
                return value

    while at < len(blob):
        key = varint()
        if key & 7 == 0:
            fields[key >> 3] = varint()
        else:
            size = varint() if key & 7 == 2 else {1: 8, 5: 4}[key & 7]
            fields[key >> 3] = blob[at:at + size]
            at += size
    return fields


def _agy_job(meta):
    """A helper's own title, or the role its parent gave it. Only the raw summary has the role."""
    if meta.get("title"):
        return meta["title"]
    try:
        return _proto(_proto(_proto(meta["raw_summary"])[17])[8])[2].decode()
    except (AttributeError, IndexError, KeyError, TypeError, UnicodeDecodeError):
        return None


def _agy_workers(roots):
    """A workflow's workers have no parent or role of their own. Its log gives both."""
    for root in roots:
        for log in (root / "brain").glob("*/.system_generated/tasks/*.log"):
            if not is_dataless(log):
                try:
                    lines = log.read_text(errors="replace")
                except OSError:
                    continue
                for role, cid in AGY_WORKER_RE.findall(lines):
                    yield cid, role, log.parents[2].name


def _agy_summaries(root, cid=None):
    db = root / "conversation_summaries.db"
    if not db.is_file():
        return {}
    acon = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5.0)
    acon.row_factory = sqlite3.Row
    try:
        columns = {r["name"] for r in acon.execute("PRAGMA table_info(conversation_summaries)")}
        fields = ["conversation_id", "title", "workspace_uris", "last_modified_time",
                  "last_user_input_time", "parent_conversation_id", "nesting_depth", "agent_name", "raw_summary"]
        sql = "SELECT " + ", ".join(k for k in fields if k in columns) + " FROM conversation_summaries"
        if cid:
            sql += " WHERE conversation_id=?"
        summaries = {r["conversation_id"]: dict(r) for r in acon.execute(sql, (cid,) if cid else ())}
        if cid:
            return summaries
        try:
            archived = {r[0] for r in acon.execute(
                "SELECT conversation_id FROM conversations_fts WHERE archived=1"
            )}
        except sqlite3.OperationalError:
            return summaries
    finally:
        acon.close()
    for key, meta in summaries.items():
        cur = key
        for _ in range(8):
            parent = summaries.get(cur, {}).get("parent_conversation_id")
            if not parent:
                break
            cur = parent
        meta["archived"] = cur in archived
    return summaries


def _agy_refresh_metadata(con, key, row, meta):
    """A move or a later summary can change identity without changing a byte of JSONL."""
    sub = int(_agy_is_agent(meta))
    cwd = _agy_workspace_cwd(meta.get("workspace_uris")) or row["cwd"]
    values = (row["title"] if sub else meta.get("title") or row["title"],
              meta.get("parent_conversation_id") or row["parent_id"],
              sub, cwd, _project_from_cwd(cwd) or row["project"], int(meta.get("archived", row["archived"])))
    if values == tuple(row[k] for k in ("title", "parent_id", "is_subagent", "cwd", "project", "archived")):
        return False
    con.execute("""
        UPDATE sessions SET title=?, parent_id=?, is_subagent=?, cwd=?, project=?, archived=?
        WHERE session_key=?
    """, (*values, key))
    if sub != row["is_subagent"]:
        con.execute("UPDATE sources SET is_subagent=? WHERE source_key=?", (sub, key))
        if sub:
            con.execute("""
                UPDATE turns INDEXED BY idx_turns_session_seq SET origin='agent_brief'
                WHERE session_key=? AND role='user' AND origin IN ('human','attachment','queue_op')
            """, (key,))
    return True


def _agy_fts_chunks(db_path):
    chunks = {}
    if not db_path.is_file():
        return chunks
    acon = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
    try:
        for cid, u, a in acon.execute("""
            SELECT conversation_id, user_body, agent_body FROM conversations_fts
             WHERE chunk_index >= 0 ORDER BY conversation_id, chunk_index
        """):
            chunks.setdefault(cid, []).append((u or "", a or ""))
    except sqlite3.OperationalError:
        pass
    finally:
        acon.close()
    return chunks


def ingest_antigravity(con, *, force=False, recent=False):
    # Some desktop summaries point at the CLI's independent storage. A separate
    # CLI log can also exist before either client has written a summary.
    summaries = {}
    roots = {}
    for root in dict.fromkeys((ANTIGRAVITY_DIR, ANTIGRAVITY_CLI_DIR)):
        if not root.is_dir():
            continue
        local = _agy_summaries(root)
        for cid, meta in local.items():
            if cid not in summaries or meta.get("title"):
                summaries[cid] = meta
            roots.setdefault(cid, root)
        brain = root / "brain"
        if brain.is_dir():
            for name in os.listdir(brain):
                if UUID_RE.fullmatch(name):
                    roots[name] = root
    named = _named(con)
    jobs = {cid: _agy_job(meta) for cid, meta in summaries.items()
            if _agy_is_agent(meta) and f"antigravity:{cid}" not in named}
    if not recent and not all(jobs.values()):
        for cid, role, parent in _agy_workers(dict.fromkeys(roots.values())):
            if cid in jobs and not jobs[cid]:
                jobs[cid] = role
                summaries[cid]["parent_conversation_id"] = parent
    for cid, job in jobs.items():
        summaries[cid]["job"] = job
    with con:
        save_jobs(con, {f"antigravity:{cid}": job for cid, job in jobs.items()})
    existing = {r["session_id"]: r for r in con.execute("""
        SELECT session_id, title, parent_id, is_subagent, cwd, project, archived, raw_path
          FROM sessions WHERE runtime='antigravity'
    """)}
    indexed = skipped = fallback = repaired = 0
    fts = {}
    for cid, root in roots.items():
        key = f"antigravity:{cid}"
        meta = summaries.get(cid, {})
        row = existing.get(cid)
        if row and meta and _agy_refresh_metadata(con, key, row, meta):
            repaired += 1
        logs = root / "brain" / cid / ".system_generated" / "logs"
        # Never substitute a redacted log for an indexed full transcript.
        previous = (row["raw_path"] or "") if row else ""
        if recent and meta.get("archived") and previous.endswith(".jsonl"):
            skipped += 1
            continue
        chosen = None
        for name in ("transcript_full.jsonl", "transcript.jsonl"):
            if name == "transcript.jsonl" and previous.endswith("/transcript_full.jsonl"):
                break
            path = logs / name
            try:
                st = path.stat()
            except OSError:
                continue
            if not (getattr(st, "st_flags", 0) & SF_DATALESS):
                chosen = path
                break
        if chosen is not None:
            if not force and _source_current(con, key, st.st_mtime, st.st_size):
                skipped += 1
                continue
            session, turns = parse_antigravity_jsonl(chosen, conv_id=cid, summary_meta=meta)
        else:
            if previous.endswith(".jsonl"):
                skipped += 1
                continue
            db = root / "conversation_summaries.db"
            if db not in fts:
                fts[db] = _agy_fts_chunks(db)
            chunks = fts[db].get(cid)
            if not chunks:
                continue
            size = sum(len(u) + len(a) for u, a in chunks)
            if not force and _source_current(con, key, db.stat().st_mtime, size):
                skipped += 1
                continue
            ts = _iso_from_epoch(meta.get("last_modified_time"))
            turns = []
            for user, assistant in chunks:
                text, origin = _clean_agy_user(user)
                if text:
                    turns.append({"role": "user", "origin": origin, "timestamp": ts, "text": text})
                if assistant.strip():
                    turns.append({"role": "assistant", "origin": "assistant", "timestamp": ts,
                                  "text": assistant.strip()})
            cwd = _agy_workspace_cwd(meta.get("workspace_uris"))
            session = {
                "session_key": key, "runtime": "antigravity", "session_id": cid,
                "cli_input": root == ANTIGRAVITY_CLI_DIR,
                "parent_id": meta.get("parent_conversation_id") or None,
                "is_subagent": _agy_is_agent(meta), "job": meta.get("job"),
                "title": cid if _agy_is_agent(meta) else meta.get("title") or cid,
                "project": _project_from_cwd(cwd), "cwd": cwd,
                "started_at": _iso_from_epoch(meta.get("last_user_input_time")) or ts, "ended_at": ts,
                "archived": bool(meta.get("archived")), "raw_path": str(db),
                "raw_mtime": db.stat().st_mtime, "raw_size": size,
            }
            fallback += 1
        upsert_session(con, key, session, turns)
        indexed += 1
    con.commit()
    return {"indexed": indexed, "skipped": skipped, "fts_fallback": fallback, "metadata": repaired}


# ---- OpenCode parser (local SQLite) -----------------------------------------


def ingest_opencode(con, *, force=False, recent=False):
    if not OPENCODE_DB.is_file():
        return {"indexed": 0, "skipped": 0}
    ocon = sqlite3.connect(f"file:{OPENCODE_DB}?mode=ro", uri=True, timeout=5.0)
    ocon.row_factory = sqlite3.Row
    indexed = skipped = 0
    try:
        for s in ocon.execute(
            """
            SELECT id, parent_id, directory, title, time_created, time_updated,
                   time_archived, model
              FROM session_v2
            """
        ).fetchall():
            sid = s["id"]
            source_key = f"opencode:{sid}"
            updated = (s["time_updated"] or 0) / 1000.0
            if not force and _source_current(con, source_key, updated, None):
                skipped += 1
                continue

            msgs = ocon.execute(
                """
                SELECT id, type, seq, time_created, data
                  FROM session_message
                 WHERE session_id = ?
                 ORDER BY seq ASC
                """,
                (sid,),
            ).fetchall()
            parts_by_msg = {}
            for p in ocon.execute(
                """
                SELECT message_id, ordinal, type, data
                  FROM session_part
                 WHERE session_id = ?
                 ORDER BY message_id, ordinal ASC
                """,
                (sid,),
            ).fetchall():
                parts_by_msg.setdefault(p["message_id"], []).append(p)

            turns = []
            is_sub = bool(s["parent_id"])
            first_user_seen = False
            for m in msgs:
                mtype = m["type"]
                ts = _iso_from_epoch(m["time_created"])
                try:
                    data = json.loads(m["data"] or "{}")
                except ValueError:
                    data = {}
                if mtype == "user":
                    text = SYSTEM_UPDATE_RE.sub("", data.get("text") or "").strip()
                    if not text:
                        continue
                    origin = "relay" if text.startswith(RELAY_PREFIXES) else (
                        "agent_brief" if (is_sub and not first_user_seen) else "human"
                    )
                    first_user_seen = True
                    turns.append({
                        "role": "user",
                        "origin": origin,
                        "timestamp": ts,
                        "text": _strip_b64(text),
                        "raw_path": str(OPENCODE_DB),
                    })
                elif mtype == "assistant":
                    text_chunks = []
                    tool_chunks = []
                    for part in parts_by_msg.get(m["id"], []):
                        try:
                            pd = json.loads(part["data"] or "{}")
                        except ValueError:
                            continue
                        if part["type"] == "text" and not pd.get("synthetic") and pd.get("text"):
                            text_chunks.append(pd["text"].strip())
                        elif part["type"] == "tool":
                            tname = pd.get("name") or "tool"
                            state = pd.get("state") if isinstance(pd.get("state"), dict) else {}
                            inp = state.get("input") if isinstance(state.get("input"), dict) else {}
                            detail = ""
                            for k in ("command", "filePath", "path", "pattern", "url"):
                                if inp.get(k):
                                    detail = _trunc(str(inp[k]), 200)
                                    break
                            tool_chunks.append(f"{tname}: {detail}" if detail else tname)
                    if text_chunks:
                        turns.append({
                            "role": "assistant",
                            "origin": "assistant",
                            "timestamp": ts,
                            "text": _strip_b64("\n\n".join(text_chunks)),
                            "raw_path": str(OPENCODE_DB),
                        })
                    if tool_chunks:
                        turns.append({
                            "role": "tool_summary",
                            "origin": "tool",
                            "timestamp": ts,
                            "text": "\n".join(tool_chunks),
                            "raw_path": str(OPENCODE_DB),
                        })

            cwd = s["directory"] or ""
            session = {
                "session_key": source_key,
                "runtime": "opencode",
                "session_id": sid,
                "parent_id": s["parent_id"],
                "is_subagent": is_sub,
                "title": (s["title"] or sid).strip(),
                "project": _project_from_cwd(cwd),
                "cwd": cwd,
                "git_branch": "",
                "model": s["model"] or "",
                "started_at": _iso_from_epoch(s["time_created"]),
                "ended_at": _iso_from_epoch(s["time_updated"]),
                "archived": s["time_archived"] is not None,
                "raw_path": str(OPENCODE_DB),
                "raw_mtime": updated,
                "raw_size": None,
            }
            upsert_session(con, source_key, session, turns)
            indexed += 1
        con.commit()
    finally:
        ocon.close()
    return {"indexed": indexed, "skipped": skipped}


# ---- Markdown & Web Export parsers (biography / May chats / claude.ai / ChatGPT) ---


MD_TURN_RE = re.compile(r"^#\s+(User|Human|Assistant|Claude|ChatGPT|Model)\s*$", re.M | re.I)
CLAUDE_WEB_MARKER_RE = re.compile(
    r"^<!--\s*(?:turn:\d+|alt)\s+role:(user|assistant)\s+origin:([a-z_]+)\s+ts:([^\s]*)\s+uuid:([^\s>]*)\s*-->[ \t]*\n?",
    re.M,
)
CLAUDE_WEB_SPEAKER_HEADING_RE = re.compile(r"^#{2,3}\s+(?:Derek|Claude|User|Assistant)\b[^\n]*\n+")


def _parse_simple_frontmatter(text):
    """Parse flat YAML frontmatter delimited by leading `---` lines; return (meta_dict, body)."""
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}, text
    meta = {}
    for line in text[4:end].splitlines():
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        k = k.strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
            try:
                v = json.loads(v)
            except ValueError:
                v = v[1:-1]
        elif v == "true":
            v = True
        elif v == "false":
            v = False
        meta[k] = v
    return meta, text[end + 5 :]


def _load_claude_web_dirs():
    """Load configured claude-chat-sync directories from SOURCES_CONFIG / env."""
    dirs = []
    seen = set()
    env_dirs = os.environ.get("TRANSCRIPT_INDEX_CLAUDE_WEB_DIRS", "")
    for raw in [d.strip() for d in env_dirs.split(":") if d.strip()]:
        p = Path(os.path.expanduser(raw))
        rp = os.path.realpath(p)
        if rp not in seen and p.is_dir():
            seen.add(rp)
            dirs.append({"path": p, "project": "claude-ai"})
    if SOURCES_CONFIG.is_file():
        try:
            cfg = json.loads(SOURCES_CONFIG.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cfg = {}
        for item in cfg.get("claude_web_dirs") or []:
            raw = item.get("path") if isinstance(item, dict) else item
            if not raw:
                continue
            p = Path(os.path.expanduser(str(raw)))
            rp = os.path.realpath(p)
            if rp not in seen and p.is_dir():
                seen.add(rp)
                proj = (item.get("project") if isinstance(item, dict) else None) or "claude-ai"
                dirs.append({"path": p, "project": proj})
    return dirs


def parse_claude_web_transcript(path, *, default_project="claude-ai"):
    """Parse one `claude-chat-sync` Markdown transcript into (session, turns)."""
    real = os.path.realpath(path)
    st = os.lstat(real)
    if getattr(st, "st_flags", 0) & SF_DATALESS:
        raise RuntimeError(f"Refusing to read dataless iCloud file: {path}")
    raw_bytes = Path(real).read_bytes()
    text = raw_bytes.decode("utf-8", errors="replace")
    meta, _ = _parse_simple_frontmatter(text)

    cid = str(meta.get("uuid") or Path(real).stem)
    title = str(meta.get("title") or Path(real).stem).strip()
    project = str(meta.get("project") or default_project or "claude-ai").strip()
    created_at = _iso_from_epoch(meta.get("created_at")) or _iso_from_epoch(st.st_mtime)
    updated_at = _iso_from_epoch(meta.get("updated_at")) or _iso_from_epoch(st.st_mtime)

    matches = list(CLAUDE_WEB_MARKER_RE.finditer(text))
    turns = []
    for idx, m in enumerate(matches):
        role = m.group(1)
        origin = m.group(2)
        ts = _iso_from_epoch(m.group(3)) or created_at
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        chunk = text[start:end]
        chunk = CLAUDE_WEB_SPEAKER_HEADING_RE.sub("", chunk, count=1)
        chunk = re.sub(r"\n+---\s*$", "", chunk)
        chunk = re.sub(r"\n+## Alternate branches\s*$", "", chunk)
        body = chunk.strip()
        if not body:
            continue
        byte_off = len(text[: m.start()].encode("utf-8"))
        byte_len = len(text[m.start() : end].encode("utf-8"))
        turns.append({
            "role": role,
            "origin": origin,
            "timestamp": ts,
            "text": _strip_b64(body),
            "raw_path": real,
            "byte_offset": byte_off,
            "byte_length": byte_len,
        })

    session = {
        "session_key": f"claude_web:{cid}",
        "runtime": "claude_web",
        "session_id": cid,
        "parent_id": None,
        "is_subagent": False,
        "title": title,
        "project": project,
        "cwd": str(Path(real).parent),
        "git_branch": "",
        "model": str(meta.get("model") or ""),
        "started_at": created_at,
        "ended_at": updated_at,
        "archived": bool(meta.get("archived")),
        "raw_path": real,
        "raw_mtime": st.st_mtime,
        "raw_size": st.st_size,
    }
    return session, turns


def parse_claude_web_memory(path, *, rel_path):
    """Parse one `claude-chat-sync` memory Markdown file into (session, turns)."""
    real = os.path.realpath(path)
    st = os.lstat(real)
    if getattr(st, "st_flags", 0) & SF_DATALESS:
        raise RuntimeError(f"Refusing to read dataless iCloud file: {path}")
    text = Path(real).read_text(encoding="utf-8", errors="replace")
    meta, body = _parse_simple_frontmatter(text)
    body = body.strip()

    title = str(meta.get("name") or "").strip()
    if not title:
        hm = re.search(r"^#\s+(.+)$", body, re.M)
        title = hm.group(1).strip() if hm else Path(rel_path).stem
    desc = str(meta.get("description") or "").strip()
    indexed_text = f"{title}\n{desc}\n\n{body}".strip() if desc else body
    ts = _iso_from_epoch(meta.get("updated_at")) or _iso_from_epoch(st.st_mtime)

    sid = f"memory/{rel_path}"
    turns = []
    if indexed_text:
        turns.append({
            "role": "assistant",
            "origin": "memory",
            "timestamp": ts,
            "text": _strip_b64(indexed_text),
            "raw_path": real,
            "byte_offset": 0,
            "byte_length": st.st_size,
        })
    session = {
        "session_key": f"claude_web:{sid}",
        "runtime": "claude_web",
        "session_id": sid,
        "parent_id": None,
        "is_subagent": False,
        "title": f"Claude Memory: {title}",
        "project": "claude-memory",
        "cwd": str(Path(real).parent),
        "git_branch": "",
        "model": "",
        "started_at": ts,
        "ended_at": ts,
        "archived": False,
        "raw_path": real,
        "raw_mtime": st.st_mtime,
        "raw_size": st.st_size,
    }
    return session, turns


def ingest_claude_web(con, *, force=False, recent=False):
    """Incrementally index synced claude.ai transcripts and memories from configured directories."""
    dirs = _load_claude_web_dirs()
    if not dirs:
        return {"indexed": 0, "skipped": 0}

    indexed = skipped = 0
    for entry in dirs:
        root = entry["path"]
        default_proj = entry["project"]
        manifest_file = root / "sync-manifest.json"
        wm_key = f"claude_web:__manifest__:{os.path.realpath(root)}"

        # Fast O(1) lookup-time skip when sync-manifest.json has not changed.
        if recent and not force and manifest_file.is_file():
            mst = safe_lstat(manifest_file)
            if mst and _source_current(con, wm_key, mst.st_mtime, mst.st_size):
                continue

        # Build fast lookup map of already-indexed claude_web file mtime/size by raw_path and source_key.
        known_by_path = {}
        known_by_key = {}
        for row in con.execute(
            "SELECT source_key, raw_path, raw_mtime, raw_size FROM sources WHERE runtime = 'claude_web'"
        ):
            known_by_key[row["source_key"]] = (row["raw_mtime"], row["raw_size"])
            if row["raw_path"]:
                known_by_path[row["raw_path"]] = (row["raw_mtime"], row["raw_size"])

        # 1. Transcripts
        tdir = root / "transcripts"
        if tdir.is_dir():
            for md in sorted(tdir.rglob("*.md")):
                if is_dataless(md):
                    continue
                real = os.path.realpath(md)
                st = safe_lstat(real)
                if not st:
                    continue
                prev = known_by_path.get(real)
                if not force and prev and prev[1] == st.st_size and prev[0] is not None and abs(float(prev[0]) - st.st_mtime) <= 0.01:
                    skipped += 1
                    continue
                session, turns = parse_claude_web_transcript(real, default_project=default_proj)
                upsert_session(con, session["session_key"], session, turns)
                indexed += 1

        # 2. Memories (skipping _removed archive)
        mdir = root / "memory"
        active_mem_keys = set()
        if mdir.is_dir():
            for md in sorted(mdir.rglob("*.md")):
                rel = md.relative_to(mdir).as_posix()
                if "_removed" in Path(rel).parts or is_dataless(md):
                    continue
                real = os.path.realpath(md)
                st = safe_lstat(real)
                if not st:
                    continue
                skey = f"claude_web:memory/{rel}"
                active_mem_keys.add(skey)
                prev = known_by_key.get(skey)
                if not force and prev and prev[1] == st.st_size and prev[0] is not None and abs(float(prev[0]) - st.st_mtime) <= 0.01:
                    skipped += 1
                    continue
                session, turns = parse_claude_web_memory(real, rel_path=rel)
                upsert_session(con, skey, session, turns)
                indexed += 1

            # Drop memory sessions that were archived into _removed/ on disk
            prefix = str(mdir.resolve()) + "/"
            for row in con.execute(
                "SELECT session_key, raw_path FROM sessions WHERE runtime='claude_web' AND session_key LIKE 'claude_web:memory/%'"
            ).fetchall():
                if (row["raw_path"] or "").startswith(prefix) and row["session_key"] not in active_mem_keys:
                    con.execute("DELETE FROM sessions WHERE session_key = ?", (row["session_key"],))
                    con.execute("DELETE FROM sources WHERE source_key = ?", (row["session_key"],))

        if manifest_file.is_file():
            mst = safe_lstat(manifest_file)
            if mst:
                con.execute(
                    """
                    INSERT INTO sources (source_key, runtime, raw_path, raw_mtime, raw_size, indexed_at, is_subagent)
                    VALUES (?, 'claude_web', ?, ?, ?, ?, 0)
                    ON CONFLICT(source_key) DO UPDATE SET
                        raw_path = excluded.raw_path,
                        raw_mtime = excluded.raw_mtime,
                        raw_size = excluded.raw_size,
                        indexed_at = excluded.indexed_at
                    """,
                    (wm_key, os.path.realpath(manifest_file), mst.st_mtime, mst.st_size, time.time()),
                )

    con.commit()
    return {"indexed": indexed, "skipped": skipped}


def parse_markdown_transcript(path, *, project="archive"):
    real = os.path.realpath(path)
    st = os.lstat(real)
    if getattr(st, "st_flags", 0) & SF_DATALESS:
        raise RuntimeError(f"Refusing to read dataless iCloud file: {path}")
    text = Path(real).read_text(errors="replace")
    matches = list(MD_TURN_RE.finditer(text))
    turns = []
    ts = _iso_from_epoch(st.st_mtime)
    if matches:
        for i, m in enumerate(matches):
            speaker = m.group(1).lower()
            start = m.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            body = re.sub(r"^\s*---\s*$", "", text[start:end], flags=re.M).strip()
            if not body:
                continue
            role = "user" if speaker in ("user", "human") else "assistant"
            turns.append({
                "role": role,
                "origin": "human" if role == "user" else "assistant",
                "timestamp": ts,
                "text": _strip_b64(body),
                "raw_path": real,
                "byte_offset": m.start(),
                "byte_length": end - m.start(),
            })
    elif text.strip():
        turns.append({
            "role": "user",
            "origin": "human",
            "timestamp": ts,
            "text": _strip_b64(text.strip()),
            "raw_path": real,
            "byte_offset": 0,
            "byte_length": st.st_size,
        })
    p = Path(real)
    sid = f"{p.parent.name}/{p.stem}"
    session = {
        "session_key": f"markdown:{sid}",
        "runtime": "markdown",
        "session_id": sid,
        "parent_id": None,
        "is_subagent": False,
        "title": p.stem,
        "project": project or p.parent.name,
        "cwd": str(p.parent),
        "git_branch": "",
        "model": "",
        "started_at": _iso_from_epoch(getattr(st, "st_birthtime", None) or st.st_mtime),
        "ended_at": ts,
        "archived": True,
        "raw_path": real,
        "raw_mtime": st.st_mtime,
        "raw_size": st.st_size,
    }
    return session, turns


def import_web_json(con, path, *, runtime="auto", project="web"):
    """Import claude.ai conversations.json or ChatGPT conversations.json exports."""
    real = os.path.realpath(path)
    st = os.lstat(real)
    if getattr(st, "st_flags", 0) & SF_DATALESS:
        raise RuntimeError(f"Refusing to read dataless iCloud file: {path}")
    data = json.loads(Path(real).read_text(errors="replace"))
    if isinstance(data, dict) and "conversations" in data:
        data = data["conversations"]
    if not isinstance(data, list):
        raise ValueError(f"Unsupported JSON export shape in {path}")

    indexed = 0
    for item in data:
        if not isinstance(item, dict):
            continue
        # Claude.ai export format
        if "chat_messages" in item and runtime in ("auto", "claude_web"):
            cid = str(item.get("uuid") or item.get("id") or f"claude-web-{indexed}")
            turns = []
            for m in item.get("chat_messages") or []:
                sender = (m.get("sender") or "").lower()
                text = (m.get("text") or "").strip()
                if not text and isinstance(m.get("content"), list):
                    text = "\n\n".join(
                        c.get("text", "") for c in m["content"]
                        if isinstance(c, dict) and c.get("type") == "text"
                    ).strip()
                if not text:
                    continue
                role = "user" if sender == "human" else "assistant"
                turns.append({
                    "role": role,
                    "origin": "human" if role == "user" else "assistant",
                    "timestamp": _iso_from_epoch(m.get("created_at")),
                    "text": _strip_b64(text),
                    "raw_path": real,
                })
            session = {
                "session_key": f"claude_web:{cid}",
                "runtime": "claude_web",
                "session_id": cid,
                "parent_id": None,
                "is_subagent": False,
                "title": (item.get("name") or cid).strip(),
                "project": project,
                "cwd": "",
                "git_branch": "",
                "model": "",
                "started_at": _iso_from_epoch(item.get("created_at")),
                "ended_at": _iso_from_epoch(item.get("updated_at")),
                "archived": True,
                "raw_path": real,
                "raw_mtime": st.st_mtime,
                "raw_size": st.st_size,
            }
            upsert_session(con, session["session_key"], session, turns)
            indexed += 1
        # ChatGPT export format
        elif "mapping" in item and runtime in ("auto", "chatgpt"):
            cid = str(item.get("id") or item.get("conversation_id") or f"chatgpt-{indexed}")
            mapping = item.get("mapping") or {}
            # Walk active linear chain from current_node back to root
            chain = []
            cur = item.get("current_node")
            seen = set()
            while cur and cur in mapping and cur not in seen:
                seen.add(cur)
                chain.append(mapping[cur])
                cur = mapping[cur].get("parent")
            chain.reverse()
            turns = []
            for node in chain:
                msg = node.get("message")
                if not isinstance(msg, dict):
                    continue
                author = (msg.get("author") or {}).get("role")
                if author not in ("user", "assistant"):
                    continue
                parts = (msg.get("content") or {}).get("parts") or []
                text = "\n\n".join(p for p in parts if isinstance(p, str)).strip()
                if not text:
                    continue
                turns.append({
                    "role": author,
                    "origin": "human" if author == "user" else "assistant",
                    "timestamp": _iso_from_epoch(msg.get("create_time")),
                    "text": _strip_b64(text),
                    "raw_path": real,
                })
            session = {
                "session_key": f"chatgpt:{cid}",
                "runtime": "chatgpt",
                "session_id": cid,
                "parent_id": None,
                "is_subagent": False,
                "title": (item.get("title") or cid).strip(),
                "project": project,
                "cwd": "",
                "git_branch": "",
                "model": "",
                "started_at": _iso_from_epoch(item.get("create_time")),
                "ended_at": _iso_from_epoch(item.get("update_time")),
                "archived": True,
                "raw_path": real,
                "raw_mtime": st.st_mtime,
                "raw_size": st.st_size,
            }
            upsert_session(con, session["session_key"], session, turns)
            indexed += 1
    con.commit()
    return indexed


# ---- Commands ---------------------------------------------------------------


def sync_local_index(con, *, runtime="all", force=False, recent=False):
    """Keep manual, hourly and lookup-time ingestion on the same set of sources."""
    summary = {}
    for name, ingest in (("claude", ingest_claude), ("codex", ingest_codex_sqlite),
                         ("antigravity", ingest_antigravity), ("opencode", ingest_opencode),
                         ("claude_web", ingest_claude_web)):
        if runtime not in ("all", name):
            continue
        key = "claude_local" if name == "claude" else name
        try:
            summary[key] = ingest(con, force=force, recent=recent)
        except Exception as exc:
            con.rollback()
            summary[key] = {"failed": 1, "error": str(exc)}
            sys.stderr.write(f"warn: index update failed for {name}: {exc}\n")
    try:
        with con:
            summary["names"] = {"changed": name_helpers(con)}
    except sqlite3.Error as exc:
        # A busy index still answers. The next lookup catches up on names.
        summary["names"] = {"failed": 1, "error": str(exc)}
    return summary


def _begin_lookup(con, args=None):
    # An explicitly selected database is an independent snapshot or import.
    if args is not None and args.db == str(DEFAULT_DB) and not args.indexed_only:
        sync_local_index(con, runtime=getattr(args, "runtime", None) or "all", recent=True)
    # Another refresh can replace all turn IDs after the last hit is read.
    # Keep the same WAL snapshot for follow-up queries until the reader closes.
    con.execute("BEGIN")


def cmd_update(args):
    con = open_db(args.db)
    try:
        rt = args.runtime
        summary = sync_local_index(con, runtime=rt, force=args.force)
        if rt in ("all", "samples") and LOCAL_MD_SAMPLES.is_dir():
            indexed = skipped = 0
            for p in sorted(LOCAL_MD_SAMPLES.glob("*.md")):
                if is_dataless(p):
                    continue
                st = safe_lstat(p)
                skey = f"markdown:{p.parent.name}/{p.stem}"
                if st and not args.force and _source_current(con, skey, st.st_mtime, st.st_size):
                    skipped += 1
                    continue
                session, turns = parse_markdown_transcript(p, project="samples")
                upsert_session(con, skey, session, turns)
                indexed += 1
            con.commit()
            summary["samples"] = {"indexed": indexed, "skipped": skipped}
    finally:
        con.close()

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        for k, v in summary.items():
            print(f"{k:14s} {v}")
    return int(any(v.get("failed") for v in summary.values()))


def index_single_file(path, runtime, db_path=DEFAULT_DB, *, raw_path_override=None):
    """Public entry point called by transcript_offload.py before moving/evicting a file."""
    if is_dataless(path):
        return False
    con = open_db(db_path)
    try:
        p = Path(path)
        if runtime == "claude":
            if not p.name.endswith(".jsonl") or p.name == "journal.jsonl":
                return False
            desktop_meta = load_claude_desktop_meta()
            parts = p.parts
            is_sub = "subagents" in parts
            parent_id = None
            project_dir = ""
            for i, part in enumerate(parts):
                if part == "projects" and i + 1 < len(parts):
                    project_dir = parts[i + 1]
                if is_sub and UUID_RE.fullmatch(part):
                    parent_id = part
            session, turns = parse_claude_jsonl(
                str(p), desktop_meta, is_subagent=is_sub, parent_id=parent_id, project_hint=project_dir
            )
        elif runtime == "codex":
            if not (p.name.endswith(".jsonl") or p.name.endswith(".jsonl.zst")):
                return False
            session, turns = parse_codex_rollout(str(p))
        elif runtime == "antigravity":
            if p.name not in ("transcript_full.jsonl", "transcript.jsonl"):
                return False
            cid = next((part for part in reversed(p.parts) if UUID_RE.fullmatch(part)), None)
            if p.name == "transcript.jsonl" and (
                p.with_name("transcript_full.jsonl").exists() or con.execute(
                    "SELECT 1 FROM sessions WHERE session_key=? AND raw_path LIKE '%/transcript_full.jsonl'",
                    (f"antigravity:{cid}",)
                ).fetchone()
            ):
                return False
            root = ANTIGRAVITY_CLI_DIR if p.is_relative_to(ANTIGRAVITY_CLI_DIR) else ANTIGRAVITY_DIR
            meta = _agy_summaries(root, cid).get(cid) if cid else None
            session, turns = parse_antigravity_jsonl(str(p), conv_id=cid, summary_meta=meta)
        else:
            return False
        if raw_path_override:
            session["raw_path"] = str(raw_path_override)
            session["archived"] = True
            for t in turns:
                t["raw_path"] = str(raw_path_override)
        upsert_session(con, session["session_key"], session, turns)
        name_helpers(con)
        con.commit()
        return True
    finally:
        con.close()


def cmd_index_file(args):
    ok = index_single_file(args.path, args.runtime, db_path=args.db)
    print("indexed" if ok else "skipped")
    return 0


def _brctl_evict_batch(paths):
    """Evict a list of paths; return list of paths still non-dataless."""
    still_local = []
    for p in paths:
        try:
            subprocess.run(["brctl", "evict", str(p)], capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass
    for p in paths:
        st = safe_lstat(p)
        if st and not (getattr(st, "st_flags", 0) & SF_DATALESS):
            still_local.append(p)
    return still_local


def cmd_backfill_icloud(args):
    """Safe batched brctl download -> index -> brctl evict sweep for dataless iCloud transcripts."""
    con = open_db(args.db)
    try:
        desktop_meta = load_claude_desktop_meta()
        queue = []

        if args.runtime in ("all", "claude"):
            for item in discover_claude_files():
                if not args.force and _source_current(con, item["source_key"], item["mtime"], item["size"]):
                    continue
                if item["dataless"]:
                    queue.append({"kind": "claude", **item})

        if args.runtime in ("all", "antigravity"):
            agy_root = AGENT_TRANSCRIPTS / "antigravity" / "brain"
            if agy_root.is_dir():
                for conv_dir in sorted(agy_root.iterdir()):
                    if not conv_dir.is_dir() or not UUID_RE.fullmatch(conv_dir.name):
                        continue
                    cid = conv_dir.name
                    cand = conv_dir / ".system_generated" / "logs" / "transcript_full.jsonl"
                    if not cand.exists():
                        cand = conv_dir / ".system_generated" / "logs" / "transcript.jsonl"
                    if not cand.exists():
                        continue
                    st = safe_lstat(cand)
                    if not st or not (getattr(st, "st_flags", 0) & SF_DATALESS):
                        continue
                    skey = f"antigravity:{cid}"
                    row = con.execute(
                        "SELECT raw_path, raw_size FROM sources WHERE source_key = ?", (skey,)
                    ).fetchone()
                    if not args.force and row and row["raw_path"].endswith(".jsonl") and row["raw_size"] == st.st_size:
                        continue
                    queue.append({
                        "kind": "antigravity",
                        "source_key": skey,
                        "conv_id": cid,
                        "path": str(cand),
                        "real_path": os.path.realpath(cand),
                        "mtime": st.st_mtime,
                        "size": st.st_size,
                    })

        if args.runtime in ("all", "maychats"):
            for d in MAY_CHAT_DIRS:
                if not d.is_dir():
                    continue
                for p in sorted(d.glob("*.md")):
                    st = safe_lstat(p)
                    if not st:
                        continue
                    skey = f"markdown:{d.name}/{p.stem}"
                    if not args.force and _source_current(con, skey, st.st_mtime, st.st_size):
                        continue
                    queue.append({
                        "kind": "markdown",
                        "source_key": skey,
                        "project": d.name,
                        "path": str(p),
                        "real_path": os.path.realpath(p),
                        "mtime": st.st_mtime,
                        "size": st.st_size,
                    })

        # Sort smallest first so progress is rapid and huge files run in tiny batches.
        queue.sort(key=lambda x: x["size"])
        total_bytes = sum(x["size"] for x in queue)
        print(
            f"Backfill queue: {len(queue)} dataless file(s), "
            f"{total_bytes / (1024**3):.2f} GiB logical | free disk: {free_disk_gib():.1f} GiB"
        )
        if args.dry_run or not queue:
            return 0

        # Load Antigravity summaries once if needed
        agy_summaries = {}
        if any(x["kind"] == "antigravity" for x in queue):
            agy_summaries = _agy_summaries(ANTIGRAVITY_DIR)
            for item in queue:
                if item["kind"] == "antigravity":
                    agy_summaries.setdefault(item["conv_id"], {})["archived"] = True

        # Partition into batches bounded by BOTH file count and total MB
        max_batch_bytes = int(args.max_batch_mb * 1024 * 1024)
        batches = []
        cur_batch, cur_bytes = [], 0
        for item in queue:
            if cur_batch and (
                len(cur_batch) >= args.batch_size or cur_bytes + item["size"] > max_batch_bytes
            ):
                batches.append(cur_batch)
                cur_batch, cur_bytes = [], 0
            cur_batch.append(item)
            cur_bytes += item["size"]
        if cur_batch:
            batches.append(cur_batch)

        if args.max_batches and args.max_batches > 0:
            batches = batches[: args.max_batches]

        total_indexed = total_failed = 0
        stubborn = []
        t0 = time.time()

        for bidx, batch in enumerate(batches, 1):
            free_gb = free_disk_gib()
            if free_gb < args.min_free_gb:
                sys.stderr.write(
                    f"STOPPING: free disk {free_gb:.1f} GiB < safety floor {args.min_free_gb:.1f} GiB.\n"
                )
                break

            batch_mb = sum(x["size"] for x in batch) / (1024 * 1024)
            # 1. Trigger brctl download on dataless items
            to_wait = []
            for item in batch:
                rp = item["real_path"]
                if is_dataless(rp):
                    subprocess.run(["brctl", "download", rp], capture_output=True)
                    to_wait.append(rp)

            # 2. Poll until hydrated (bounded timeout)
            deadline = time.time() + max(60.0, batch_mb * 1.5)
            while to_wait and time.time() < deadline:
                to_wait = [rp for rp in to_wait if is_dataless(rp)]
                if to_wait:
                    time.sleep(0.5)

            # 3. Parse and index hydrated files
            hydrated_paths = []
            b_indexed = 0
            for item in batch:
                rp = item["real_path"]
                if is_dataless(rp):
                    total_failed += 1
                    continue
                hydrated_paths.append(rp)
                try:
                    if item["kind"] == "claude":
                        session, turns = parse_claude_jsonl(
                            item["path"],
                            desktop_meta,
                            is_subagent=item["is_subagent"],
                            parent_id=item["parent_id"],
                            project_hint=item["project_dir"],
                        )
                    elif item["kind"] == "antigravity":
                        session, turns = parse_antigravity_jsonl(
                            item["path"],
                            conv_id=item["conv_id"],
                            summary_meta=agy_summaries.get(item["conv_id"]),
                        )
                    else:
                        session, turns = parse_markdown_transcript(
                            item["path"], project=item.get("project", "archive")
                        )
                    upsert_session(con, item["source_key"], session, turns)
                    b_indexed += 1
                except Exception as exc:
                    total_failed += 1
                    sys.stderr.write(f"  err indexing {rp}: {exc}\n")
            con.commit()
            total_indexed += b_indexed

            # 4. Evict everything we hydrated in this batch
            still = _brctl_evict_batch(hydrated_paths)
            stubborn.extend(still)

            elapsed = time.time() - t0
            print(
                f"batch {bidx:3d}/{len(batches)} | indexed {b_indexed:2d}/{len(batch):2d} "
                f"({batch_mb:5.1f} MB) | total={total_indexed} | still_local={len(still)} "
                f"| free={free_disk_gib():.1f} GiB | {elapsed:.0f}s",
                flush=True,
            )

        with con:
            name_helpers(con)

        # Second evict pass for the ~3% stubborn files
        if stubborn:
            time.sleep(2.0)
            still2 = _brctl_evict_batch(list(dict.fromkeys(stubborn)))
            print(
                f"Second evict pass: {len(stubborn) - len(still2)}/{len(stubborn)} evicted; "
                f"{len(still2)} still local (hourly offload agent will finish them)."
            )

        print(
            f"Backfill done: indexed={total_indexed}, skipped_or_failed={total_failed}, "
            f"elapsed={time.time() - t0:.1f}s, free={free_disk_gib():.1f} GiB"
        )
        return 0
    finally:
        con.close()


def cmd_import_export(args):
    con = open_db(args.db)
    try:
        p = Path(args.path)
        count = 0
        if p.is_dir():
            for md in sorted(p.rglob("*.md")):
                if is_dataless(md):
                    sys.stderr.write(f"skip dataless (download first): {md}\n")
                    continue
                session, turns = parse_markdown_transcript(md, project=args.project or p.name)
                upsert_session(con, session["session_key"], session, turns)
                count += 1
            con.commit()
        elif p.suffix.lower() == ".md":
            session, turns = parse_markdown_transcript(p, project=args.project or p.parent.name)
            upsert_session(con, session["session_key"], session, turns)
            con.commit()
            count = 1
        elif p.suffix.lower() == ".json":
            count = import_web_json(con, p, runtime=args.runtime, project=args.project or "web")
        else:
            sys.stderr.write(f"Unsupported export path: {p}\n")
            return 2
        print(f"Imported {count} conversation(s) from {p}")
        return 0
    finally:
        con.close()


def _prepare_fts_query(raw):
    """Allow power-user FTS5 syntax while falling back to safe quoted tokens on syntax errors."""
    q = (raw or "").strip()
    return q


def _escape_fts_query(raw):
    tokens = re.findall(r"[A-Za-z0-9_]+", raw or "")
    return " ".join(f'"{t}"' for t in tokens)


def _in_personal_cli_root(cwd):
    root = str(PERSONAL_CLI_ROOT).rstrip("/")
    return bool(cwd) and (cwd == root or cwd.startswith(root + "/"))


def _human_only_sql(turn="t", session="s"):
    """Derek's typed prompts: the human origins, plus CLI input in his own folders."""
    root = str(PERSONAL_CLI_ROOT).rstrip("/")
    marks = ",".join("?" * len(HUMAN_ORIGINS))
    sql = (f"{turn}.role = 'user' AND ({turn}.origin IN ({marks}) OR ({turn}.origin = 'cli_input'"
           f" AND ({session}.cwd = ? OR substr({session}.cwd, 1, ?) = ?)))")
    return sql, [*HUMAN_ORIGINS, root, len(root) + 1, root + "/"]


# A client put this block before the request, after any media names. Keep the
# original in the index, including an archived turn whose log is unavailable.
_CHAT_PREFACE = re.compile(
    r"\A(?P<files>\[Attached: [^\r\n]+\]\r?\n\r?\n)?"
    r"\[Chat Mode — Intellectual Partner\]\r?\n.+?\r?\n---(?:\r?\n\r?\n|\Z)", re.S,
)


def _chat_words(text):
    if not text:
        return text
    prefix = _CHAT_PREFACE.match(text)
    if not prefix:
        return text
    files, words = prefix["files"] or "", text[prefix.end():]
    return files + words if words else files.rstrip("\r\n")


def _human_chat_index(con):
    """Re-match only wrapped inputs. Filtering highlighted hits would miss NOT and ^."""
    candidates = con.execute("""
        SELECT t.id, t.text FROM turns_fts JOIN turns t ON t.id=turns_fts.rowid
          JOIN sessions s USING(session_key)
         WHERE turns_fts MATCH '"Chat Mode Intellectual Partner"'
           AND s.runtime='antigravity' AND t.role='user' AND s.is_subagent=0
    """)
    visible = {tid: body for tid, text in candidates if (body := _chat_words(text)) != text}
    if visible:
        con.execute("""CREATE VIRTUAL TABLE temp.chat_fts USING fts5(
            text, tokenize='porter unicode61 remove_diacritics 2')""")
        con.executemany("INSERT INTO chat_fts(rowid,text) VALUES (?,?)", visible.items())
    return visible


# FTS5 folds case, so a search for `self` also finds `Self`. These read the matched words back
# as they were typed, so a search can say so and --case can keep only the query's case.
CASE_ROWS = 100  # turns read for the `case:` line
MARKED_RE = re.compile("\ue000([^\ue001]*)\ue001")
WORD_RE = re.compile(r"[^\W_]+")
FTS_SYNTAX_RE = re.compile(r"(?:\b(?:AND|OR|NOT|NEAR)\b|[*^:])")


def _load_voice_bridges():
    """Map lowercased word tuple -> ordered list of sibling word tuples from spoken_lexicon.json."""
    groups = []
    for path in (DEFAULT_SPOKEN_LEXICON, LOCAL_SPOKEN_LEXICON):
        if not path or not Path(path).is_file():
            continue
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        # Search alternatives are not speech instructions. Keep reading older
        # local lexicons whose spoken entries explicitly opted into search.
        groups_to_read = list(data.get("search_bridges") or [])
        groups_to_read.extend([entry.get("spelled_tapped", ""), *(entry.get("heard_asr") or [])]
                              for entry in data.get("entries", []) if entry.get("search_bridge"))
        for forms in groups_to_read:
            if not isinstance(forms, list):
                continue
            tuples = []
            for form in forms:
                words = tuple(w.lower() for w in WORD_RE.findall(str(form)))
                if words and words not in tuples:
                    tuples.append(words)
            if len(tuples) > 1:
                groups.append(tuples)
    by_tuple = {}
    for group in groups:
        for t in group:
            merged = list(by_tuple.get(t, [t]))
            for s in group:
                if s not in merged:
                    merged.append(s)
            by_tuple[t] = merged
    return by_tuple


def _expand_voice_query(raw, bridges=None):
    """Expand plain terms and quoted phrases without changing their boundaries."""
    q = (raw or "").strip()
    parts = q.split('"')
    # Leave explicit FTS5 expressions (and escaped double quotes) to SQLite.
    if (not q or len(parts) % 2 == 0 or '""' in q
            or FTS_SYNTAX_RE.search(" ".join(parts[::2]))
            or re.search(r'[()+{}]', " ".join(parts[::2]))):
        return q, None, []
    bridges = _load_voice_bridges() if bridges is None else bridges
    if not bridges:
        return q, None, []
    max_span = max(map(len, bridges))
    clauses, originals, pairs = [], set(), []

    def clause(forms):
        originals.add(tuple(forms[0].lower().split()))
        expr = " OR ".join(f'"{form}"' for form in forms)
        clauses.append(f"({expr})" if len(forms) > 1 else expr)

    for n, part in enumerate(parts):
        # Unlike the highlighting terms, these must retain repeated words.
        words = WORD_RE.findall(part)
        lower = tuple(w.lower() for w in words)
        choices = []
        i = 0
        while i < len(words):
            for size in range(min(max_span, len(words) - i), 0, -1):
                key = lower[i:i + size]
                if key in bridges:
                    break
            typed = " ".join(words[i:i + size])
            others = [" ".join(v) for v in bridges.get(key, ()) if v != key]
            if others:
                pairs.append((typed, others))
            choices.append([typed, *others])
            i += size
        if n % 2 and choices:
            # A quoted search is one contiguous phrase, whichever spelling
            # matched. Bound the expansion of long quotes with many variants.
            clause([" ".join(v) for v in islice(product(*choices), 64)])
        else:
            for forms in choices:
                clause(forms)

    if not pairs:
        return q, None, []
    # FTS5 does not insert an implicit AND next to a parenthesized OR.
    return " AND ".join(clauses), originals, pairs


def _query_terms(q):
    """Each word or quoted phrase of an FTS5 query as typed, split into words."""
    terms = []
    for phrase, word in re.findall(r'"((?:[^"]|"")*)"|([^\s"()*+:,^{}]+)', q):
        words = WORD_RE.findall(phrase or word)
        if words and words not in terms and word not in ("AND", "OR", "NOT", "NEAR"):
            terms.append(words)
    return terms


def _match_case(terms, words):
    """Which query term a match belongs to, and whether it has that term's case."""
    best = (0, False, None)
    for i, term in enumerate(terms):
        if len(term) == len(words):
            # Stemming only changes endings, so compare the letters the two share.
            same = [len(os.path.commonprefix([a.lower(), b.lower()])) for a, b in zip(term, words)]
            if all(same):
                typed = all(a[:n] == b[:n] for a, b, n in zip(term, words, same))
                best = max(best, (sum(same), typed, i), key=lambda b: b[:2])
    return best[2], best[1]


def _turn_matches(con, q, terms, turn_id, table):
    """A turn's text with its matches marked, and {match as typed: (term, same case)}."""
    text = con.execute(
        f"SELECT highlight({table}, 0, char(57344), char(57345)) FROM {table}"
        f" WHERE {table} MATCH ? AND rowid = ?", (q, turn_id)).fetchone()[0]
    matches = [WORD_RE.findall(m) for m in set(MARKED_RE.findall(text))]
    return text, {" ".join(words): _match_case(terms, words) for words in matches}


def _case_snippet(text, terms):
    """The words around the first match in the query's case, bracketing only such matches."""
    text = MARKED_RE.sub(
        lambda m: m[0] if _match_case(terms, WORD_RE.findall(m[1]))[1] else m[1], text)
    at = max(text.find("\ue000"), 0)
    before, after = text[:at].split(), text[at:].split()
    snip = " ".join(before[-8:] + after[:20]).replace("\ue000", "[").replace("\ue001", "]")
    return " … " * (len(before) > 8) + snip + " … " * (len(after) > 20)


def _turns(n):
    return f"{n} turn{'s' * (n != 1)}"


def _top_forms(counts):
    """`Self in 162 · SELF in 25`, the three most frequent first."""
    forms = [f"{form} in {-n}" for n, form in sorted((-n, form) for form, n in counts.items())]
    return " · ".join(forms[:3] + [f"{len(forms) - 3} more"] * (len(forms) > 3))


def _case_counts(terms, typed, other):
    """`self in 37 turns · Self in 162`, for the three words least often in the query's case."""
    lines = []
    for i, term in enumerate(terms):
        forms = {form: n for (j, form), n in other.items() if j == i}
        if forms:
            lines.append((typed[i] / sum(forms.values()),
                          f"{' '.join(term)} in {_turns(typed[i])} · {_top_forms(forms)}"))
    lines = [line for _, line in sorted(lines, key=lambda x: x[0])]
    return "; ".join(lines[:3] + [f"{len(lines) - 3} more words"] * (len(lines) > 3))


def _mark_literal(text, query):
    """Show the same piece inside different words. Never modify the stored turn."""
    return text.replace(query, "⟦" + query + "⟧")


def _literal_snippet(text, query):
    """Clip the original before marking, so repeats don't crowd out the context."""
    before, _, after = text.partition(query)
    return ("… " * (len(before) > 65) + before[-65:]
            + _mark_literal(query + after[:120], query) + " …" * (len(after) > 120))


def _literal_reply(reply, query):
    """A selected passage is context, not another match in the author's words."""
    parts = re.split(r"(^> .*$)", reply, flags=re.MULTILINE)
    return "".join(part if i % 2 else _mark_literal(part, query)
                   for i, part in enumerate(parts))


def _either_side(con, key, seq, visible):
    """The reply a turn answers, and what its writer said next in that conversation."""
    before = con.execute("""SELECT text FROM turns WHERE session_key=? AND seq<? AND role='assistant'
                             ORDER BY seq DESC LIMIT 1""", (key, seq)).fetchone()
    human, params = _human_only_sql()
    after = con.execute(f"""SELECT t.id, COALESCE(t.reply, t.text) AS said FROM turns t
                              JOIN sessions s USING(session_key)
                              JOIN turns this ON this.session_key=t.session_key AND this.seq=?
                             WHERE t.session_key=? AND t.seq>this.seq AND t.text<>this.text AND {human}
                             ORDER BY t.seq LIMIT 1""", (seq, key, *params)).fetchone()
    said = after["said"] if after else ""
    return before["text"] if before else "", _chat_words(said) if after and after["id"] in visible else said


def _one_line(text, n):
    """`n` characters from the start, or from the end when `n` is negative."""
    text = " / ".join(filter(None, map(str.strip, text.splitlines())))
    if len(text) <= abs(n):
        return text
    return text[:n].rstrip() + " …" if n > 0 else "… " + text[n:].lstrip()


def cmd_search(args):
    if args.literal and not args.query:
        sys.stderr.write("--literal needs at least one character.\n")
        return 2
    if not Path(args.db).is_file() and (args.db != str(DEFAULT_DB) or args.indexed_only):
        sys.stderr.write(f"Index not found at {args.db}. Run 'transcript-index update' first.\n")
        return 1
    con = open_db(args.db)
    try:
        _begin_lookup(con, args)
        where = []
        params = []
        if args.runtime:
            where.append("s.runtime = ?")
            params.append(args.runtime)
        if args.project:
            where.append("lower(s.project) LIKE lower(?)")
            params.append(f"%{args.project}%")
        if args.role:
            where.append("t.role = ?")
            params.append(args.role)
        if args.origin:
            where.append("t.origin = ?")
            params.append(args.origin)
        if args.human_only:
            human_sql, human_params = _human_only_sql()
            where.append(f"{human_sql} AND s.is_subagent=0")
            params.extend(human_params)
            # Claude forks copy the parent's messages with the same precise timestamps.
            # Keep the history in each session but return each original utterance once.
            where.append("""(s.runtime <> 'claude' OR NOT EXISTS (
                SELECT 1 FROM turns d INDEXED BY idx_turns_timestamp
                  JOIN sessions ds ON ds.session_key=d.session_key
                 WHERE d.timestamp=t.timestamp AND d.text=t.text AND d.role=t.role
                   AND d.origin=t.origin AND ds.runtime=s.runtime AND ds.project=s.project
                   AND ds.session_key<>s.session_key AND ds.is_subagent=0
                   AND (ds.title LIKE 'btw:%', d.id) < (s.title LIKE 'btw:%', t.id)
            ))""")
        if args.no_subagents:
            where.append("s.is_subagent = 0")
        if args.no_tools:
            where.append("t.role <> 'tool_summary'")
        if args.since:
            where.append("COALESCE(t.timestamp, s.started_at) >= ?")
            params.append(args.since)
        if args.until:
            where.append("COALESCE(t.timestamp, s.ended_at) <= ?")
            params.append(args.until + "T99")

        visible = {}
        if args.human_only and args.runtime in (None, "antigravity"):
            visible = _human_chat_index(con)
        # FTS discards punctuation before matching. Even a candidate set from FTS
        # would miss punctuation-only queries and fragments inside a word.
        if args.literal:
            source = "turns t"
            match = "instr(t.text, ?) > 0"
            if visible:
                match = """instr(CASE WHEN t.id IN (SELECT rowid FROM chat_fts)
                             THEN (SELECT text FROM chat_fts WHERE rowid=t.id)
                             ELSE t.text END, ?) > 0"""
            score = "0.0"
            order = "ts DESC, t.id DESC"
        else:
            source = "turns_fts JOIN turns t ON t.id = turns_fts.rowid"
            match = "turns_fts MATCH ?"
            score = "bm25(turns_fts) * CASE WHEN t.role = 'tool_summary' THEN 0.45 ELSE 1.0 END"
            if visible:
                # Keep the corpus rank for surviving hits. A NOT or ^ expression
                # can also find a body which never matched the wrapped input.
                source = """(
                    SELECT rowid AS id, bm25(turns_fts) AS score FROM turns_fts
                     WHERE turns_fts MATCH ?1 AND rowid NOT IN (SELECT rowid FROM chat_fts)
                    UNION ALL
                    SELECT c.rowid, COALESCE(
                        (SELECT bm25(turns_fts) FROM turns_fts
                          WHERE turns_fts MATCH ?1 AND rowid=c.rowid), bm25(chat_fts))
                      FROM chat_fts c WHERE chat_fts MATCH ?1
                ) hits JOIN turns t ON t.id=hits.id"""
                match, score = "1", "hits.score"
            order = "rank ASC, t.id ASC"
        if args.sort in ("newest", "oldest"):
            order = "ts DESC, t.id DESC" if args.sort == "newest" else "ts ASC, t.id ASC"
        extra_where = (" AND " + " AND ".join(where)) if where else ""
        sql = f"""
            SELECT
                s.session_key,
                s.runtime,
                s.project,
                s.title,
                s.is_subagent,
                t.seq,
                t.role,
                t.origin,
                COALESCE(t.timestamp, s.started_at, '') AS ts,
                t.byte_offset,
                t.raw_path,
                {score} AS rank,
                t.reply,
                t.id AS turn_id
              FROM {source}
              JOIN sessions s ON s.session_key = t.session_key
             WHERE {match}
               {extra_where}
             ORDER BY {order}
             LIMIT ?
        """
        q = args.query if args.literal else _prepare_fts_query(args.query)
        voice_pairs, orig_term_set = [], None
        if not args.literal and not args.case and not getattr(args, "exact_words", False):
            q, orig_term_set, voice_pairs = _expand_voice_query(q)
        limit = args.limit if args.limit >= 0 else sys.maxsize
        reach = limit
        if not args.literal:
            reach = sys.maxsize if args.case else limit if args.json else max(limit, CASE_ROWS)
        t0 = time.time()
        try:
            found = con.execute(sql, [q] + params + [reach])
        except sqlite3.OperationalError:
            if args.literal:
                raise
            voice_pairs, orig_term_set = [], None
            q = _escape_fts_query(args.query)
            if not q:
                return 0
            found = con.execute(sql, [q] + params + [reach])

        terms = [] if args.literal else _query_terms(q)
        orig_indices = (
            {idx for idx, t in enumerate(terms) if tuple(w.lower() for w in t) in orig_term_set}
            if orig_term_set is not None
            else set(range(len(terms)))
        )
        either = re.search(r"\bOR\b", re.sub(r'"[^"]*"', "", args.query if voice_pairs else q))
        rows, typed, other, bridged, read, passed = [], Counter(), Counter(), Counter(), 0, 0
        for r in found:
            if args.case and len(rows) >= limit:
                break
            read += 1
            row = dict(r)
            turn_id = row.pop("turn_id")
            if row["reply"] is None:
                del row["reply"]
            elif turn_id in visible:
                row["reply"] = _chat_words(row["reply"])
            if args.literal:
                text = visible.get(turn_id) or con.execute(
                    "SELECT text FROM turns WHERE id=?", (turn_id,)).fetchone()[0]
                row.update(snip=_literal_snippet(text, q), matched=[q])
                rows.append(row)
                continue
            table = "chat_fts" if turn_id in visible else "turns_fts"
            text, matches = _turn_matches(con, q, terms, turn_id, table)
            here = {i for i, same in matches.values() if same and i in orig_indices}
            elsewhere = {(i, m) for m, (i, same) in matches.items()
                         if i is not None and i in orig_indices and not same}
            bridge_hits = {m for m, (i, _) in matches.items()
                           if i is not None and i not in orig_indices}
            if args.case and not (here if either else here >= {i for i, _ in elsewhere}):
                passed += 1
                other.update(elsewhere)
                continue
            if not args.case:
                typed.update(here)
                other.update(elsewhere)
                bridged.update(bridge_hits)
            if len(rows) < limit:
                row["snip"] = _case_snippet(text, terms) if args.case else con.execute(
                    f"SELECT snippet({table}, 0, '[', ']', ' … ', 28) FROM {table}"
                    f" WHERE {table} MATCH ? AND rowid = ?", (q, turn_id)).fetchone()[0]
                row["matched"] = sorted(matches)
                if bridge_hits:
                    row["voice_bridge"] = sorted(bridge_hits)
                rows.append(row)
        if args.next:
            for row in rows:
                row["before"], row["next"] = _either_side(con, row["session_key"], row["seq"], visible)
        ms = (time.time() - t0) * 1000.0

        if args.json:
            print(json.dumps(rows, indent=2))
            return 0

        orig_terms_list = [t for idx, t in enumerate(terms) if idx in orig_indices]
        remap = {old_idx: new_idx for new_idx, old_idx in enumerate(sorted(orig_indices))}
        remapped_typed = Counter({remap[k]: v for k, v in typed.items() if k in remap})
        remapped_other = Counter({(remap[i], form): v for (i, form), v in other.items() if i in remap})
        case = _case_counts(orig_terms_list, remapped_typed, remapped_other)
        if passed:
            forms = _top_forms({form: n for (_, form), n in remapped_other.items()})
            case = f"case: as typed in the query; passed over {_turns(passed)} ({forms})\n"
        elif case:
            first = f" in the first {read} turns" if read == reach else ""
            case = f"case{first}: {case} (--case keeps only the query's case)\n"
        voice_line = ""
        if bridged:
            src_label = " / ".join(p[0] for p in voice_pairs)
            voice_line = (f"voice ~ text: {src_label} ~ {_top_forms(bridged)}"
                          " (--exact-words keeps only the query's words)\n")
        header_notes = f"{case}{voice_line}"
        if not rows:
            print(f"No matches for {args.query!r} ({ms:.1f} ms)\n{header_notes}".rstrip())
            return 1

        print(f"{len(rows)} match(es) for {args.query!r} ({ms:.1f} ms):\n{header_notes}")
        for r in rows:
            date = (r["ts"] or "")[:16].replace("T", " ")
            proj = r["project"] or "-"
            title = _trunc(r["title"] or r["session_key"], 60)
            sub = " [sub]" if r["is_subagent"] else ""
            off = f" @{r['byte_offset']}" if r["byte_offset"] is not None else ""
            print(
                f"{date:16s}  {r['runtime']:11s}  {proj:18s}  {title}{sub}"
            )
            print(
                f"  [{r['role']}/{r['origin']}]  {r['session_key']}  #{r['seq']}{off}"
            )
            snippet = r["snip"] if args.literal else r["snip"].replace("\n", " ")
            if r.get("reply") and len(r["reply"]) <= 1200:
                reply = _literal_reply(r["reply"], q) if args.literal else r["reply"]
                print(reply + "\n")
            else:
                print(f"  {snippet}\n")
            if args.next:
                print(f"  before: {_one_line(r['before'], -240) or '(nothing)'}\n"
                      f"  next:   {_one_line(r['next'], 300) or '(nothing)'}\n")
        return 0
    finally:
        con.close()


def _resolve_session(con, key_or_id):
    row = con.execute(
        "SELECT * FROM sessions WHERE session_key = ? OR session_id = ?",
        (key_or_id, key_or_id),
    ).fetchone()
    if row:
        return row
    rows = con.execute(
        "SELECT * FROM sessions WHERE session_key LIKE ? OR session_id LIKE ? LIMIT 10",
        (f"%{key_or_id}%", f"{key_or_id}%"),
    ).fetchall()
    if len(rows) == 1:
        return rows[0]
    if len(rows) > 1:
        sys.stderr.write(f"Ambiguous session {key_or_id!r} ({len(rows)} matches):\n")
        for r in rows:
            sys.stderr.write(f"  {r['session_key']}  {r['title']}\n")
        return None
    sys.stderr.write(f"Session not found in index: {key_or_id!r}\n")
    return None


def cmd_show(args):
    con = open_db(args.db)
    try:
        _begin_lookup(con, args)
        sess = _resolve_session(con, args.session)
        if not sess:
            return 1
        where = ["session_key = ?"]
        params = [sess["session_key"]]
        if args.around is not None:
            where.append("seq BETWEEN ? AND ?")
            params.extend([max(1, args.around - args.context), args.around + args.context])
        if args.human_only:
            origins = [*HUMAN_ORIGINS]
            if _in_personal_cli_root(sess["cwd"]):
                origins.append("cli_input")
            where.append(f"role = 'user' AND origin IN ({','.join('?' * len(origins))})")
            params.extend(origins)
        if args.no_tools:
            where.append("role <> 'tool_summary'")
        chat = args.human_only and sess["runtime"] == "antigravity"
        if chat:
            con.create_function("chat_words", 1, _chat_words)
            where.append("chat_words(text) <> ''")
        sql = f"SELECT * FROM turns WHERE {' AND '.join(where)} ORDER BY seq ASC LIMIT ?"
        rows = con.execute(sql, params + [args.limit]).fetchall()
        if chat:
            rows = [dict(r, text=_chat_words(r["text"]), reply=_chat_words(r["reply"])) for r in rows]

        if args.json:
            print(json.dumps({"session": dict(sess), "turns": [dict(r) for r in rows]}, indent=2))
            return 0

        print(f"# {sess['title']} ({sess['session_key']})")
        print(
            f"runtime={sess['runtime']}  project={sess['project']}  "
            f"dates={sess['started_at']}..{sess['ended_at']}  turns={sess['turn_count']}"
        )
        print(f"raw={sess['raw_path']}\n")
        for r in rows:
            ts = (r["ts"] if "ts" in r.keys() else r["timestamp"]) or ""
            off = f" @{r['byte_offset']}" if r["byte_offset"] is not None else ""
            print(f"--- #{r['seq']} [{r['role']}/{r['origin']}] {ts[:19]}{off} ---")
            print(r["reply"] or r["text"])
            print()
        return 0
    finally:
        con.close()


def cmd_drilldown(args):
    """Safely read raw JSONL around one byte offset (hydrating only 1 file + auto-evicting)."""
    con = open_db(args.db)
    try:
        _begin_lookup(con)
        sess = _resolve_session(con, args.session)
        if not sess:
            return 1
        raw_path = sess["raw_path"]
        offset = args.offset
        if args.seq is not None:
            trow = con.execute(
                "SELECT raw_path, byte_offset FROM turns WHERE session_key = ? AND seq = ?",
                (sess["session_key"], args.seq),
            ).fetchone()
            if trow:
                raw_path = trow["raw_path"] or raw_path
                if offset is None:
                    offset = trow["byte_offset"]
    finally:
        con.close()

    if not raw_path or not os.path.exists(raw_path):
        sys.stderr.write(f"Raw file unavailable: {raw_path}\n")
        return 1
    real = os.path.realpath(raw_path)
    was_dataless = is_dataless(real)
    if was_dataless and not args.allow_icloud:
        sys.stderr.write(
            f"Raw file is dataless in iCloud: {real}\n"
            "Re-run with --allow-icloud to hydrate ONLY this single file, read it, and immediately re-evict it.\n"
        )
        return 2
    try:
        if was_dataless:
            subprocess.run(["brctl", "download", real], capture_output=True)
            deadline = time.time() + 120
            while is_dataless(real) and time.time() < deadline:
                time.sleep(0.3)
        start = max(0, (offset or 0) - args.before)
        with open(real, "rb") as fh:
            fh.seek(start)
            chunk = fh.read(args.before + args.bytes)
        text = _strip_b64(chunk.decode("utf-8", errors="replace"))
        sys.stdout.write(text)
        if not text.endswith("\n"):
            sys.stdout.write("\n")
        return 0
    finally:
        if was_dataless:
            _brctl_evict_batch([real])


def cmd_stats(args):
    if not Path(args.db).is_file() and (args.db != str(DEFAULT_DB) or args.indexed_only):
        print(f"No index database yet at {args.db}")
        return 0
    con = open_db(args.db)
    try:
        _begin_lookup(con, args)
        db_bytes = os.path.getsize(args.db)
        rows = con.execute(
            """
            SELECT runtime,
                   COUNT(*) AS sessions,
                   SUM(is_subagent) AS subagents,
                   SUM(turn_count) AS turns,
                   SUM(user_chars) AS user_chars,
                   SUM(assistant_chars) AS asst_chars,
                   MIN(started_at) AS min_date,
                   MAX(ended_at) AS max_date
              FROM sessions
             GROUP BY runtime
             ORDER BY sessions DESC
            """
        ).fetchall()
        total_turns = con.execute("SELECT COUNT(*) FROM turns").fetchone()[0]
        total_sessions = con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    finally:
        con.close()

    if args.json:
        print(
            json.dumps(
                {
                    "db_path": str(args.db),
                    "db_bytes": db_bytes,
                    "total_sessions": total_sessions,
                    "total_turns": total_turns,
                    "by_runtime": [dict(r) for r in rows],
                },
                indent=2,
            )
        )
        return 0

    print(
        f"Index DB: {args.db} ({db_bytes / (1024*1024):.1f} MiB) | "
        f"{total_sessions:,} sessions, {total_turns:,} turns\n"
    )
    print(f"{'RUNTIME':12s} {'SESSIONS':>9s} {'SUBS':>6s} {'TURNS':>9s} {'DIALOGUE':>10s}  DATE RANGE")
    for r in rows:
        dlg_mb = ((r["user_chars"] or 0) + (r["asst_chars"] or 0)) / (1024 * 1024)
        dmin = (r["min_date"] or "")[:10]
        dmax = (r["max_date"] or "")[:10]
        print(
            f"{r['runtime']:12s} {r['sessions']:9,d} {(r['subagents'] or 0):6,d} "
            f"{(r['turns'] or 0):9,d} {dlg_mb:8.2f} MB  {dmin} .. {dmax}"
        )
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="transcript-index",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--db", default=str(DEFAULT_DB), help=f"SQLite index path (default: {DEFAULT_DB})")
    sub = ap.add_subparsers(dest="cmd")

    p_search = sub.add_parser("search", help="fast FTS5 search across all indexed transcripts")
    p_search.add_argument("query", help="search query (FTS5 syntax or plain words)")
    p_search.add_argument("--runtime", choices=["claude", "codex", "antigravity", "opencode", "markdown", "claude_web", "chatgpt"])
    p_search.add_argument("--project", help="filter by project name substring")
    p_search.add_argument("--role", choices=["user", "assistant", "tool_summary"])
    p_search.add_argument("--origin", choices=[*HUMAN_ORIGINS, "wrap_up_button", "agent_brief",
                                               "relay", "system", "cli_input", "assistant", "tool", "memory"])
    p_search.add_argument("--human-only", action="store_true", help="only Derek's typed prompts, including CLI input in his own folders (excludes wrap-up clicks, relays, agent briefs, scripted CLI runs, assistant, tools)")
    p_search.add_argument("--no-subagents", action="store_true", help="exclude subagent sessions")
    p_search.add_argument("--no-tools", action="store_true", help="exclude tool_summary turns")
    p_search.add_argument("--since", help="YYYY-MM-DD lower bound")
    p_search.add_argument("--until", help="YYYY-MM-DD upper bound")
    p_search.add_argument("--case", action="store_true", help="only turns with the words in the query's case: `self` without `Self` (any one of them with OR)")
    p_search.add_argument("--exact-words", action="store_true", help="skip spoken_lexicon.json voice ~ text equivalents (e.g. `loki` without `low key`)")
    p_search.add_argument("--literal", action="store_true", help="exact substring, including punctuation, case and line breaks (newest first)")
    p_search.add_argument("--next", action="store_true", help="with each match, the end of the reply it answers and what Derek said next there")
    p_search.add_argument("--sort", choices=["rank", "newest", "oldest"], default="rank")
    p_search.add_argument("-n", "--limit", type=int, default=20)
    p_search.add_argument("--json", action="store_true")
    p_search.set_defaults(func=cmd_search)

    p_show = sub.add_parser("show", help="read indexed turns of one session locally (0 iCloud I/O)")
    p_show.add_argument("session", help="session_key (e.g. claude:<uuid>) or unique id/prefix")
    p_show.add_argument("--around", type=int, help="center around turn #seq")
    p_show.add_argument("--context", type=int, default=5, help="turns before/after --around (default 5)")
    p_show.add_argument("--human-only", action="store_true")
    p_show.add_argument("--no-tools", action="store_true")
    p_show.add_argument("-n", "--limit", type=int, default=80)
    p_show.add_argument("--json", action="store_true")
    p_show.set_defaults(func=cmd_show)

    p_drill = sub.add_parser("drilldown", help="inspect raw JSONL around a turn/offset (hydrates 1 file + auto-evicts)")
    p_drill.add_argument("session", help="session_key or id")
    p_drill.add_argument("--seq", type=int, help="turn sequence number from search/show")
    p_drill.add_argument("--offset", type=int, help="explicit byte offset")
    p_drill.add_argument("--before", type=int, default=0, help="bytes before offset to read")
    p_drill.add_argument("--bytes", type=int, default=32768, help="bytes to read from offset (default 32768)")
    p_drill.add_argument("--allow-icloud", action="store_true", help="hydrate this 1 dataless file and immediately re-evict")
    p_drill.set_defaults(func=cmd_drilldown)

    p_upd = sub.add_parser("update", help="incremental local-only index sync (never downloads iCloud files)")
    p_upd.add_argument("--runtime", choices=["all", "claude", "codex", "antigravity", "opencode", "claude_web", "samples"], default="all")
    p_upd.add_argument("--force", action="store_true")
    p_upd.add_argument("--json", action="store_true")
    p_upd.set_defaults(func=cmd_update)

    p_idx = sub.add_parser("index-file", help="index one already-local transcript file (used by transcript_offload.py)")
    p_idx.add_argument("--runtime", required=True, choices=["claude", "codex", "antigravity"])
    p_idx.add_argument("path")
    p_idx.set_defaults(func=cmd_index_file)

    p_bf = sub.add_parser("backfill-icloud", help="safe batched brctl download -> index -> brctl evict for dataless files")
    p_bf.add_argument("--runtime", choices=["all", "claude", "antigravity", "maychats"], default="all")
    p_bf.add_argument("--batch-size", type=int, default=30, help="max files per batch (default 30)")
    p_bf.add_argument("--max-batch-mb", type=float, default=250.0, help="max logical MB per batch (default 250)")
    p_bf.add_argument("--min-free-gb", type=float, default=20.0, help="abort if local free disk falls below this GiB (default 20)")
    p_bf.add_argument("--max-batches", type=int, default=0, help="stop after N batches (0 = all)")
    p_bf.add_argument("--force", action="store_true")
    p_bf.add_argument("--dry-run", action="store_true")
    p_bf.set_defaults(func=cmd_backfill_icloud)

    p_imp = sub.add_parser("import-export", help="import claude.ai / ChatGPT JSON or Markdown chat exports")
    p_imp.add_argument("path", help="path to .json export, .md file, or directory of .md files")
    p_imp.add_argument("--runtime", choices=["auto", "claude_web", "chatgpt", "markdown"], default="auto")
    p_imp.add_argument("--project", default="", help="project label (default: web or folder name)")
    p_imp.set_defaults(func=cmd_import_export)

    p_st = sub.add_parser("stats", help="show index size, session counts, and date coverage")
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=cmd_stats)

    for command in (p_search, p_show, p_st):
        command.add_argument("--indexed-only", action="store_true",
                             help="use the stored index without checking for new local messages")

    args = ap.parse_args(argv)
    if not args.cmd:
        ap.print_help()
        return 0
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
