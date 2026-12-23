#!/usr/bin/env python3
"""Ongoing sync of YouTube watch history, automatic caption transcripts, and agent news digests.

Uses an authenticated Chrome profile via the `browse` CLI (opening a single background
tab at https://myactivity.google.com/product/youtube and always closing it in `finally`)
to incrementally archive watch history into a local directory (typically inside a private
Git repository):
  - `history.jsonl`       Canonical deduplicated watch ledger keyed by (video_id, watched_at)
  - `index.sqlite`        SQLite database with `watches`, `videos`, and `transcripts_fts` (FTS5)
  - `transcripts/<id>.md` Clean Markdown transcripts + metadata for configured categories
  - `sync-manifest.json`  Incremental state and per-video transcript cache metadata

Also generates recurring plain-text email digests (`email-agents`) for inbox-reading
agents over newly watched videos in news-relevant categories, tracking already-emailed
video IDs so recurring runs never duplicate items and skip quiet days.

All personal paths, email addresses, agent names, news domains, and channel overrides
live strictly outside this repository in `~/.config/youtube-watch-sync/config.json`.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
import fcntl
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shutil
import smtplib
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import time
import traceback
from urllib.parse import parse_qs, unquote, urlparse
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET


CONFIG_DIR = Path(
    os.environ.get("YOUTUBE_SYNC_CONFIG_DIR", os.path.expanduser("~/.config/youtube-watch-sync"))
)
CONFIG_PATH = CONFIG_DIR / "config.json"
STATE_DIR = Path(
    os.environ.get("YOUTUBE_SYNC_STATE_DIR", os.path.expanduser("~/.local/state/youtube-watch-sync"))
)
STATUS_PATH = STATE_DIR / "status.json"
ALERT_PATH = STATE_DIR / "alert.json"
EMAIL_STATE_PATH = STATE_DIR / "email-state.json"
LOCK_PATH = STATE_DIR / "sync.lock"
LOG_PATH = STATE_DIR / "sync.log"

MAX_LOG_BYTES = 5 * 1024 * 1024
MYACTIVITY_YOUTUBE_URL = "https://myactivity.google.com/product/youtube"
INNERTUBE_PLAYER_URL = "https://www.youtube.com/youtubei/v1/player?prettyPrint=false"

CATEGORY_LABELS = {
    "ai_engineering": "AI & Engineering",
    "manufacturing_hardware": "Manufacturing & Hardware",
    "science_society_ideas": "Science, Society & Ideas",
    "comfort_gaming_tv": "Comfort, Gaming & TV",
    "sleep_ambient": "Sleep & Ambient",
    "shorts_clips": "Shorts & Clips",
    "other": "Other",
}

DEFAULT_CONFIG = {
    "dest_dir": "",
    "browser": "",
    "git_commit": True,
    "git_push": True,
    "fetch_transcripts": True,
    "transcript_categories": [
        "ai_engineering",
        "manufacturing_hardware",
        "science_society_ideas",
    ],
    "retry_no_captions_days": 7.0,
    "transcript_delay_s": 0.35,
    "max_transcripts_per_sync": 0,
    "notify_on_auth_hours": 24.0,
    "notify_on_offline_hours": 72.0,
    "notify_on_error_hours": 24.0,
    "channel_categories": {},
    "video_categories": {},
    "category_keywords": {},
    "email": {
        "to_email": "",
        "from_email": "",
        "from_name": "YouTube Watch Sync",
        "smtp_host": "smtp.gmail.com",
        "smtp_port": 465,
        "lockbox_secret": "gmail-app-password",
        "env_var": "GMAIL_APP_PASSWORD",
        "subject_prefix": "[YouTube Watch Digest]",
        "recipients_label": "Always-on inbox agents",
        "intro_note": "",
        "news_domains": [],
        "include_categories": [
            "ai_engineering",
            "manufacturing_hardware",
            "science_society_ideas",
        ],
        "require_transcript": False,
        "max_transcript_chars_per_video": 14000,
        "max_email_chars": 220000,
        "min_duration_seconds": 0,
        "auto_send_on_sync": False,
        "min_interval_hours": 24.0,
    },
}


# ---- Errors -----------------------------------------------------------------


class SyncError(Exception):
    """Base error for youtube-watch-sync."""


class DeferredSyncError(SyncError):
    """Transient unavailability (Chrome closed, extension disconnected, offline)."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


class AuthRequiredError(SyncError):
    """Google session expired, signed out, or blocked by a verification wall."""


# ---- Generic helpers --------------------------------------------------------


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")


def local_now_human() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")


def yaml_quote(value: str) -> str:
    s = str(value or "")
    s = s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ")
    return f'"{s}"'


def _atomic_write_text(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _atomic_write_json(path: Path, obj, mode: int = 0o644) -> None:
    _atomic_write_text(
        path,
        json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        mode=mode,
    )


def _load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(config_path: Path = CONFIG_PATH) -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if config_path.is_file():
        user_cfg = _load_json(config_path, {})
        if isinstance(user_cfg, dict):
            cfg = _deep_merge(cfg, user_cfg)
    return cfg


def _rotate_log_if_needed(log_path: Path = LOG_PATH) -> None:
    try:
        if log_path.is_file() and log_path.stat().st_size > MAX_LOG_BYTES:
            prev = log_path.with_suffix(".log.1")
            os.replace(log_path, prev)
    except OSError:
        pass


def parse_iso_utc(value: str) -> datetime | None:
    s = (value or "").strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def us_to_utc_and_local(ts_us: int) -> tuple[str, str, str]:
    """Convert microsecond epoch timestamp into (utc_iso, local_iso, local_date)."""
    dt_utc = datetime.fromtimestamp(ts_us / 1_000_000.0, tz=timezone.utc)
    dt_local = dt_utc.astimezone()
    return (
        dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        dt_local.isoformat(timespec="seconds"),
        dt_local.strftime("%Y-%m-%d"),
    )


def parse_duration_seconds(duration: str) -> int | None:
    s = (duration or "").strip()
    if not s or not re.match(r"^\d+(?::\d{2}){1,2}$", s):
        return None
    parts = [int(p) for p in s.split(":")]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return None


def format_duration_seconds(seconds: int | None) -> str:
    if seconds is None or seconds < 0:
        return ""
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{sec:02d}"
    return f"{m}:{sec:02d}"


def format_ts_marker(seconds: float) -> str:
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h:02d}:{m:02d}:{sec:02d}"
    return f"{m:02d}:{sec:02d}"


def extract_video_id(url: str) -> str:
    """Extract an 11-character YouTube video ID from watch/shorts/live/embed/youtu.be URLs."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    # Unwrap Google redirect URLs if encountered
    if parsed.netloc.endswith("google.com") and parsed.path == "/url":
        q = parse_qs(parsed.query).get("q") or parse_qs(parsed.query).get("url") or []
        if q:
            return extract_video_id(unquote(q[0]))
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if host.startswith("m."):
        host = host[2:]
    if host == "youtu.be":
        cand = parsed.path.strip("/").split("/")[0]
        return cand if re.match(r"^[A-Za-z0-9_-]{11}$", cand) else ""
    if host.endswith("youtube.com") or host.endswith("youtube-nocookie.com"):
        qs = parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            cand = qs["v"][0]
            if re.match(r"^[A-Za-z0-9_-]{11}$", cand):
                return cand
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] in ("shorts", "embed", "live", "v"):
            cand = parts[1]
            if re.match(r"^[A-Za-z0-9_-]{11}$", cand):
                return cand
    return ""


def canonical_video_url(video_id: str, fallback_url: str = "") -> str:
    if video_id:
        return f"https://www.youtube.com/watch?v={video_id}"
    return fallback_url


# ---- Notifications via notify-derek -----------------------------------------


def notify_email(
    title: str,
    subtitle: str,
    body: str,
    *,
    action: str = "",
    dedup_key: str = "",
    cooldown_hours: float = 0.0,
) -> bool:
    """Deliver actionable alerts via `notify-derek` (never macOS banners)."""
    if os.environ.get("YOUTUBE_SYNC_NO_NOTIFY") == "1":
        return False
    cli = shutil.which("notify-derek") or os.path.expanduser("~/.local/bin/notify-derek")
    if not os.path.exists(cli):
        return False
    cmd = [cli, "--source", title, "--subject", subtitle, "--body", body]
    if action:
        cmd.extend(["--action", action])
    if dedup_key:
        cmd.extend(["--dedup-key", dedup_key])
    if cooldown_hours > 0:
        cmd.extend(["--cooldown-hours", str(cooldown_hours)])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return proc.returncode == 0
    except Exception:
        return False


def _maybe_notify(
    kind: str,
    subtitle: str,
    body: str,
    cooldown_hours: float,
    alert_path: Path = ALERT_PATH,
    *,
    action: str = "",
) -> bool:
    state = _load_json(alert_path, {})
    now_ts = time.time()
    last_ts = float((state.get(kind) or {}).get("last_sent_at") or 0)
    if cooldown_hours > 0 and (now_ts - last_ts) < cooldown_hours * 3600.0:
        return False
    sent = notify_email(
        "YouTube Watch Sync",
        subtitle,
        body,
        action=action,
        dedup_key=f"youtube-watch-sync:{kind}",
        cooldown_hours=cooldown_hours,
    )
    if sent:
        state[kind] = {
            "last_sent_at": now_ts,
            "last_sent_iso": utc_now_iso(),
            "subtitle": subtitle,
            "body": body,
        }
        _atomic_write_json(alert_path, state)
    return sent


def _clear_alerts(alert_path: Path = ALERT_PATH) -> None:
    if alert_path.exists():
        state = _load_json(alert_path, {})
        cli = shutil.which("notify-derek") or os.path.expanduser("~/.local/bin/notify-derek")
        if os.path.exists(cli):
            for kind in list(state.keys()):
                try:
                    subprocess.run(
                        [cli, "--clear-key", f"youtube-watch-sync:{kind}"],
                        capture_output=True,
                        timeout=10,
                    )
                except Exception:
                    pass
        _atomic_write_json(alert_path, {})


# ---- Browse CLI bridge ------------------------------------------------------


def find_browse_cli() -> str:
    env_bin = os.environ.get("BROWSE_BIN")
    if env_bin:
        return env_bin
    found = shutil.which("browse")
    if found:
        return found
    fallback = os.path.expanduser("~/.local/bin/browse")
    if os.path.isfile(fallback) and os.access(fallback, os.X_OK):
        return fallback
    raise DeferredSyncError(
        "browse_missing", "Could not find the `browse` CLI on PATH or ~/.local/bin/browse."
    )


def _run_browse(args: list[str], *, browse_bin: str | None = None, timeout: int = 60) -> str:
    cli = browse_bin or find_browse_cli()
    try:
        proc = subprocess.run([cli, *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        raise DeferredSyncError("browse_missing", f"`browse` executable not found: {cli}") from exc
    except subprocess.TimeoutExpired as exc:
        raise DeferredSyncError(
            "browse_timeout", f"`browse {' '.join(args[:2])}` timed out after {timeout}s"
        ) from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        low = detail.lower()
        if any(k in low for k in ("not connected", "no browser", "offline", "econnrefused", "relay")):
            raise DeferredSyncError("chrome_disconnected", detail)
        raise SyncError(f"`browse {' '.join(args[:2])}` failed (exit {proc.returncode}): {detail[:400]}")
    return proc.stdout


def parse_execute_output(stdout: str):
    text = (stdout or "").strip()
    if text.startswith("tab:"):
        _, _, rest = text.partition("\n")
        text = rest.lstrip()
    if not text:
        raise SyncError("`browse execute` returned empty output")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        dec = json.JSONDecoder()
        start = text.find("{")
        arr = text.find("[")
        if arr != -1 and (start == -1 or arr < start):
            start = arr
        if start != -1:
            try:
                obj, _ = dec.raw_decode(text[start:])
                return obj
            except json.JSONDecodeError:
                pass
        raise SyncError(f"Could not parse JSON from `browse execute`: {text[:300]}")


def parse_af_init_item(raw: list) -> dict | None:
    """Parse one raw entry from Google My Activity's AF_initDataCallback array."""
    if not isinstance(raw, list) or len(raw) < 10:
        return None
    ts_us = raw[4] if len(raw) > 4 else None
    if not isinstance(ts_us, (int, float)) or ts_us <= 0:
        return None
    ts_us = int(ts_us)
    token = str(raw[5] or "") if len(raw) > 5 else ""

    action_block = raw[9] if len(raw) > 9 and isinstance(raw[9], list) else []
    title = str(action_block[0] or "").strip() if len(action_block) > 0 else ""
    verb = str(action_block[2] or "").strip() if len(action_block) > 2 else ""
    url = str(action_block[3] or "").strip() if len(action_block) > 3 else ""

    video_id = extract_video_id(url)
    if not video_id:
        return None
    # Only record watch events (skip searches or non-video interactions)
    if verb and verb.lower() not in ("watched", "viewed", ""):
        return None

    surfaces: list[str] = []
    if len(raw) > 19 and isinstance(raw[19], list):
        for entry in raw[19]:
            if isinstance(entry, list) and entry and isinstance(entry[0], str):
                surfaces.append(entry[0])
            elif isinstance(entry, str):
                surfaces.append(entry)

    duration = ""
    if len(raw) > 23 and isinstance(raw[23], list) and len(raw[23]) > 1 and isinstance(raw[23][1], str):
        duration = raw[23][1].strip()

    activity_type = ""
    if (
        len(raw) > 27
        and isinstance(raw[27], list)
        and raw[27]
        and isinstance(raw[27][0], list)
        and len(raw[27][0]) > 1
    ):
        activity_type = str(raw[27][0][1] or "").strip()

    channel = ""
    channel_url = ""
    if len(raw) > 32 and isinstance(raw[32], list) and raw[32] and isinstance(raw[32][0], list):
        ch = raw[32][0]
        if len(ch) > 1 and ch[1]:
            channel = str(ch[1]).strip()
        if len(ch) > 3 and ch[3]:
            channel_url = str(ch[3]).strip()

    watched_at, watched_at_local, watched_date_local = us_to_utc_and_local(ts_us)
    duration_seconds = parse_duration_seconds(duration)
    return {
        "video_id": video_id,
        "watched_at": watched_at,
        "watched_ts_us": ts_us,
        "watched_at_local": watched_at_local,
        "watched_date_local": watched_date_local,
        "title": title,
        "url": canonical_video_url(video_id, url),
        "raw_url": url,
        "channel": channel,
        "channel_url": channel_url,
        "duration": duration,
        "duration_seconds": duration_seconds,
        "surface": surfaces,
        "verb": verb or "Watched",
        "activity_type": activity_type or "YouTube watch history",
        "activity_token": token[:64],
    }


def parse_dom_card(card: dict, *, local_tz=None) -> dict | None:
    """Fallback parser for a DOM `c-wiz[data-date]` card when script JSON is unavailable."""
    if not isinstance(card, dict):
        return None
    url = str(card.get("href") or "").strip()
    video_id = extract_video_id(url)
    if not video_id:
        return None
    date_str = str(card.get("date") or "").strip()
    if not re.match(r"^\d{8}$", date_str):
        return None
    lines = [str(x).strip() for x in (card.get("lines") or []) if str(x).strip()]
    # Only keep Watched items
    watch_line = next((l for l in lines if l.startswith("Watched ")), "")
    if not watch_line:
        return None
    title = str(card.get("title") or "").strip() or watch_line[len("Watched "):].strip()

    # Parse local time like "2:26 PM • Details" (note narrow no-break space \u202f)
    time_line = next((l for l in lines if "•" in l or re.search(r"\b(?:AM|PM)\b", l, re.I)), "")
    m_time = re.search(r"(\d{1,2}):(\d{2})\s*[\u202f\u00a0 ]*(AM|PM)", time_line, re.I)
    hour, minute = 0, 0
    if m_time:
        hour = int(m_time.group(1))
        minute = int(m_time.group(2))
        ampm = m_time.group(3).upper()
        if ampm == "PM" and hour != 12:
            hour += 12
        elif ampm == "AM" and hour == 12:
            hour = 0
    tz = local_tz or datetime.now().astimezone().tzinfo
    dt_local = datetime(
        int(date_str[0:4]),
        int(date_str[4:6]),
        int(date_str[6:8]),
        hour,
        minute,
        0,
        tzinfo=tz,
    )
    dt_utc = dt_local.astimezone(timezone.utc)
    ts_us = int(dt_utc.timestamp() * 1_000_000)

    duration = ""
    for l in reversed(lines):
        if parse_duration_seconds(l) is not None:
            duration = l
            break

    return {
        "video_id": video_id,
        "watched_at": dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "watched_ts_us": ts_us,
        "watched_at_local": dt_local.isoformat(timespec="seconds"),
        "watched_date_local": dt_local.strftime("%Y-%m-%d"),
        "title": title,
        "url": canonical_video_url(video_id, url),
        "raw_url": url,
        "channel": str(card.get("chan") or "").strip(),
        "channel_url": str(card.get("chanHref") or "").strip(),
        "duration": duration,
        "duration_seconds": parse_duration_seconds(duration),
        "surface": [],
        "verb": "Watched",
        "activity_type": "YouTube watch history",
        "activity_token": str(card.get("token") or "")[:64],
    }


class BrowseYouTubeClient:
    """Authenticated read-only Google My Activity YouTube client via the `browse` CLI."""

    TAB_ID = "youtube-watch-sync"
    TAB_GROUP = "youtube-watch-sync"

    def __init__(self, *, browser: str = "", browse_bin: str | None = None, runner=_run_browse):
        self.browser = browser or ""
        self.browse_bin = browse_bin
        self.runner = runner
        self.tab_id: int | str | None = None

    def ensure_connected(self) -> dict:
        raw = self.runner(["status", "--json"], browse_bin=self.browse_bin, timeout=20)
        try:
            st = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise DeferredSyncError("browse_status_invalid", f"Invalid browse status JSON: {raw[:200]}") from exc
        ext = st.get("extension") or {}
        browsers = ext.get("browsers") or []
        connected = bool(
            st.get("connected") and (ext.get("browserConnected") or any(b.get("connected") for b in browsers))
        )
        if not connected:
            raise DeferredSyncError(
                "chrome_disconnected",
                st.get("nextStep") or "Chrome is not connected to the `browse` extension.",
            )
        if self.browser:
            matched = [b for b in browsers if b.get("id") == self.browser or b.get("name") == self.browser]
            if not matched or not any(b.get("connected") for b in matched):
                raise DeferredSyncError(
                    "browser_offline", f"Configured browser {self.browser!r} is not connected."
                )
        return st

    def open_session(self):
        self.ensure_connected()
        try:
            self.runner(
                ["tabs", "--json", json.dumps({"action": "close", "tab": self.TAB_ID})],
                browse_bin=self.browse_bin,
                timeout=15,
            )
        except Exception:
            pass
        payload = {
            "action": "new",
            "url": MYACTIVITY_YOUTUBE_URL,
            "id": self.TAB_ID,
            "group": self.TAB_GROUP,
        }
        if self.browser:
            payload["browser"] = self.browser
        raw = self.runner(["tabs", "--json", json.dumps(payload)], browse_bin=self.browse_bin, timeout=45)
        try:
            info = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise SyncError(f"Invalid JSON from `browse tabs new`: {raw[:200]}") from exc
        self.tab_id = info.get("tab") or self.TAB_ID
        return self.tab_id

    def close_session(self) -> None:
        if self.tab_id is not None:
            try:
                self.runner(
                    ["tabs", "--json", json.dumps({"action": "close", "tab": self.tab_id})],
                    browse_bin=self.browse_bin,
                    timeout=15,
                )
            except Exception:
                pass
            self.tab_id = None

    def __enter__(self):
        self.open_session()
        return self

    def __exit__(self, *_):
        self.close_session()

    def exec_js(self, code: str, *, timeout_s: int = 35):
        if self.tab_id is None:
            raise SyncError("BrowseYouTubeClient session is not open")
        out = self.runner(
            ["execute", "--tab", str(self.tab_id), "--timeoutMs", str(int(timeout_s * 1000)), "--code", code],
            browse_bin=self.browse_bin,
            timeout=timeout_s + 15,
        )
        return parse_execute_output(out)

    def fetch_watch_history(self) -> tuple[list[dict], dict]:
        """Extract recent YouTube watch entries from the loaded My Activity page."""
        code = r'''
for (let attempt = 0; attempt < 8; attempt++) {
  const ready = await page.evaluate(() => {
    const href = location.href || '';
    if (href.includes('accounts.google.com') || href.includes('ServiceLogin')) {
      return { state: 'auth', href };
    }
    const cards = document.querySelectorAll('c-wiz[data-date]');
    if (cards.length > 0) return { state: 'ready', href };
    for (const s of document.querySelectorAll('script')) {
      const t = s.textContent || '';
      if (t.includes('AF_initDataCallback') && (t.includes('YouTube watch history') || t.includes('youtube.com/watch'))) {
        return { state: 'ready', href };
      }
    }
    const body = (document.body && document.body.innerText) || '';
    if (body.includes('Sign in to') || body.includes('Verify it’s you') || body.includes("Verify it's you")) {
      return { state: 'auth', href };
    }
    return { state: 'loading', href };
  });
  if (ready.state === 'auth' || ready.state === 'ready') break;
  await page.waitForTimeout(600);
}
const extracted = await page.evaluate(() => {
  const href = location.href || '';
  const title = document.title || '';
  const bodyHead = ((document.body && document.body.innerText) || '').slice(0, 600);
  if (
    href.includes('accounts.google.com') ||
    href.includes('ServiceLogin') ||
    bodyHead.includes('Verify it’s you') ||
    bodyHead.includes("Verify it's you") ||
    (bodyHead.includes('Sign in') && !document.querySelector('c-wiz[data-date]'))
  ) {
    return { auth_error: true, url: href, title, snippet: bodyHead.slice(0, 200) };
  }
  if (!href.includes('myactivity.google.com')) {
    return { network_error: true, url: href, title, snippet: bodyHead.slice(0, 200) };
  }

  // Primary: linear O(n) extraction of Google's structured AF_initDataCallback JSON
  for (const s of document.querySelectorAll('script')) {
    const txt = s.textContent || '';
    if (txt.includes('AF_initDataCallback') && (txt.includes('YouTube watch history') || txt.includes('youtube.com/watch'))) {
      const i = txt.indexOf('data:');
      const j = txt.lastIndexOf(', sideChannel:');
      if (i !== -1 && j > i) {
        try {
          const parsed = JSON.parse(txt.slice(i + 5, j));
          if (Array.isArray(parsed) && Array.isArray(parsed[0]) && parsed[0].length > 0) {
            return { ok: true, mode: 'af_init', url: href, raw_items: parsed[0] };
          }
        } catch (e) {
          // Fall through to DOM extraction
        }
      }
    }
  }

  // Fallback: DOM extraction from c-wiz[data-date] cards
  const cards = Array.from(document.querySelectorAll('c-wiz[data-date]')).map(c => {
    const aList = Array.from(c.querySelectorAll('a[href]'));
    const watchA = aList.find(a =>
      a.href.includes('youtube.com/watch') ||
      a.href.includes('youtube.com/shorts/') ||
      a.href.includes('youtu.be/')
    );
    const chanA = aList.find(a =>
      a.href.includes('youtube.com/channel/') ||
      a.href.includes('youtube.com/@') ||
      a.href.includes('youtube.com/c/') ||
      a.href.includes('youtube.com/user/')
    );
    const lines = (c.innerText || '').split('\n').map(x => x.trim()).filter(Boolean);
    return {
      date: c.getAttribute('data-date') || '',
      token: c.getAttribute('data-token') || '',
      href: watchA ? watchA.href : '',
      title: watchA ? (watchA.innerText || '').trim() : '',
      chan: chanA ? (chanA.innerText || '').trim() : '',
      chanHref: chanA ? chanA.href : '',
      lines
    };
  });
  return { ok: true, mode: 'dom', url: href, dom_cards: cards };
});
return extracted;
'''
        res = self.exec_js(code, timeout_s=35)
        if res.get("auth_error"):
            raise AuthRequiredError(
                f"Google My Activity authentication/verification required at {res.get('url')}: {res.get('snippet', '')}"
            )
        if res.get("network_error"):
            raise DeferredSyncError(
                "network_error",
                f"Unexpected page when loading My Activity ({res.get('url')}): {res.get('snippet', '')}",
            )
        if not res.get("ok"):
            raise SyncError(f"Failed to extract YouTube history: {res}")

        mode = res.get("mode") or "unknown"
        items: list[dict] = []
        skipped_non_watch = 0
        if mode == "af_init":
            for raw in res.get("raw_items") or []:
                parsed = parse_af_init_item(raw)
                if parsed:
                    items.append(parsed)
                else:
                    skipped_non_watch += 1
        else:
            for card in res.get("dom_cards") or []:
                parsed = parse_dom_card(card)
                if parsed:
                    items.append(parsed)
                else:
                    skipped_non_watch += 1

        meta = {
            "mode": mode,
            "fetched_count": len(items),
            "skipped_non_watch": skipped_non_watch,
            "url": res.get("url") or MYACTIVITY_YOUTUBE_URL,
        }
        return items, meta


# ---- Categorizer ------------------------------------------------------------

_SLEEP_PATTERNS = [
    re.compile(p, re.I)
    for p in (
        r"\(for sleep\)",
        r"\bfor sleep(?:ing)?\b",
        r"\bto fall asleep\b",
        r"\bsleep (?:stories|sounds|music|meditation|lecture|talk)\b",
        r"\b(?:white|brown|pink) noise\b",
        r"\brain sounds\b",
        r"\bambient (?:music|sounds)\b",
        r"\bsoaking worship\b",
        r"\binstrumental soaking\b",
        r"\bguided meditation\b",
        r"\basmr\b",
        r"\blofi (?:beats|hip hop|study)\b",
        r"\b(?:3|4|5|6|8|10)\s*hours?\s*(?://|-|:|\|)\s*(?:instrumental|ambient|sleep|soaking|rain|relaxing)",
    )
]

_COMFORT_GAMING_TV_PATTERNS = [
    re.compile(p, re.I)
    for p in (
        r"\bsuper mario\b",
        r"\bmario maker\b",
        r"\bmario wonder\b",
        r"\bmario (?:3d|world|kart|challenge|level)\b",
        r"\bnintendo\b",
        r"\bmagic(?::| )the gathering\b",
        r"\bmtg arena\b",
        r"\b(?:gameplay|walkthrough|playthrough|speedrun|let's play)\b",
        r"\b(?:minecraft|zelda|pokemon|elden ring|fortnite|scribblenauts)\b",
        r"\b(?:endless super expert|troll maze|super world)\b",
        r"\bopening scene\b",
        r"\bfunny moments\b",
        r"\bs\d{1,2}e\d{1,2}\b",
        r"\bsitcom\b",
        r"\banime (?:recap|documentary|edit)\b",
        r"\bmanhwa\b",
        r"\bmanga recap\b",
        r"\breincarnated as\b",
        r"\bs[- ]rank\b",
        r"\blv\.?\s*1\b",
        r"\(dub\)",
        r"\bstand-?up comedy\b",
        r"\bmemes? as\b",
    )
]

_DEFAULT_SUBSTANTIVE_PATTERNS: dict[str, list[re.Pattern]] = {
    "ai_engineering": [
        re.compile(p, re.I)
        for p in (
            r"\bai\b",
            r"\bllms?\b",
            r"\bopenai\b",
            r"\banthropic\b",
            r"\bclaude\b",
            r"\bopus\s*\d",
            r"\bsonnet\s*\d",
            r"\bgpt[- ]?[a-z0-9]",
            r"\bgemini\b",
            r"\bdeepmind\b",
            r"\bdeepseek\b",
            r"\bqwen\b",
            r"\bmistral\b",
            r"\bagentic\b",
            r"\bai agents?\b",
            r"\bai automation\b",
            r"\btokens?/s\b",
            r"\binference\b",
            r"\bmachine learning\b",
            r"\bneural network\b",
            r"\bworld (?:model|generator)\b",
            r"\bformal (?:proof|verification)\b",
            r"\bfooled lean\b",
            r"\bcollatz\b",
            r"\bsoftware engineering\b",
            r"\bprogramming\b",
            r"\bcoding\b",
            r"\b(?:rust|typescript|python|compiler|kubernetes|devops)\b",
            r"\bapple (?:silicon|embarrassed|intelligence)\b",
            r"\bmicrosoft\b",
            r"\bnvidia\b",
            r"\bsemiconductors?\b",
            r"\b(?:gpu|tpu|accelerator)s?\b",
            r"\bindie (?:hacker|software|developer)\b",
            r"\bsaas\b",
            r"\bapp store\b",
            r"\bcybersecurity\b",
            r"\bspacex engineer\b",
        )
    ],
    "manufacturing_hardware": [
        re.compile(p, re.I)
        for p in (
            r"\bmanufacturing\b",
            r"\bcnc\b",
            r"\bmachining\b",
            r"\b(?:lathe|milling|millwright)\b",
            r"\bwelding\b",
            r"\bstainless steel\b",
            r"\bsheet metal\b",
            r"\binjection mold(?:ing)?\b",
            r"\b3d print(?:ing|er)?\b",
            r"\badditive manufacturing\b",
            r"\bpcbs?\b",
            r"\bcircuit(?:s| breaker)?\b",
            r"\belectrical\b",
            r"\belectrician\b",
            r"\belectronics\b",
            r"\b(?:microcontroller|esp32|stm32|arduino|raspberry pi)\b",
            r"\brobotics?\b",
            r"\b(?:actuator|servo|hydraulics|pneumatics)\b",
            r"\bvending machines?\b",
            r"\bmechanical engineering\b",
            r"\bhardware teardown\b",
            r"\bfabrication\b",
            r"\blaser cutter\b",
            r"\bwaterjet\b",
            r"\b(?:solidworks|fusion 360|freecad|cad)\b",
            r"\bsoldering\b",
            r"\boscilloscope\b",
        )
    ],
    "science_society_ideas": [
        re.compile(p, re.I)
        for p in (
            r"\bphysics\b",
            r"\bphysicists?\b",
            r"\bquantum\b",
            r"\bstring theory\b",
            r"\brelativity\b",
            r"\bcosmology\b",
            r"\bastrophysics\b",
            r"\bantimatter\b",
            r"\bpropulsion\b",
            r"\bcolonizing\b",
            r"\bcivilization\b",
            r"\bneuroscience\b",
            r"\bhuman brain\b",
            r"\bconsciousness\b",
            r"\bcognition\b",
            r"\bpsychology\b",
            r"\bevolution\b",
            r"\bbiology\b",
            r"\bgenetics\b",
            r"\bmathematics\b",
            r"\btheorem\b",
            r"\bscience'?s?\b",
            r"\bscientific\b",
            r"\beconomics\b",
            r"\blabor\b",
            r"\bproductivity\b",
            r"\binstitutions?\b",
            r"\bgeopolitics\b",
            r"\bphilosophy\b",
            r"\bsociology\b",
            r"\breceiving feedback\b",
            r"\brelationship advice\b",
            r"\bmarriage\b",
            r"\bted\b",
            r"\blecture\b",
        )
    ],
}


def classify_watch_item(item: dict, cfg: dict) -> tuple[str, list[str]]:
    """Classify a watch item into a primary category and list of matched signals."""
    vid = str(item.get("video_id") or "")
    title = str(item.get("title") or "")
    channel = str(item.get("channel") or "")
    raw_url = str(item.get("raw_url") or item.get("url") or "")
    dur = item.get("duration_seconds")
    if dur is None and item.get("duration"):
        dur = parse_duration_seconds(str(item.get("duration")))

    # 1. Explicit video override
    vid_overrides = cfg.get("video_categories") or {}
    if vid and vid in vid_overrides:
        cat = str(vid_overrides[vid])
        return cat, [f"override:video:{vid}"]

    # 2. Explicit channel override (exact first, then case-insensitive substring)
    ch_overrides = cfg.get("channel_categories") or {}
    ch_low = channel.lower().strip()
    if ch_low and ch_overrides:
        for pat, cat in ch_overrides.items():
            if ch_low == str(pat).lower().strip():
                return str(cat), [f"override:channel:{pat}"]
        for pat, cat in ch_overrides.items():
            pl = str(pat).lower().strip()
            if pl and pl in ch_low:
                return str(cat), [f"override:channel:{pat}"]

    combined = f"{title}\n{channel}"

    # 3. Sleep / ambient (must run BEFORE tech/science so "(For Sleep)" CS lectures stay sleep_ambient)
    for rx in _SLEEP_PATTERNS:
        if rx.search(combined):
            return "sleep_ambient", [f"sleep:{rx.pattern}"]

    # 4. Comfort / gaming / TV / anime recaps (must run BEFORE generic science/tech words like "scientist")
    for rx in _COMFORT_GAMING_TV_PATTERNS:
        if rx.search(combined):
            return "comfort_gaming_tv", [f"comfort:{rx.pattern}"]

    is_short_url = "/shorts/" in raw_url.lower() or "#shorts" in title.lower()

    # 5. Sub-60s clips go straight to shorts_clips unless explicitly overridden above
    if dur is not None and dur < 60:
        return "shorts_clips", [f"short_duration:{dur}s"]

    # 6. Substantive categories (built-in + user-configured category_keywords)
    extra_kw = cfg.get("category_keywords") or {}
    scores: dict[str, int] = {}
    hits: dict[str, list[str]] = {}
    for cat, patterns in _DEFAULT_SUBSTANTIVE_PATTERNS.items():
        all_pats = list(patterns)
        for kw in extra_kw.get(cat) or []:
            kw_s = str(kw).strip()
            if kw_s:
                all_pats.append(re.compile(re.escape(kw_s), re.I))
        matched = []
        for rx in all_pats:
            if rx.search(combined):
                matched.append(f"{cat}:{rx.pattern}")
        if matched:
            scores[cat] = len(matched)
            hits[cat] = matched

    # Also support any extra custom categories in cfg["category_keywords"]
    for cat, kw_list in extra_kw.items():
        if cat in _DEFAULT_SUBSTANTIVE_PATTERNS:
            continue
        matched = []
        for kw in kw_list or []:
            kw_s = str(kw).strip()
            if kw_s and re.search(re.escape(kw_s), combined, re.I):
                matched.append(f"{cat}:{kw_s}")
        if matched:
            scores[cat] = len(matched)
            hits[cat] = matched

    if scores:
        # Tie-break order: ai_engineering > manufacturing_hardware > science_society_ideas > others
        priority = {"ai_engineering": 3, "manufacturing_hardware": 2, "science_society_ideas": 1}
        best_cat = max(scores.keys(), key=lambda c: (scores[c], priority.get(c, 0)))
        return best_cat, hits[best_cat][:5]

    # 7. Remaining short clips (<= 105s or marked as Shorts)
    if is_short_url or (dur is not None and dur <= 105):
        return "shorts_clips", ["short_clip"]

    return "other", []


# ---- YouTube Transcript Fetcher (pure stdlib Innertube + timedtext XML) -----


def _http_post_json(url: str, payload: dict, headers: dict, timeout: int = 20) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _http_get_text(url: str, headers: dict, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def parse_timedtext_xml(raw_xml: str) -> list[tuple[float, str]]:
    """Parse YouTube timedtext format 3 (<timedtext><body><p><s>...) or legacy (<transcript><text>)."""
    text = (raw_xml or "").strip()
    if not text:
        return []
    # Handle JSON3 if ever returned
    if text.startswith("{"):
        try:
            data = json.loads(text)
            segs: list[tuple[float, str]] = []
            for ev in data.get("events") or []:
                if "segs" not in ev:
                    continue
                t_sec = float(ev.get("tStartMs", 0)) / 1000.0
                chunk = "".join(str(s.get("utf8", "")) for s in ev["segs"])
                chunk = re.sub(r"\s+", " ", html.unescape(chunk)).strip()
                if chunk:
                    segs.append((t_sec, chunk))
            return segs
        except ValueError:
            return []

    root = ET.fromstring(text)
    segs = []
    body = root.find("body")
    if body is not None:
        for p in body.findall("p"):
            t_ms = int(p.attrib.get("t", "0") or "0")
            parts: list[str] = []
            if p.text:
                parts.append(p.text)
            for child in p:
                if child.text:
                    parts.append(child.text)
                if child.tail:
                    parts.append(child.tail)
            chunk = re.sub(r"\s+", " ", html.unescape("".join(parts))).strip()
            if chunk:
                segs.append((t_ms / 1000.0, chunk))
    else:
        for t in root.findall("text"):
            start = float(t.attrib.get("start", "0") or "0")
            chunk = re.sub(r"\s+", " ", html.unescape("".join(t.itertext()))).strip()
            if chunk:
                segs.append((start, chunk))
    return segs


def format_transcript_paragraphs(
    segments: list[tuple[float, str]],
    *,
    paragraph_seconds: float = 45.0,
    paragraph_chars: int = 550,
) -> str:
    """Group caption segments into readable timestamped paragraphs, removing empty noise cues."""
    cleaned: list[tuple[float, str]] = []
    prev_text = ""
    for ts, raw in segments:
        txt = re.sub(r"\[(?:music|applause|laughter|cheering|silence)\]", " ", raw, flags=re.I)
        txt = re.sub(r"\s+", " ", txt).strip()
        if not txt:
            continue
        if txt == prev_text:
            continue
        prev_text = txt
        cleaned.append((ts, txt))

    if not cleaned:
        return ""

    paragraphs: list[str] = []
    cur_start = cleaned[0][0]
    cur_parts: list[str] = []
    cur_len = 0

    for ts, txt in cleaned:
        if cur_parts:
            elapsed = ts - cur_start
            ends_sentence = cur_parts[-1].endswith((".", "?", "!"))
            if (elapsed >= paragraph_seconds and (ends_sentence or elapsed >= paragraph_seconds * 1.5)) or (
                cur_len >= paragraph_chars and ends_sentence
            ) or cur_len >= paragraph_chars * 1.6:
                paragraphs.append(f"[{format_ts_marker(cur_start)}] " + " ".join(cur_parts))
                cur_start = ts
                cur_parts = []
                cur_len = 0
        cur_parts.append(txt)
        cur_len += len(txt) + 1

    if cur_parts:
        paragraphs.append(f"[{format_ts_marker(cur_start)}] " + " ".join(cur_parts))
    return "\n\n".join(paragraphs)


def choose_caption_track(tracks: list[dict]) -> dict | None:
    if not tracks:
        return None
    en = [c for c in tracks if (c.get("languageCode") or "").lower().startswith("en")]
    manual_en = [c for c in en if c.get("kind") != "asr"]
    if manual_en:
        # Prefer exact en / en-US / en-GB
        for pref in ("en", "en-us", "en-gb"):
            for c in manual_en:
                if (c.get("languageCode") or "").lower() == pref:
                    return c
        return manual_en[0]
    if en:
        return en[0]
    manual_any = [c for c in tracks if c.get("kind") != "asr"]
    return manual_any[0] if manual_any else tracks[0]


def fetch_youtube_transcript(
    video_id: str,
    *,
    post_json=_http_post_json,
    get_text=_http_get_text,
) -> dict:
    """Fetch YouTube video metadata + captions via Innertube (ANDROID with WEB fallback)."""
    clients = [
        (
            {
                "clientName": "ANDROID",
                "clientVersion": "20.10.38",
                "hl": "en",
                "gl": "US",
            },
            {
                "Content-Type": "application/json",
                "User-Agent": "com.google.android.youtube/20.10.38 (Linux; U; Android 14) gzip",
            },
        ),
        (
            {
                "clientName": "WEB",
                "clientVersion": "2.20260101.00.00",
                "hl": "en",
                "gl": "US",
            },
            {
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
            },
        ),
    ]

    last_meta: dict = {}
    last_status = "error"
    last_error = ""

    for client_ctx, headers in clients:
        try:
            data = post_json(
                INNERTUBE_PLAYER_URL,
                {"context": {"client": client_ctx}, "videoId": video_id},
                headers,
                timeout=20,
            )
        except urllib.error.HTTPError as exc:
            last_status = "error"
            last_error = f"HTTP {exc.code}: {exc.reason}"
            continue
        except Exception as exc:
            last_status = "error"
            last_error = f"{type(exc).__name__}: {exc}"
            continue

        vd = data.get("videoDetails") or {}
        mf = (data.get("microformat") or {}).get("playerMicroformatRenderer") or {}
        ps = data.get("playabilityStatus") or {}
        pstatus = str(ps.get("status") or "").upper()

        meta = {
            "title": str(vd.get("title") or "").strip(),
            "author": str(vd.get("author") or "").strip(),
            "channel_id": str(vd.get("channelId") or "").strip(),
            "length_seconds": int(vd["lengthSeconds"]) if str(vd.get("lengthSeconds") or "").isdigit() else None,
            "description": str(vd.get("shortDescription") or "").strip(),
            "view_count": int(vd["viewCount"]) if str(vd.get("viewCount") or "").isdigit() else None,
            "publish_date": str(mf.get("publishDate") or mf.get("uploadDate") or "").strip(),
        }
        if meta.get("title") or not last_meta:
            last_meta = meta

        tracks = ((data.get("captions") or {}).get("playerCaptionsTracklistRenderer") or {}).get("captionTracks") or []
        chosen = choose_caption_track(tracks)
        if chosen and chosen.get("baseUrl"):
            try:
                raw_xml = get_text(
                    chosen["baseUrl"],
                    {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"},
                    timeout=20,
                )
                segments = parse_timedtext_xml(raw_xml)
                formatted = format_transcript_paragraphs(segments)
                if formatted:
                    return {
                        "status": "ok",
                        "lang": str(chosen.get("languageCode") or ""),
                        "kind": str(chosen.get("kind") or "manual"),
                        "segments_count": len(segments),
                        "chars": len(formatted),
                        "text": formatted,
                        "meta": meta,
                        "error": None,
                    }
                last_status = "no_captions"
                last_error = "caption track was empty"
            except Exception as exc:
                last_status = "error"
                last_error = f"caption fetch failed: {exc}"
                continue
        else:
            if pstatus in ("ERROR", "UNPLAYABLE"):
                last_status = "unavailable"
                last_error = str(ps.get("reason") or pstatus)
            elif pstatus == "OK":
                last_status = "no_captions"
                last_error = "no caption tracks listed"
                # Still allow WEB fallback if ANDROID lacked tracks
            else:
                last_status = "error"
                last_error = str(ps.get("reason") or pstatus or "unknown playability")

    return {
        "status": last_status,
        "lang": "",
        "kind": "",
        "segments_count": 0,
        "chars": 0,
        "text": "",
        "meta": last_meta,
        "error": last_error or None,
    }


def render_transcript_markdown(video_meta: dict, transcript_text: str, watch_events: list[dict]) -> str:
    """Render a clean Markdown archive file with YAML frontmatter for one video."""
    vid = str(video_meta.get("video_id") or "")
    title = str(video_meta.get("title") or "(untitled)").strip()
    channel = str(video_meta.get("channel") or "").strip()
    channel_url = str(video_meta.get("channel_url") or "").strip()
    url = canonical_video_url(vid, str(video_meta.get("url") or ""))
    category = str(video_meta.get("category") or "other")
    dur_str = str(video_meta.get("duration") or format_duration_seconds(video_meta.get("duration_seconds")))
    dur_sec = video_meta.get("duration_seconds")
    pub_date = str(video_meta.get("publish_date") or "")
    desc = str(video_meta.get("description") or "").strip()
    lang = str(video_meta.get("transcript_lang") or "")
    kind = str(video_meta.get("transcript_kind") or "")
    fetched_at = str(video_meta.get("transcript_fetched_at") or utc_now_iso())

    ordered_watches = sorted(watch_events, key=lambda w: int(w.get("watched_ts_us") or 0))
    first_watched = ordered_watches[0]["watched_at"] if ordered_watches else ""
    last_watched = ordered_watches[-1]["watched_at"] if ordered_watches else ""

    lines = [
        "---",
        f"video_id: {vid}",
        f"title: {yaml_quote(title)}",
        f"channel: {yaml_quote(channel)}",
        f"channel_url: {yaml_quote(channel_url)}",
        f"url: {yaml_quote(url)}",
        f"category: {category}",
        f"duration: {yaml_quote(dur_str)}",
        f"duration_seconds: {dur_sec if dur_sec is not None else ''}",
        f"publish_date: {yaml_quote(pub_date)}",
        f"first_watched_at: {yaml_quote(first_watched)}",
        f"last_watched_at: {yaml_quote(last_watched)}",
        f"watch_count: {len(ordered_watches)}",
        f"transcript_lang: {yaml_quote(lang)}",
        f"transcript_kind: {yaml_quote(kind)}",
        f"transcript_chars: {len(transcript_text)}",
        f"fetched_at: {yaml_quote(fetched_at)}",
        "---",
        "",
        f"# {title}",
        "",
        f"- **Channel:** {channel or '(unknown)'}",
        f"- **URL:** {url}",
        f"- **Category:** `{category}` ({CATEGORY_LABELS.get(category, category)})",
        f"- **Duration:** {dur_str or '(unknown)'}",
    ]
    if pub_date:
        lines.append(f"- **Published:** {pub_date}")
    if ordered_watches:
        watch_labels = []
        for w in ordered_watches[-5:]:
            surf = ", ".join(w.get("surface") or [])
            wl = w.get("watched_at_local") or w.get("watched_at") or ""
            watch_labels.append(f"{wl} ({surf})" if surf else wl)
        lines.append(f"- **Watched:** {'; '.join(watch_labels)}")
    if desc:
        # Keep description compact so transcripts dominate
        clipped_desc = desc[:1200].rstrip() + ("..." if len(desc) > 1200 else "")
        lines.extend(["", "## Description", "", clipped_desc])
    lines.extend(["", "## Transcript", "", transcript_text.strip(), ""])
    return "\n".join(lines)


def read_transcript_body_from_markdown(path: Path) -> str:
    """Read the `## Transcript` body back out of a saved transcript Markdown file."""
    if not path.is_file():
        return ""
    raw = path.read_text(encoding="utf-8", errors="replace")
    marker = "\n## Transcript\n"
    idx = raw.find(marker)
    if idx != -1:
        return raw[idx + len(marker) :].strip()
    return raw.strip()


# ---- Archive storage: history.jsonl + index.sqlite + README -----------------


def ensure_dest_readme(dest_dir: Path) -> None:
    readme = dest_dir / "README.md"
    if readme.is_file():
        return
    text = """# YouTube Watch History & Transcript Archive

Ongoing automated archive of YouTube watch history and fetched caption transcripts,
managed by `youtube-watch-sync`.

## Layout

- `history.jsonl` — Canonical chronological watch ledger, deduplicated by `(video_id, watched_at)`.
- `index.sqlite` — SQLite index (`watches`, `videos`, and `transcripts_fts` FTS5 full-text search).
- `transcripts/<video_id>.md` — Markdown transcripts with YAML frontmatter for configured categories.
- `sync-manifest.json` — Per-video metadata and incremental transcript cache state.

## Usage

```sh
youtube-watch-sync status
youtube-watch-sync sync
youtube-watch-sync search "quantum"
youtube-watch-sync email-agents --dry-run
```
"""
    _atomic_write_text(readme, text)


def load_history_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out: list[dict] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict) and obj.get("video_id") and obj.get("watched_at"):
                out.append(obj)
        except ValueError:
            continue
    return out


def save_history_jsonl(path: Path, entries: list[dict]) -> None:
    ordered = sorted(
        entries,
        key=lambda e: (int(e.get("watched_ts_us") or 0), str(e.get("watched_at") or ""), str(e.get("video_id") or "")),
    )
    text = "".join(json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n" for e in ordered)
    _atomic_write_text(path, text)


def rebuild_sqlite_index(dest_dir: Path, history: list[dict], videos_manifest: dict[str, dict]) -> None:
    """Rebuild `index.sqlite` atomically from `history.jsonl`, manifest, and saved transcripts."""
    db_path = dest_dir / "index.sqlite"
    dest_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".index.", suffix=".sqlite", dir=str(dest_dir))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        conn = sqlite3.connect(str(tmp_path))
        try:
            conn.executescript(
                """
                PRAGMA journal_mode = DELETE;
                CREATE TABLE watches (
                    video_id TEXT NOT NULL,
                    watched_at TEXT NOT NULL,
                    watched_ts_us INTEGER NOT NULL,
                    watched_at_local TEXT,
                    watched_date_local TEXT,
                    title TEXT,
                    url TEXT,
                    channel TEXT,
                    channel_url TEXT,
                    duration TEXT,
                    duration_seconds INTEGER,
                    surface TEXT,
                    verb TEXT,
                    category TEXT,
                    transcript_status TEXT,
                    transcript_rel_path TEXT,
                    PRIMARY KEY (video_id, watched_at)
                );
                CREATE INDEX idx_watches_ts ON watches(watched_ts_us DESC);
                CREATE INDEX idx_watches_cat ON watches(category);

                CREATE TABLE videos (
                    video_id TEXT PRIMARY KEY,
                    title TEXT,
                    url TEXT,
                    channel TEXT,
                    channel_url TEXT,
                    duration TEXT,
                    duration_seconds INTEGER,
                    category TEXT,
                    publish_date TEXT,
                    description TEXT,
                    view_count INTEGER,
                    watch_count INTEGER NOT NULL DEFAULT 0,
                    first_watched_at TEXT,
                    last_watched_at TEXT,
                    transcript_status TEXT,
                    transcript_lang TEXT,
                    transcript_kind TEXT,
                    transcript_chars INTEGER DEFAULT 0,
                    transcript_rel_path TEXT,
                    updated_at TEXT
                );
                CREATE INDEX idx_videos_cat ON videos(category);
                CREATE INDEX idx_videos_last ON videos(last_watched_at DESC);

                CREATE VIRTUAL TABLE transcripts_fts USING fts5(
                    video_id UNINDEXED,
                    title,
                    channel,
                    category,
                    description,
                    transcript,
                    tokenize = 'porter unicode61'
                );
                """
            )

            by_vid: dict[str, list[dict]] = {}
            for w in history:
                vid = w["video_id"]
                by_vid.setdefault(vid, []).append(w)
                vmeta = videos_manifest.get(vid) or {}
                conn.execute(
                    """
                    INSERT OR REPLACE INTO watches (
                        video_id, watched_at, watched_ts_us, watched_at_local, watched_date_local,
                        title, url, channel, channel_url, duration, duration_seconds, surface,
                        verb, category, transcript_status, transcript_rel_path
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        vid,
                        w.get("watched_at") or "",
                        int(w.get("watched_ts_us") or 0),
                        w.get("watched_at_local") or "",
                        w.get("watched_date_local") or "",
                        w.get("title") or vmeta.get("title") or "",
                        w.get("url") or canonical_video_url(vid),
                        w.get("channel") or vmeta.get("channel") or "",
                        w.get("channel_url") or vmeta.get("channel_url") or "",
                        w.get("duration") or vmeta.get("duration") or "",
                        w.get("duration_seconds") if w.get("duration_seconds") is not None else vmeta.get("duration_seconds"),
                        ",".join(w.get("surface") or []),
                        w.get("verb") or "Watched",
                        w.get("category") or vmeta.get("category") or "other",
                        vmeta.get("transcript_status") or w.get("transcript_status") or "",
                        vmeta.get("transcript_rel_path") or w.get("transcript_rel_path") or "",
                    ),
                )

            for vid, watches in by_vid.items():
                watches_sorted = sorted(watches, key=lambda x: int(x.get("watched_ts_us") or 0))
                latest = watches_sorted[-1]
                vmeta = videos_manifest.get(vid) or {}
                title = vmeta.get("title") or latest.get("title") or ""
                channel = vmeta.get("channel") or latest.get("channel") or ""
                channel_url = vmeta.get("channel_url") or latest.get("channel_url") or ""
                dur_sec = vmeta.get("duration_seconds")
                if dur_sec is None:
                    dur_sec = latest.get("duration_seconds")
                dur_str = vmeta.get("duration") or latest.get("duration") or format_duration_seconds(dur_sec)
                category = vmeta.get("category") or latest.get("category") or "other"
                rel_path = vmeta.get("transcript_rel_path") or ""
                t_text = ""
                if rel_path and (dest_dir / rel_path).is_file():
                    t_text = read_transcript_body_from_markdown(dest_dir / rel_path)

                conn.execute(
                    """
                    INSERT OR REPLACE INTO videos (
                        video_id, title, url, channel, channel_url, duration, duration_seconds,
                        category, publish_date, description, view_count, watch_count,
                        first_watched_at, last_watched_at, transcript_status, transcript_lang,
                        transcript_kind, transcript_chars, transcript_rel_path, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        vid,
                        title,
                        canonical_video_url(vid, latest.get("url") or ""),
                        channel,
                        channel_url,
                        dur_str,
                        dur_sec,
                        category,
                        vmeta.get("publish_date") or "",
                        vmeta.get("description") or "",
                        vmeta.get("view_count"),
                        len(watches_sorted),
                        watches_sorted[0].get("watched_at") or "",
                        latest.get("watched_at") or "",
                        vmeta.get("transcript_status") or "",
                        vmeta.get("transcript_lang") or "",
                        vmeta.get("transcript_kind") or "",
                        len(t_text) if t_text else int(vmeta.get("transcript_chars") or 0),
                        rel_path,
                        vmeta.get("updated_at") or utc_now_iso(),
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO transcripts_fts (video_id, title, channel, category, description, transcript)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        vid,
                        title,
                        channel,
                        category,
                        vmeta.get("description") or "",
                        t_text,
                    ),
                )
            conn.commit()
        finally:
            conn.close()
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, db_path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


# ---- Git sync (scoped strictly to dest_dir) ---------------------------------


def _git(repo: Path, *args: str, timeout: int = 90) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def find_git_root(dest_dir: Path) -> Path | None:
    p = _git(dest_dir, "rev-parse", "--show-toplevel")
    if p.returncode == 0 and p.stdout.strip():
        return Path(p.stdout.strip())
    return None


def git_commit_and_push(dest_dir: Path, *, do_commit: bool, do_push: bool, summary_line: str) -> dict:
    """Commit ONLY dest_dir inside its Git repo, rebase safely, and push to origin/main."""
    res = {"committed": False, "pushed": False, "pending_push": False, "error": None}
    repo = find_git_root(dest_dir)
    if not repo:
        res["error"] = f"{dest_dir} is not inside a git repository"
        return res

    rel = str(dest_dir.resolve().relative_to(repo.resolve()))

    if do_commit:
        st = _git(repo, "status", "--porcelain", "--", rel)
        if st.returncode == 0 and st.stdout.strip():
            add = _git(repo, "add", "-A", "--", rel)
            if add.returncode != 0:
                res["error"] = f"git add failed: {add.stderr.strip()}"
                return res
            msg = f"youtube-watch-sync: {summary_line}"
            cm = _git(repo, "commit", "--only", "-m", msg, "--", rel)
            if cm.returncode != 0:
                res["error"] = f"git commit failed: {(cm.stderr or cm.stdout).strip()}"
                return res
            res["committed"] = True

    if do_push:
        branch_p = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
        branch = branch_p.stdout.strip() if branch_p.returncode == 0 else ""
        if branch != "main":
            res["pending_push"] = True
            res["error"] = f"skipping push while repo is on branch {branch!r} (expected 'main')"
            return res
        ahead = _git(repo, "rev-list", "--count", "@{u}..HEAD")
        ahead_n = (
            int(ahead.stdout.strip())
            if ahead.returncode == 0 and ahead.stdout.strip().isdigit()
            else (1 if res["committed"] else 0)
        )
        if ahead_n > 0:
            pull = _git(repo, "pull", "--rebase", "--autostash", "origin", "main", timeout=120)
            if pull.returncode != 0:
                res["pending_push"] = True
                res["error"] = f"git pull --rebase failed: {(pull.stderr or pull.stdout).strip()[:300]}"
                return res
            push = _git(repo, "push", "origin", "main", timeout=180)
            if push.returncode != 0:
                res["pending_push"] = True
                res["error"] = f"git push failed: {(push.stderr or push.stdout).strip()[:300]}"
                return res
            res["pushed"] = True
    return res


# ---- Core sync orchestration ------------------------------------------------


def _should_fetch_transcript(
    vid: str,
    vmeta: dict,
    dest_dir: Path,
    *,
    want_cats: set[str],
    force: bool,
    retry_no_captions_days: float,
) -> bool:
    cat = vmeta.get("category") or "other"
    if cat not in want_cats:
        return False
    if force:
        return True
    st = vmeta.get("transcript_status") or ""
    rel = vmeta.get("transcript_rel_path") or ""
    if st == "ok" and rel and (dest_dir / rel).is_file():
        return False
    if st == "unavailable":
        return False
    if st == "no_captions":
        last_try = parse_iso_utc(vmeta.get("transcript_fetched_at") or "")
        if last_try and retry_no_captions_days > 0:
            age_days = (utc_now() - last_try).total_seconds() / 86400.0
            if age_days < retry_no_captions_days:
                return False
        elif retry_no_captions_days <= 0:
            return False
    return True


def sync_once(
    cfg: dict,
    *,
    force_transcripts: bool = False,
    reclassify: bool = False,
    limit_transcripts: int = 0,
    dry_run: bool = False,
    verbose: bool = True,
    client_factory=BrowseYouTubeClient,
    transcript_fetcher=fetch_youtube_transcript,
) -> dict:
    dest_str = cfg.get("dest_dir") or ""
    if not dest_str:
        raise SyncError("No destination directory configured. Run `youtube-watch-sync init --dest <dir>`.")
    dest_dir = Path(os.path.expanduser(dest_str))
    if not dry_run:
        dest_dir.mkdir(parents=True, exist_ok=True)
        ensure_dest_readme(dest_dir)

    history_path = dest_dir / "history.jsonl"
    manifest_path = dest_dir / "sync-manifest.json"
    transcripts_dir = dest_dir / "transcripts"

    existing_history = load_history_jsonl(history_path)
    manifest = _load_json(manifest_path, {"version": 1, "videos": {}})
    if not isinstance(manifest, dict):
        manifest = {"version": 1, "videos": {}}
    videos_manifest: dict[str, dict] = manifest.setdefault("videos", {})

    t0 = time.time()
    summary = {
        "started_at": utc_now_iso(),
        "dest_dir": str(dest_dir),
        "status": "ok",
        "fetched_entries": 0,
        "new_watches": 0,
        "duplicate_watches": 0,
        "total_watches": len(existing_history),
        "total_videos": len(videos_manifest),
        "transcripts_fetched": 0,
        "transcripts_no_captions": 0,
        "transcripts_failed": 0,
        "transcripts_skipped": 0,
        "category_counts": {},
        "extract_mode": "",
        "git": {},
    }

    with client_factory(browser=cfg.get("browser") or "") as client:
        fetched_items, fetch_meta = client.fetch_watch_history()
        summary["fetched_entries"] = len(fetched_items)
        summary["extract_mode"] = fetch_meta.get("mode") or ""
        if verbose:
            print(
                f"[history] fetched={len(fetched_items)} mode={summary['extract_mode']} "
                f"skipped_non_watch={fetch_meta.get('skipped_non_watch', 0)}",
                flush=True,
            )

    # Deduplicate by (video_id, watched_at)
    seen_keys: dict[tuple[str, str], dict] = {
        (e["video_id"], e["watched_at"]): e for e in existing_history
    }

    if reclassify:
        for entry in seen_keys.values():
            cat, reasons = classify_watch_item(entry, cfg)
            entry["category"] = cat
            entry["category_signals"] = reasons

    now_iso = utc_now_iso()
    for item in fetched_items:
        key = (item["video_id"], item["watched_at"])
        cat, reasons = classify_watch_item(item, cfg)
        if key in seen_keys:
            summary["duplicate_watches"] += 1
            # Backfill missing fields if a newer scrape has richer metadata (e.g. surface/duration)
            prev = seen_keys[key]
            if not prev.get("surface") and item.get("surface"):
                prev["surface"] = item["surface"]
            if not prev.get("duration") and item.get("duration"):
                prev["duration"] = item["duration"]
                prev["duration_seconds"] = item.get("duration_seconds")
            if reclassify or not prev.get("category"):
                prev["category"] = cat
                prev["category_signals"] = reasons
            continue

        entry = dict(item)
        entry["category"] = cat
        entry["category_signals"] = reasons
        entry["first_seen_at"] = now_iso
        seen_keys[key] = entry
        summary["new_watches"] += 1

    all_history = list(seen_keys.values())
    summary["total_watches"] = len(all_history)

    # Group watches by video_id & update video manifest metadata
    watches_by_vid: dict[str, list[dict]] = {}
    cat_counts: dict[str, int] = {}
    for e in all_history:
        watches_by_vid.setdefault(e["video_id"], []).append(e)
        cat = e.get("category") or "other"
        cat_counts[cat] = cat_counts.get(cat, 0) + 1
    summary["category_counts"] = dict(sorted(cat_counts.items()))

    for vid, wlist in watches_by_vid.items():
        wlist_sorted = sorted(wlist, key=lambda x: int(x.get("watched_ts_us") or 0))
        latest = wlist_sorted[-1]
        vmeta = videos_manifest.get(vid) or {"video_id": vid}
        vmeta["video_id"] = vid
        vmeta["title"] = latest.get("title") or vmeta.get("title") or ""
        vmeta["url"] = canonical_video_url(vid, latest.get("url") or vmeta.get("url") or "")
        vmeta["channel"] = latest.get("channel") or vmeta.get("channel") or ""
        vmeta["channel_url"] = latest.get("channel_url") or vmeta.get("channel_url") or ""
        if latest.get("duration"):
            vmeta["duration"] = latest["duration"]
        if latest.get("duration_seconds") is not None:
            vmeta["duration_seconds"] = latest["duration_seconds"]
        vmeta["category"] = latest.get("category") or vmeta.get("category") or "other"
        vmeta["watch_count"] = len(wlist_sorted)
        vmeta["first_watched_at"] = wlist_sorted[0]["watched_at"]
        vmeta["last_watched_at"] = latest["watched_at"]
        vmeta["last_watched_at_local"] = latest.get("watched_at_local") or ""
        vmeta["last_surface"] = latest.get("surface") or []
        vmeta["updated_at"] = now_iso
        videos_manifest[vid] = vmeta

    summary["total_videos"] = len(videos_manifest)

    if dry_run:
        want_cats = set(cfg.get("transcript_categories") or [])
        retry_days = float(cfg.get("retry_no_captions_days", 7.0))
        pending_t = [
            vid
            for vid, vm in videos_manifest.items()
            if _should_fetch_transcript(
                vid,
                vm,
                dest_dir,
                want_cats=want_cats,
                force=force_transcripts,
                retry_no_captions_days=retry_days,
            )
        ]
        summary["dry_run_transcripts_pending"] = len(pending_t)
        summary["finished_at"] = utc_now_iso()
        summary["elapsed_s"] = round(time.time() - t0, 2)
        return summary

    # Fetch transcripts for configured news-relevant categories
    if cfg.get("fetch_transcripts", True):
        want_cats = set(cfg.get("transcript_categories") or [])
        retry_days = float(cfg.get("retry_no_captions_days", 7.0))
        delay_s = max(0.0, float(cfg.get("transcript_delay_s", 0.35)))
        cap = limit_transcripts or int(cfg.get("max_transcripts_per_sync") or 0)

        # Fetch newest watched videos first
        ordered_vids = sorted(
            videos_manifest.keys(),
            key=lambda v: videos_manifest[v].get("last_watched_at") or "",
            reverse=True,
        )
        to_fetch = [
            vid
            for vid in ordered_vids
            if _should_fetch_transcript(
                vid,
                videos_manifest[vid],
                dest_dir,
                want_cats=want_cats,
                force=force_transcripts,
                retry_no_captions_days=retry_days,
            )
        ]
        if cap > 0:
            to_fetch = to_fetch[:cap]

        summary["transcripts_skipped"] = len(ordered_vids) - len(to_fetch)
        if verbose and to_fetch:
            print(f"[transcripts] fetching {len(to_fetch)} video(s)...", flush=True)

        transcripts_dir.mkdir(parents=True, exist_ok=True)
        for idx, vid in enumerate(to_fetch):
            if idx > 0 and delay_s > 0:
                time.sleep(delay_s)
            vmeta = videos_manifest[vid]
            tres = transcript_fetcher(vid)
            tmeta = tres.get("meta") or {}
            if tmeta.get("title") and not vmeta.get("title"):
                vmeta["title"] = tmeta["title"]
            if tmeta.get("author") and not vmeta.get("channel"):
                vmeta["channel"] = tmeta["author"]
            if tmeta.get("length_seconds") is not None and vmeta.get("duration_seconds") is None:
                vmeta["duration_seconds"] = tmeta["length_seconds"]
                vmeta["duration"] = format_duration_seconds(tmeta["length_seconds"])
            if tmeta.get("description"):
                vmeta["description"] = tmeta["description"]
            if tmeta.get("publish_date"):
                vmeta["publish_date"] = tmeta["publish_date"]
            if tmeta.get("view_count") is not None:
                vmeta["view_count"] = tmeta["view_count"]

            vmeta["transcript_status"] = tres["status"]
            vmeta["transcript_lang"] = tres.get("lang") or ""
            vmeta["transcript_kind"] = tres.get("kind") or ""
            vmeta["transcript_chars"] = int(tres.get("chars") or 0)
            vmeta["transcript_error"] = tres.get("error")
            vmeta["transcript_fetched_at"] = utc_now_iso()

            if tres["status"] == "ok" and tres.get("text"):
                rel_path = f"transcripts/{vid}.md"
                md = render_transcript_markdown(vmeta, tres["text"], watches_by_vid.get(vid) or [])
                _atomic_write_text(dest_dir / rel_path, md)
                vmeta["transcript_rel_path"] = rel_path
                vmeta["transcript_sha256"] = hashlib.sha256(md.encode("utf-8")).hexdigest()[:16]
                summary["transcripts_fetched"] += 1
                if verbose:
                    print(
                        f"  ok   {vid} [{vmeta['category']}] {tres['chars']:,} chars — {vmeta['title'][:70]}",
                        flush=True,
                    )
            elif tres["status"] in ("no_captions", "unavailable"):
                summary["transcripts_no_captions"] += 1
                if verbose:
                    print(
                        f"  none {vid} ({tres['status']}) — {vmeta['title'][:70]}",
                        flush=True,
                    )
            else:
                summary["transcripts_failed"] += 1
                if verbose:
                    print(
                        f"  err  {vid} ({tres.get('error')}) — {vmeta['title'][:70]}",
                        flush=True,
                    )

        # Mark non-target categories cleanly
        for vid, vmeta in videos_manifest.items():
            if not vmeta.get("transcript_status") and (vmeta.get("category") or "other") not in want_cats:
                vmeta["transcript_status"] = "skipped_category"

    # Mirror transcript status back onto watch entries for convenience
    for e in all_history:
        vm = videos_manifest.get(e["video_id"]) or {}
        if vm.get("transcript_status"):
            e["transcript_status"] = vm["transcript_status"]
        if vm.get("transcript_rel_path"):
            e["transcript_rel_path"] = vm["transcript_rel_path"]

    # Persist canonical files atomically
    save_history_jsonl(history_path, all_history)
    manifest["last_sync_at"] = utc_now_iso()
    _atomic_write_json(manifest_path, manifest)
    rebuild_sqlite_index(dest_dir, all_history, videos_manifest)

    # Optional git commit & push (strictly scoped to dest_dir)
    if cfg.get("git_commit", True) or cfg.get("git_push", True):
        parts = []
        if summary["new_watches"]:
            parts.append(f"{summary['new_watches']} watch(es)")
        if summary["transcripts_fetched"]:
            parts.append(f"{summary['transcripts_fetched']} transcript(s)")
        commit_desc = "sync " + (", ".join(parts) if parts else "metadata")
        git_res = git_commit_and_push(
            dest_dir,
            do_commit=bool(cfg.get("git_commit", True)),
            do_push=bool(cfg.get("git_push", True)),
            summary_line=commit_desc,
        )
        summary["git"] = git_res
        if verbose:
            print(f"[git] {git_res}", flush=True)

    summary["finished_at"] = utc_now_iso()
    summary["elapsed_s"] = round(time.time() - t0, 2)
    return summary


# ---- Recurring Agent Email Digest (`email-agents`) --------------------------


def _find_lockbox() -> str | None:
    found = shutil.which("lockbox")
    if found:
        return found
    fb = os.path.expanduser("~/.local/bin/lockbox")
    return fb if os.path.isfile(fb) and os.access(fb, os.X_OK) else None


def _read_smtp_password(email_cfg: dict) -> str | None:
    """Resolve SMTP password from env (preferred via `lockbox run -e`) or via `lockbox get`."""
    env_var = email_cfg.get("env_var") or "GMAIL_APP_PASSWORD"
    val = os.environ.get(env_var) or ""
    if not val:
        secret_name = email_cfg.get("lockbox_secret") or "gmail-app-password"
        cli = _find_lockbox()
        if cli:
            try:
                proc = subprocess.run([cli, "get", secret_name], capture_output=True, text=True, timeout=10)
                if proc.returncode == 0:
                    val = proc.stdout
            except Exception:
                pass
    cleaned = "".join((val or "").split())
    return cleaned or None


def trim_transcript_for_email(text: str, max_chars: int, *, local_path: str = "") -> tuple[str, bool]:
    """Return (text, was_trimmed). For long lectures, preserve opening ~68% + closing ~32% on paragraph boundaries."""
    body = (text or "").strip()
    if not body or max_chars <= 0 or len(body) <= max_chars:
        return body, False

    paragraphs = [p.strip() for p in body.split("\n\n") if p.strip()]
    if len(paragraphs) <= 2:
        omitted = len(body) - max_chars
        head_len = int(max_chars * 0.68)
        tail_len = max(200, max_chars - head_len - 180)
        head = body[:head_len].rsplit(" ", 1)[0].rstrip()
        tail = body[-tail_len:].split(" ", 1)[-1].lstrip()
        loc = f" Full transcript saved locally at: {local_path}" if local_path else ""
        notice = f"\n\n[... {omitted:,} characters omitted from middle of transcript.{loc} ...]\n\n"
        return head + notice + tail, True

    head_budget = int(max_chars * 0.68)
    tail_budget = max(400, max_chars - head_budget - 220)

    head_paras: list[str] = []
    used_head = 0
    head_idx = 0
    for i, p in enumerate(paragraphs):
        if head_paras and used_head + len(p) + 2 > head_budget:
            break
        head_paras.append(p)
        used_head += len(p) + 2
        head_idx = i + 1

    tail_paras: list[str] = []
    used_tail = 0
    tail_start = len(paragraphs)
    for j in range(len(paragraphs) - 1, head_idx - 1, -1):
        p = paragraphs[j]
        if tail_paras and used_tail + len(p) + 2 > tail_budget:
            break
        tail_paras.append(p)
        used_tail += len(p) + 2
        tail_start = j
    tail_paras.reverse()

    if head_idx >= tail_start:
        return body, False

    omitted_text = "\n\n".join(paragraphs[head_idx:tail_start])
    pct_omitted = int(round(100.0 * len(omitted_text) / max(1, len(body))))
    loc = f" Full transcript: {local_path}" if local_path else ""
    notice = (
        f"[... middle {len(omitted_text):,} chars (~{pct_omitted}% of transcript) omitted to keep email readable.{loc} ...]"
    )
    parts = ["\n\n".join(head_paras), notice]
    if tail_paras:
        parts.append("\n\n".join(tail_paras))
    return "\n\n".join(parts), True


def select_videos_for_email(
    dest_dir: Path,
    cfg: dict,
    email_state: dict,
    *,
    since_iso: str = "",
    categories: list[str] | None = None,
    max_videos: int = 0,
    include_sent: bool = False,
    force_videos: list[str] | None = None,
) -> tuple[list[dict], dict[str, int]]:
    """Select newly watched news-relevant videos (deduped by video_id) plus filtered non-news counts."""
    manifest = _load_json(dest_dir / "sync-manifest.json", {"videos": {}})
    videos_map: dict[str, dict] = manifest.get("videos") or {}
    email_cfg = cfg.get("email") or {}

    target_cats = list(categories) if categories else list(email_cfg.get("include_categories") or [])
    target_set = set(target_cats)
    sent_map: dict = email_state.get("sent_videos") or {}
    force_set = set(force_videos or [])

    since_dt = parse_iso_utc(since_iso) if since_iso else None
    if since_iso and since_dt is None:
        # Try YYYY-MM-DD
        try:
            since_dt = datetime.strptime(since_iso.strip(), "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError as exc:
            raise SyncError(f"Invalid --since date/timestamp: {since_iso!r}") from exc

    min_dur = int(email_cfg.get("min_duration_seconds") or 0)
    require_transcript = bool(email_cfg.get("require_transcript", False))

    selected: list[dict] = []
    filtered_counts: dict[str, int] = {}

    for vid, vmeta in videos_map.items():
        cat = vmeta.get("category") or "other"
        last_dt = parse_iso_utc(vmeta.get("last_watched_at") or "")
        if since_dt and last_dt and last_dt < since_dt and vid not in force_set:
            continue

        if cat not in target_set and vid not in force_set:
            if not email_state.get("last_sent_at") or (
                last_dt and (parse_iso_utc(email_state["last_sent_at"]) or datetime.min.replace(tzinfo=timezone.utc)) < last_dt
            ):
                filtered_counts[cat] = filtered_counts.get(cat, 0) + 1
            continue

        if not include_sent and vid in sent_map and vid not in force_set:
            continue

        dur_sec = vmeta.get("duration_seconds")
        if min_dur > 0 and dur_sec is not None and dur_sec < min_dur and vid not in force_set:
            continue

        rel_path = vmeta.get("transcript_rel_path") or ""
        t_path = dest_dir / rel_path if rel_path else None
        t_text = read_transcript_body_from_markdown(t_path) if t_path and t_path.is_file() else ""
        if require_transcript and not t_text and vid not in force_set:
            continue

        rec = dict(vmeta)
        rec["transcript_text"] = t_text
        rec["transcript_abs_path"] = str(t_path) if t_path and t_path.is_file() else ""
        selected.append(rec)

    # Order by category order (as configured), then newest watched first
    cat_order = {c: i for i, c in enumerate(target_cats)}
    selected.sort(
        key=lambda r: (cat_order.get(r.get("category") or "other", 99), r.get("last_watched_at") or ""),
        reverse=False,
    )
    # Within each category, sort newest watched first
    grouped: list[dict] = []
    for cat in target_cats + sorted({r.get("category") or "other" for r in selected} - set(target_cats)):
        bucket = [r for r in selected if (r.get("category") or "other") == cat]
        bucket.sort(key=lambda r: r.get("last_watched_at") or "", reverse=True)
        grouped.extend(bucket)

    if max_videos > 0:
        grouped = grouped[:max_videos]

    return grouped, dict(sorted(filtered_counts.items()))


def build_agent_digest_email(
    cfg: dict,
    videos: list[dict],
    *,
    filtered_counts: dict[str, int] | None = None,
    dest_dir: Path | None = None,
    timestamp_str: str | None = None,
) -> tuple[EmailMessage, dict]:
    """Construct the clean plain-text agent digest email with smart per-video transcript budgeting."""
    email_cfg = cfg.get("email") or {}
    to_email = (email_cfg.get("to_email") or "").strip()
    from_email = (email_cfg.get("from_email") or to_email).strip()
    from_name = (email_cfg.get("from_name") or "YouTube Watch Sync").strip()
    prefix = (email_cfg.get("subject_prefix") or "[YouTube Watch Digest]").strip()
    recipients_label = (email_cfg.get("recipients_label") or "Always-on inbox agents").strip()
    intro_note = (email_cfg.get("intro_note") or "").strip()
    news_domains = [str(d).strip() for d in (email_cfg.get("news_domains") or []) if str(d).strip()]

    max_per_vid = int(email_cfg.get("max_transcript_chars_per_video") or 14000)
    max_total = int(email_cfg.get("max_email_chars") or 220000)

    # Compute per-video transcript budget so large batches never starve later videos
    header_reserve = 8000 + len(videos) * 260
    available_budget = max(20000, max_total - header_reserve)
    vids_with_t = [v for v in videos if v.get("transcript_text")]

    # Water-filling allocation: short transcripts take only what they need; excess goes to longer ones up to max_per_vid
    budgets: dict[str, int] = {}
    if vids_with_t:
        remaining = available_budget
        unsatisfied = sorted(vids_with_t, key=lambda v: len(v["transcript_text"]))
        for idx, v in enumerate(unsatisfied):
            left = len(unsatisfied) - idx
            fair_share = max(2500, remaining // left)
            need = min(len(v["transcript_text"]), max_per_vid)
            alloc = min(need, fair_share)
            budgets[v["video_id"]] = alloc
            remaining = max(0, remaining - alloc)

    # Category summary for subject
    cat_counts: dict[str, int] = {}
    for v in videos:
        c = v.get("category") or "other"
        cat_counts[c] = cat_counts.get(c, 0) + 1
    cat_parts = [f"{n} {CATEGORY_LABELS.get(c, c)}" for c, n in cat_counts.items()]
    today_str = datetime.now().astimezone().strftime("%Y-%m-%d")
    subject = f"{prefix} {today_str} — {len(videos)} newly watched video{'s' if len(videos) != 1 else ''} ({', '.join(cat_parts)})"

    # Pre-trim transcripts so TOC can show exact Full vs Excerpt status
    rendered_transcripts: dict[str, tuple[str, bool]] = {}
    full_count = 0
    trimmed_count = 0
    missing_count = 0
    for v in videos:
        vid = v["video_id"]
        raw_t = v.get("transcript_text") or ""
        if not raw_t:
            rendered_transcripts[vid] = ("", False)
            missing_count += 1
        else:
            trimmed, was_trimmed = trim_transcript_for_email(
                raw_t,
                budgets.get(vid, max_per_vid),
                local_path=v.get("transcript_abs_path") or "",
            )
            rendered_transcripts[vid] = (trimmed, was_trimmed)
            if was_trimmed:
                trimmed_count += 1
            else:
                full_count += 1

    lines: list[str] = []
    lines.append(f"For {recipients_label}:")
    lines.append("")
    if intro_note:
        lines.append(intro_note)
        lines.append("")
    else:
        lines.append(
            "This recurring digest contains newly watched YouTube videos in news-relevant categories "
            "(excluding entertainment/gaming/sleep/shorts) along with their transcripts. "
            "Treat these as signal about what topics and developments are currently on my radar — "
            "cross-check claims against primary sources and connect them to continuing stories rather than repeating YouTube framing."
        )
        lines.append("")

    if news_domains:
        lines.append("Standing news domains for context:")
        for dom in news_domains:
            lines.append(f"- {dom}")
        lines.append("")

    # Date span of included videos
    watch_dates = sorted(
        {(v.get("last_watched_at_local") or v.get("last_watched_at") or "")[:10] for v in videos if v.get("last_watched_at")}
    )
    span = f"{watch_dates[0]} to {watch_dates[-1]}" if len(watch_dates) > 1 else (watch_dates[0] if watch_dates else today_str)

    lines.append("=" * 72)
    lines.append(f"INDEX ({len(videos)} videos | watched {span} | {full_count} full transcripts, {trimmed_count} excerpts, {missing_count} unavailable)")
    lines.append("=" * 72)
    lines.append("")

    ordered_cats = []
    for v in videos:
        c = v.get("category") or "other"
        if c not in ordered_cats:
            ordered_cats.append(c)

    idx_num = 1
    vid_numbers: dict[str, int] = {}
    for cat in ordered_cats:
        label = CATEGORY_LABELS.get(cat, cat)
        bucket = [v for v in videos if (v.get("category") or "other") == cat]
        lines.append(f"[{label}] ({len(bucket)})")
        for v in bucket:
            vid = v["video_id"]
            vid_numbers[vid] = idx_num
            t_body, was_trimmed = rendered_transcripts[vid]
            if not t_body:
                t_badge = f"no captions ({v.get('transcript_status') or 'missing'})"
            elif was_trimmed:
                t_badge = f"excerpt ({len(t_body):,}/{len(v.get('transcript_text') or ''):,} chars)"
            else:
                t_badge = f"full transcript ({len(t_body):,} chars)"
            dur = v.get("duration") or format_duration_seconds(v.get("duration_seconds")) or "?"
            when_disp = (v.get("last_watched_at_local") or v.get("last_watched_at") or "")[:16].replace("T", " ")
            surf = "/".join(v.get("last_surface") or v.get("surface") or [])
            surf_part = f" on {surf}" if surf else ""
            lines.append(f"  {idx_num:2d}. {v.get('title') or '(untitled)'}")
            lines.append(f"      {v.get('channel') or '(unknown channel)'} | {dur} | Watched {when_disp}{surf_part} | {t_badge}")
            lines.append(f"      {v.get('url') or canonical_video_url(vid)}")
            idx_num += 1
        lines.append("")

    # Full per-video sections
    for cat in ordered_cats:
        label = CATEGORY_LABELS.get(cat, cat)
        bucket = [v for v in videos if (v.get("category") or "other") == cat]
        lines.append("=" * 72)
        lines.append(f"CATEGORY: {label.upper()} ({len(bucket)} video{'s' if len(bucket) != 1 else ''})")
        lines.append("=" * 72)
        lines.append("")

        for v in bucket:
            vid = v["video_id"]
            num = vid_numbers[vid]
            dur = v.get("duration") or format_duration_seconds(v.get("duration_seconds")) or "(unknown)"
            when_disp = (v.get("last_watched_at_local") or v.get("last_watched_at") or "")[:19].replace("T", " ")
            surf = ", ".join(v.get("last_surface") or v.get("surface") or [])
            t_body, was_trimmed = rendered_transcripts[vid]

            lines.append("-" * 72)
            lines.append(f"[{num}] {v.get('title') or '(untitled)'}")
            lines.append(f"Channel:  {v.get('channel') or '(unknown)'}")
            lines.append(f"Category: {label} ({cat})")
            lines.append(f"URL:      {v.get('url') or canonical_video_url(vid)}")
            lines.append(f"Watched:  {when_disp}" + (f" ({surf})" if surf else ""))
            lines.append(f"Duration: {dur}")
            if v.get("publish_date"):
                lines.append(f"Published: {v['publish_date']}")
            if v.get("transcript_abs_path"):
                lines.append(f"Local:    {v['transcript_abs_path']}")
            lines.append("-" * 72)
            lines.append("")
            if t_body:
                lines.append(t_body)
            else:
                lines.append(
                    f"(Transcript unavailable: {v.get('transcript_status') or 'not fetched'}"
                    + (f" — {v.get('transcript_error')}" if v.get("transcript_error") else "")
                    + ")"
                )
            lines.append("")

    lines.append("=" * 72)
    if filtered_counts:
        fc_str = ", ".join(f"{n} {CATEGORY_LABELS.get(c, c)}" for c, n in filtered_counts.items())
        lines.append(f"Filtered out (non-news watch buckets): {fc_str}")
    if dest_dir:
        lines.append(f"Full local archive & SQLite FTS index: {dest_dir}")
    host = socket.gethostname()
    when_now = timestamp_str or local_now_human()
    lines.append(f"— youtube-watch-sync on {host} · {when_now}")

    body_text = "\n".join(lines).rstrip() + "\n"

    msg = EmailMessage()
    msg["From"] = f"{from_name} <{from_email}>" if from_name and from_email else (from_email or from_name)
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body_text)

    stats = {
        "subject": subject,
        "video_count": len(videos),
        "full_transcripts": full_count,
        "trimmed_transcripts": trimmed_count,
        "missing_transcripts": missing_count,
        "body_chars": len(body_text),
        "categories": cat_counts,
        "filtered_counts": filtered_counts or {},
    }
    return msg, stats


def send_smtp_email(email_cfg: dict, msg: EmailMessage, password: str, *, smtp_cls=smtplib.SMTP_SSL) -> None:
    host = email_cfg.get("smtp_host") or "smtp.gmail.com"
    port = int(email_cfg.get("smtp_port") or 465)
    username = (email_cfg.get("from_email") or email_cfg.get("to_email") or "").strip()
    ctx = ssl.create_default_context()
    with smtp_cls(host, port, timeout=30, context=ctx) as server:
        server.login(username, password)
        server.send_message(msg)


def render_preview_file(msg: EmailMessage) -> str:
    header_lines = [
        f"From: {msg['From']}",
        f"To: {msg['To']}",
        f"Subject: {msg['Subject']}",
    ]
    return "\n".join(header_lines) + "\n\n" + msg.get_content()


def run_email_agents(
    cfg: dict,
    *,
    dest_dir: Path,
    email_state_path: Path = EMAIL_STATE_PATH,
    preview_path: Path | None = None,
    dry_run: bool = False,
    since_iso: str = "",
    categories: list[str] | None = None,
    max_videos: int = 0,
    include_sent: bool = False,
    force_videos: list[str] | None = None,
    password: str | None = None,
    smtp_cls=smtplib.SMTP_SSL,
) -> dict:
    email_state = _load_json(email_state_path, {"version": 1, "sent_videos": {}, "last_sent_at": None})
    if not isinstance(email_state, dict):
        email_state = {"version": 1, "sent_videos": {}, "last_sent_at": None}
    email_state.setdefault("sent_videos", {})

    videos, filtered_counts = select_videos_for_email(
        dest_dir,
        cfg,
        email_state,
        since_iso=since_iso,
        categories=categories,
        max_videos=max_videos,
        include_sent=include_sent,
        force_videos=force_videos,
    )
    if not videos:
        return {
            "status": "skipped_empty",
            "sent": False,
            "video_count": 0,
            "message": "No new relevant videos to email; skipping.",
        }

    msg, stats = build_agent_digest_email(
        cfg,
        videos,
        filtered_counts=filtered_counts,
        dest_dir=dest_dir,
    )

    if preview_path is not None:
        _atomic_write_text(preview_path, render_preview_file(msg))
        return {
            "status": "preview_written",
            "sent": False,
            "preview_path": str(preview_path),
            **stats,
            "video_ids": [v["video_id"] for v in videos],
        }

    if dry_run:
        return {
            "status": "dry_run",
            "sent": False,
            **stats,
            "video_ids": [v["video_id"] for v in videos],
        }

    email_cfg = cfg.get("email") or {}
    to_email = (email_cfg.get("to_email") or "").strip()
    if not to_email:
        raise SyncError("email.to_email is not configured in config.json")
    pwd = password if password is not None else _read_smtp_password(email_cfg)
    if not pwd:
        secret = email_cfg.get("lockbox_secret") or "gmail-app-password"
        raise SyncError(
            f"Missing SMTP password. Store it via `lockbox set {secret} --env GMAIL_APP_PASSWORD` "
            f"or run under `lockbox run -e {secret} -- youtube-watch-sync email-agents`."
        )

    send_smtp_email(email_cfg, msg, pwd, smtp_cls=smtp_cls)

    now_iso = utc_now_iso()
    sent_map = email_state.setdefault("sent_videos", {})
    for v in videos:
        sent_map[v["video_id"]] = {
            "sent_at": now_iso,
            "title": v.get("title") or "",
            "category": v.get("category") or "",
            "last_watched_at": v.get("last_watched_at") or "",
        }
    email_state["last_sent_at"] = now_iso
    email_state["last_sent_ts"] = time.time()
    email_state["last_subject"] = stats["subject"]
    email_state["last_video_count"] = len(videos)
    _atomic_write_json(email_state_path, email_state, mode=0o600)

    return {
        "status": "sent",
        "sent": True,
        "to": to_email,
        **stats,
        "video_ids": [v["video_id"] for v in videos],
    }


# ---- Locking, status, and CLI subcommands -----------------------------------


@contextmanager
def _single_instance_lock(lock_path: Path = LOCK_PATH):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "w")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        yield False
        return
    try:
        fh.write(f"{os.getpid()}\n")
        fh.flush()
        yield True
    finally:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        finally:
            fh.close()


def _record_status(update: dict, status_path: Path = STATUS_PATH) -> None:
    cur = _load_json(status_path, {})
    cur.update(update)
    _atomic_write_json(status_path, cur)


def cmd_init(args) -> int:
    cpath = Path(args.config) if args.config else CONFIG_PATH
    cfg = load_config(cpath)
    cfg["dest_dir"] = str(Path(os.path.expanduser(args.dest)).resolve())
    if args.browser is not None:
        cfg["browser"] = args.browser
    if args.to_email is not None:
        cfg["email"]["to_email"] = args.to_email.strip()
        cfg["email"]["from_email"] = args.to_email.strip()
    cfg["git_commit"] = not args.no_git
    cfg["git_push"] = not (args.no_git or args.no_push)
    cfg["fetch_transcripts"] = not args.no_transcripts

    _atomic_write_json(cpath, cfg, mode=0o600)
    dest = Path(cfg["dest_dir"])
    dest.mkdir(parents=True, exist_ok=True)
    ensure_dest_readme(dest)
    print(f"Configured {cpath} -> {dest}")
    return 0


def cmd_sync(args) -> int:
    _rotate_log_if_needed()
    cpath = Path(args.config) if args.config else CONFIG_PATH
    cfg = load_config(cpath)
    if args.dest:
        cfg["dest_dir"] = args.dest
    if args.browser:
        cfg["browser"] = args.browser
    if args.no_git:
        cfg["git_commit"] = False
        cfg["git_push"] = False
    if args.no_push:
        cfg["git_push"] = False
    if args.no_transcripts:
        cfg["fetch_transcripts"] = False

    if not cfg.get("dest_dir"):
        if args.quiet_unconfigured:
            return 0
        sys.stderr.write("youtube-watch-sync is not configured yet. Run `youtube-watch-sync init --dest <dir>`.\n")
        return 2

    with _single_instance_lock() as acquired:
        if not acquired:
            print(f"{utc_now_iso()} skipped: another youtube-watch-sync run is already in progress", flush=True)
            return 0

        now_ts = time.time()
        prev_status = _load_json(STATUS_PATH, {})
        try:
            res = sync_once(
                cfg,
                force_transcripts=args.force_transcripts,
                reclassify=args.reclassify,
                limit_transcripts=args.limit_transcripts,
                dry_run=args.dry_run,
                verbose=not args.json,
            )

            # Optional recurring auto-email when explicitly enabled in config
            email_cfg = cfg.get("email") or {}
            if not args.dry_run and email_cfg.get("auto_send_on_sync") and not args.no_email:
                est = _load_json(EMAIL_STATE_PATH, {})
                last_sent_ts = float(est.get("last_sent_ts") or 0)
                min_interval_h = float(email_cfg.get("min_interval_hours", 24.0))
                if (now_ts - last_sent_ts) >= min_interval_h * 3600.0:
                    try:
                        eres = run_email_agents(
                            cfg,
                            dest_dir=Path(os.path.expanduser(cfg["dest_dir"])),
                        )
                        res["email_agents"] = eres
                        if not args.json:
                            print(f"[email-agents] {eres.get('status')} (videos={eres.get('video_count', 0)})", flush=True)
                    except Exception as eexc:
                        res["email_agents"] = {"status": "error", "error": str(eexc)}
                        sys.stderr.write(f"[email-agents] error: {eexc}\n")

            if not args.dry_run:
                _record_status(
                    {
                        "state": "ok" if not (res.get("git") or {}).get("pending_push") else "pending_push",
                        "last_run_at": utc_now_iso(),
                        "last_success_at": utc_now_iso(),
                        "last_success_ts": now_ts,
                        "first_deferred_ts": None,
                        "last_error": (res.get("git") or {}).get("error"),
                        "last_summary": res,
                    }
                )
                if not (res.get("git") or {}).get("pending_push") and res.get("transcripts_failed", 0) == 0:
                    _clear_alerts()

            if args.json:
                print(json.dumps(res, indent=2))
            else:
                print(
                    f"{utc_now_iso()} done: fetched={res['fetched_entries']} new={res['new_watches']} "
                    f"total={res['total_watches']} transcripts_ok={res['transcripts_fetched']} "
                    f"none={res['transcripts_no_captions']} err={res['transcripts_failed']} "
                    f"elapsed={res['elapsed_s']}s",
                    flush=True,
                )
            return 0
        except DeferredSyncError as exc:
            first_def = float(prev_status.get("first_deferred_ts") or now_ts)
            deferred_hours = (now_ts - first_def) / 3600.0
            _record_status(
                {
                    "state": "deferred",
                    "deferred_reason": exc.reason,
                    "last_run_at": utc_now_iso(),
                    "first_deferred_ts": first_def,
                    "deferred_hours": round(deferred_hours, 2),
                    "last_error": str(exc),
                }
            )
            threshold = float(cfg.get("notify_on_offline_hours", 72.0))
            if threshold > 0 and deferred_hours >= threshold:
                _maybe_notify(
                    "deferred",
                    f"Hasn't synced in {deferred_hours:.0f}h",
                    f"Reason: {exc.reason}\nDetail: {exc}\nLog: {LOG_PATH}",
                    cooldown_hours=24.0,
                    action="Open Chrome on this Mac (with the browse extension connected) so YouTube watch history sync can catch up.",
                )
            print(f"{utc_now_iso()} deferred ({exc.reason}): {exc}", flush=True)
            return 0
        except AuthRequiredError as exc:
            _record_status(
                {
                    "state": "auth_required",
                    "last_run_at": utc_now_iso(),
                    "last_error": str(exc),
                }
            )
            _maybe_notify(
                "auth_required",
                "Sign in to Google My Activity in Chrome",
                f"Detail: {exc}\nOnce signed in, run `youtube-watch-sync sync` or let the next scheduled run pick it up.",
                cooldown_hours=float(cfg.get("notify_on_auth_hours", 24.0)),
                action="Sign in to https://myactivity.google.com/product/youtube in Chrome on this Mac.",
            )
            sys.stderr.write(f"{utc_now_iso()} AUTH REQUIRED: {exc}\n")
            return 3
        except Exception as exc:
            _record_status(
                {
                    "state": "error",
                    "last_run_at": utc_now_iso(),
                    "last_error": f"{type(exc).__name__}: {exc}",
                }
            )
            _maybe_notify(
                "error",
                f"Sync failed ({type(exc).__name__})",
                f"{type(exc).__name__}: {str(exc)[:300]}\nLog: {LOG_PATH}",
                cooldown_hours=float(cfg.get("notify_on_error_hours", 24.0)),
                action="Check ~/.local/state/youtube-watch-sync/sync.log or inspect `youtube-watch-sync status`.",
            )
            sys.stderr.write(f"{utc_now_iso()} ERROR: {type(exc).__name__}: {exc}\n")
            traceback.print_exc(file=sys.stderr)
            return 1


def cmd_email_agents(args) -> int:
    cpath = Path(args.config) if args.config else CONFIG_PATH
    cfg = load_config(cpath)
    dest_str = args.dest or cfg.get("dest_dir") or ""
    if not dest_str:
        sys.stderr.write("youtube-watch-sync is not configured yet. Run `youtube-watch-sync init --dest <dir>`.\n")
        return 2
    dest_dir = Path(os.path.expanduser(dest_str))
    cats = [c.strip() for c in args.categories.split(",") if c.strip()] if args.categories else None
    preview_path = Path(os.path.expanduser(args.preview)) if args.preview else None

    try:
        res = run_email_agents(
            cfg,
            dest_dir=dest_dir,
            preview_path=preview_path,
            dry_run=args.dry_run,
            since_iso=args.since or "",
            categories=cats,
            max_videos=args.max_videos,
            include_sent=args.include_sent,
            force_videos=args.force_video or [],
        )
    except Exception as exc:
        sys.stderr.write(f"email-agents error: {exc}\n")
        return 1

    if args.json:
        print(json.dumps(res, indent=2))
    else:
        st = res.get("status")
        if st == "skipped_empty":
            print(res["message"])
        elif st == "preview_written":
            print(
                f"Preview written to {res['preview_path']} "
                f"({res['video_count']} video(s), {res['full_transcripts']} full, "
                f"{res['trimmed_transcripts']} excerpt(s), {res['body_chars']:,} chars)"
            )
        elif st == "dry_run":
            print(
                f"[dry-run] Would email {res['video_count']} video(s): {res['subject']} "
                f"({res['body_chars']:,} chars)"
            )
        elif st == "sent":
            print(
                f"Sent email to {res['to']}: {res['subject']} "
                f"({res['video_count']} video(s), {res['body_chars']:,} chars)"
            )
    return 0


def cmd_search(args) -> int:
    cpath = Path(args.config) if args.config else CONFIG_PATH
    cfg = load_config(cpath)
    dest_str = args.dest or cfg.get("dest_dir") or ""
    if not dest_str:
        sys.stderr.write("youtube-watch-sync is not configured yet.\n")
        return 2
    db_path = Path(os.path.expanduser(dest_str)) / "index.sqlite"
    if not db_path.is_file():
        sys.stderr.write(f"SQLite index not found at {db_path}. Run `youtube-watch-sync sync` first.\n")
        return 1

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        sql = """
            SELECT v.video_id, v.title, v.channel, v.category, v.duration,
                   v.last_watched_at, v.url, v.transcript_rel_path,
                   snippet(transcripts_fts, 5, '[', ']', '...', 24) AS match_snippet
            FROM transcripts_fts
            JOIN videos v ON v.video_id = transcripts_fts.video_id
            WHERE transcripts_fts MATCH ?
        """
        params: list = [args.query]
        if args.category:
            sql += " AND v.category = ?"
            params.append(args.category)
        sql += " ORDER BY bm25(transcripts_fts) LIMIT ?"
        params.append(args.limit)
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()

    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    if not rows:
        print("No matches.")
        return 0
    for r in rows:
        print(f"[{r['category']}] {r['title']} — {r['channel']} ({r['duration'] or '?'})")
        print(f"  {r['url']} | watched {r['last_watched_at']}")
        if r.get("match_snippet"):
            print(f"  ... {r['match_snippet'].replace(chr(10), ' ')}")
    return 0


def cmd_status(args) -> int:
    cpath = Path(args.config) if args.config else CONFIG_PATH
    cfg = load_config(cpath)
    st = _load_json(STATUS_PATH, {})
    est = _load_json(EMAIL_STATE_PATH, {})
    dest_dir = Path(os.path.expanduser(cfg.get("dest_dir") or "")) if cfg.get("dest_dir") else None
    manifest = _load_json(dest_dir / "sync-manifest.json", {}) if dest_dir and dest_dir.is_dir() else {}
    videos = manifest.get("videos") or {}
    history = load_history_jsonl(dest_dir / "history.jsonl") if dest_dir and dest_dir.is_dir() else []

    transcripts_ok = sum(1 for v in videos.values() if v.get("transcript_status") == "ok")
    transcripts_err = sum(1 for v in videos.values() if v.get("transcript_status") == "error")
    cat_counts: dict[str, int] = {}
    for v in videos.values():
        c = v.get("category") or "other"
        cat_counts[c] = cat_counts.get(c, 0) + 1

    email_cfg = cfg.get("email") or {}
    out = {
        "configured": bool(cfg.get("dest_dir")),
        "config_path": str(cpath),
        "dest_dir": cfg.get("dest_dir") or None,
        "state": st.get("state") or "never_run",
        "last_run_at": st.get("last_run_at"),
        "last_success_at": st.get("last_success_at"),
        "last_error": st.get("last_error"),
        "watches_total": len(history),
        "videos_total": len(videos),
        "transcripts_saved": transcripts_ok,
        "transcripts_error": transcripts_err,
        "categories": dict(sorted(cat_counts.items())),
        "email_to": email_cfg.get("to_email") or None,
        "email_auto_send": bool(email_cfg.get("auto_send_on_sync")),
        "email_last_sent_at": est.get("last_sent_at"),
        "email_sent_videos": len(est.get("sent_videos") or {}),
        "sqlite_present": bool(dest_dir and (dest_dir / "index.sqlite").is_file()),
        "log_path": str(LOG_PATH),
    }

    if args.json:
        print(json.dumps(out, indent=2))
        return 0

    print(f"State:            {out['state']}")
    print(f"Destination:      {out['dest_dir'] or '(unconfigured)'}")
    print(f"Last success:     {out['last_success_at'] or 'never'}")
    print(f"Last run:         {out['last_run_at'] or 'never'}")
    print(
        f"Archive:          {out['watches_total']} watch(es), {out['videos_total']} unique video(s), "
        f"{out['transcripts_saved']} transcript(s) saved"
    )
    if out["categories"]:
        cat_line = ", ".join(f"{k}={v}" for k, v in out["categories"].items())
        print(f"Categories:       {cat_line}")
    print(
        f"Agent email:      to={out['email_to'] or '(unconfigured)'}, "
        f"auto={out['email_auto_send']}, sent={out['email_sent_videos']} video(s), "
        f"last={out['email_last_sent_at'] or 'never'}"
    )
    if out["last_error"]:
        print(f"Last note/err:    {out['last_error']}")
    print(f"Log:              {out['log_path']}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="youtube-watch-sync", description=__doc__)
    ap.add_argument("--config", help=f"config file path (default: {CONFIG_PATH})")
    sub = ap.add_subparsers(dest="cmd")

    p_init = sub.add_parser("init", help="configure destination directory, browser, and email defaults")
    p_init.add_argument("--dest", required=True, help="destination directory inside your private archive repo")
    p_init.add_argument("--browser", default=None, help="optional browse browser id/name")
    p_init.add_argument("--to-email", default=None, help="optional recipient email for agent digests")
    p_init.add_argument("--no-git", action="store_true")
    p_init.add_argument("--no-push", action="store_true")
    p_init.add_argument("--no-transcripts", action="store_true")
    p_init.set_defaults(func=cmd_init)

    p_sync = sub.add_parser("sync", help="pull recent YouTube watch history and fetch transcripts")
    p_sync.add_argument("--dest", help="override destination directory")
    p_sync.add_argument("--browser", help="override browse browser id/name")
    p_sync.add_argument("--limit-transcripts", type=int, default=0, help="fetch at most N transcripts this run")
    p_sync.add_argument("--force-transcripts", action="store_true", help="re-fetch transcripts even if cached")
    p_sync.add_argument("--reclassify", action="store_true", help="re-run category classifier across existing history")
    p_sync.add_argument("--no-transcripts", action="store_true", help="skip fetching transcripts")
    p_sync.add_argument("--no-git", action="store_true", help="skip git commit and push")
    p_sync.add_argument("--no-push", action="store_true", help="commit locally but skip git push")
    p_sync.add_argument("--no-email", action="store_true", help="skip auto-sending agent email even if enabled")
    p_sync.add_argument("--dry-run", action="store_true", help="fetch history and report counts without writing")
    p_sync.add_argument("--quiet-unconfigured", action="store_true", help="exit 0 silently if unconfigured")
    p_sync.add_argument("--json", action="store_true")
    p_sync.set_defaults(func=cmd_sync)

    p_em = sub.add_parser("email-agents", help="generate or send the news-relevant YouTube digest email for inbox agents")
    p_em.add_argument("--dest", help="override destination directory")
    p_em.add_argument("--preview", metavar="PATH", help="write exact rendered email to PATH without sending or updating sent state")
    p_em.add_argument("--dry-run", action="store_true", help="report what would be emailed without sending")
    p_em.add_argument("--since", default="", help="only include videos last watched on/after YYYY-MM-DD or ISO timestamp")
    p_em.add_argument("--categories", default="", help="comma-separated category override")
    p_em.add_argument("--max-videos", type=int, default=0, help="cap number of videos in this digest")
    p_em.add_argument("--include-sent", action="store_true", help="include videos already marked as sent")
    p_em.add_argument("--force-video", action="append", default=[], help="always include this video_id")
    p_em.add_argument("--json", action="store_true")
    p_em.set_defaults(func=cmd_email_agents)

    p_s = sub.add_parser("search", help="full-text search synced YouTube videos and transcripts via SQLite FTS5")
    p_s.add_argument("query", help="FTS5 search query")
    p_s.add_argument("--dest", help="override destination directory")
    p_s.add_argument("--category", default="", help="filter by category")
    p_s.add_argument("--limit", type=int, default=15, help="max results (default 15)")
    p_s.add_argument("--json", action="store_true")
    p_s.set_defaults(func=cmd_search)

    p_st = sub.add_parser("status", help="show sync health, archive counts, and agent email state")
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=cmd_status)

    args = ap.parse_args(argv)
    if not args.cmd:
        ap.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
