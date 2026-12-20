#!/usr/bin/env python3
"""Ongoing text-only sync of claude.ai non-code chats and memories to a local Git repo.

Uses Derek's authenticated Chrome profile via the `browse` CLI (opening a single
background tab and closing it in `finally`) to incrementally sync:
  - Structured Melange memory files (`/melange/list` + `/melange/read`)
  - Synthesized memory + user controls (`/memory`) and preferences (`/account_profile`)
  - Claude Projects metadata, instructions, and project docs
  - All active and archived claude.ai conversations (including voice & workspace-upgraded chats)
  - Extracted text from attached text files, PDFs, Office docs, and images (Apple Vision OCR)

Never commits raw binary blobs; caches extracted text locally so each binary is
downloaded and processed at most once. Automatically updates `transcript-index`,
commits only the sync directory, rebases, pushes, and sends throttled macOS alerts
only on actionable failures (e.g. expired login or prolonged outage).
"""

from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from urllib.parse import quote as url_quote

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from extract_text import ExtractCache, VisionOCRWorker, extract_text_from_bytes


CONFIG_DIR = Path(os.environ.get("CLAUDE_SYNC_CONFIG_DIR", os.path.expanduser("~/.config/claude-chat-sync")))
CONFIG_PATH = CONFIG_DIR / "config.json"
STATE_DIR = Path(os.environ.get("CLAUDE_SYNC_STATE_DIR", os.path.expanduser("~/.local/state/claude-chat-sync")))
STATUS_PATH = STATE_DIR / "status.json"
ALERT_PATH = STATE_DIR / "alert.json"
LOCK_PATH = STATE_DIR / "sync.lock"
LOG_PATH = STATE_DIR / "sync.log"
CACHE_DB_PATH = STATE_DIR / "extract-cache.sqlite"
INDEX_SOURCES_PATH = Path(
    os.environ.get(
        "TRANSCRIPT_INDEX_SOURCES",
        os.path.expanduser("~/.config/transcript-index/sources.json"),
    )
)

DEFAULT_CONFIG = {
    "dest_dir": "",
    "org_uuid": "",
    "browser": "",
    "git_commit": True,
    "git_push": True,
    "index_update": True,
    "extract_binaries": True,
    "max_file_bytes": 26_214_400,  # 25 MiB
    "batch_size": 12,
    "notify_on_auth_hours": 24.0,
    "notify_on_offline_hours": 72.0,
    "notify_on_error_hours": 24.0,
}

ROOT_PARENT_UUID = "00000000-0000-4000-8000-000000000000"
MAX_LOG_BYTES = 5 * 1024 * 1024


class SyncError(Exception):
    """Base error for claude-chat-sync."""


class DeferredSyncError(SyncError):
    """Transient unavailability (Chrome closed, extension disconnected, offline)."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


class AuthRequiredError(SyncError):
    """claude.ai session expired, logged out, or blocked by a challenge."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")


def slugify(text: str, max_len: int = 64) -> str:
    s = (text or "").strip().lower()
    s = re.sub(r"['’`]", "", s)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    if len(s) > max_len:
        s = s[:max_len].rstrip("-")
    return s or "untitled"


def yaml_quote(value: str) -> str:
    s = str(value or "")
    s = s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ")
    return f'"{s}"'


def _atomic_write_text(path: Path, text: str, mode: int = 0o644):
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


def _atomic_write_json(path: Path, obj):
    _atomic_write_text(path, json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def _load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _rotate_log_if_needed(log_path: Path = LOG_PATH):
    try:
        if log_path.is_file() and log_path.stat().st_size > MAX_LOG_BYTES:
            prev = log_path.with_suffix(".log.1")
            os.replace(log_path, prev)
    except OSError:
        pass


def notify_email(title: str, subtitle: str, body: str, *, action: str = "", dedup_key: str = "", cooldown_hours: float = 0.0) -> bool:
    """Deliver actionable alerts to the user's inbox via `notify-derek` (never macOS banners)."""
    if os.environ.get("CLAUDE_SYNC_NO_NOTIFY") == "1":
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


def _maybe_notify(kind: str, subtitle: str, body: str, cooldown_hours: float, alert_path: Path = ALERT_PATH, *, action: str = ""):
    state = _load_json(alert_path, {})
    now_ts = time.time()
    last_ts = float((state.get(kind) or {}).get("last_sent_at") or 0)
    if cooldown_hours > 0 and (now_ts - last_ts) < cooldown_hours * 3600.0:
        return False
    sent = notify_email(
        "Claude Chat Sync",
        subtitle,
        body,
        action=action,
        dedup_key=f"claude-chat-sync:{kind}",
        cooldown_hours=cooldown_hours,
    )
    if sent:
        state[kind] = {"last_sent_at": now_ts, "last_sent_iso": utc_now_iso(), "subtitle": subtitle, "body": body}
        _atomic_write_json(alert_path, state)
    return sent


def _clear_alerts(alert_path: Path = ALERT_PATH):
    if alert_path.exists():
        state = _load_json(alert_path, {})
        cli = shutil.which("notify-derek") or os.path.expanduser("~/.local/bin/notify-derek")
        if os.path.exists(cli):
            for kind in list(state.keys()):
                try:
                    subprocess.run([cli, "--clear-key", f"claude-chat-sync:{kind}"], capture_output=True, timeout=10)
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
    raise DeferredSyncError("browse_missing", "Could not find the `browse` CLI on PATH or ~/.local/bin/browse.")


def _run_browse(args: list[str], *, browse_bin: str | None = None, timeout: int = 90) -> str:
    cli = browse_bin or find_browse_cli()
    try:
        proc = subprocess.run([cli, *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        raise DeferredSyncError("browse_missing", f"`browse` executable not found: {cli}") from exc
    except subprocess.TimeoutExpired as exc:
        raise DeferredSyncError("browse_timeout", f"`browse {' '.join(args[:2])}` timed out after {timeout}s") from exc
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


class BrowseClaudeClient:
    """Authenticated read-only claude.ai API client driven through Derek's Chrome via `browse`."""

    TAB_ID = "claude-chat-sync"
    TAB_GROUP = "claude-chat-sync"

    def __init__(self, *, browser: str = "", browse_bin: str | None = None, runner=_run_browse):
        self.browser = browser or ""
        self.browse_bin = browse_bin
        self.runner = runner
        self.tab_id: int | str | None = None

    def ensure_connected(self):
        raw = self.runner(["status", "--json"], browse_bin=self.browse_bin, timeout=20)
        try:
            st = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise DeferredSyncError("browse_status_invalid", f"Invalid browse status JSON: {raw[:200]}") from exc
        ext = st.get("extension") or {}
        browsers = ext.get("browsers") or []
        connected = bool(st.get("connected") and (ext.get("browserConnected") or any(b.get("connected") for b in browsers)))
        if not connected:
            raise DeferredSyncError(
                "chrome_disconnected",
                st.get("nextStep") or "Chrome is not connected to the `browse` extension.",
            )
        if self.browser:
            matched = [b for b in browsers if b.get("id") == self.browser or b.get("name") == self.browser]
            if not matched or not any(b.get("connected") for b in matched):
                raise DeferredSyncError("browser_offline", f"Configured browser {self.browser!r} is not connected.")
        return st

    def open_session(self):
        self.ensure_connected()
        # Close any leftover stale tab with our fixed id first so we always start clean.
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
            "url": "https://claude.ai/new",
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

    def close_session(self):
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

    def exec_js(self, code: str, *, timeout_s: int = 120):
        if self.tab_id is None:
            raise SyncError("BrowseClaudeClient session is not open")
        out = self.runner(
            ["execute", "--tab", str(self.tab_id), "--timeoutMs", str(int(timeout_s * 1000)), "--code", code],
            browse_bin=self.browse_bin,
            timeout=timeout_s + 20,
        )
        return parse_execute_output(out)

    def _exec_to_file(self, page_eval_fn_src: str, arg, *, timeout_s: int = 180):
        """Run an async function inside the page, stream its JSON in bounded slices to temp part files (staying well under QuickJS's 64MB limit), and reassemble in Python."""
        prefix = f"claude-sync-{os.getpid()}-{int(time.time() * 1000)}"
        wrapper = f"""
const __meta = await page.evaluate(async (__arg) => {{
  const __fn = {page_eval_fn_src};
  const __val = await __fn(__arg);
  const __str = JSON.stringify(__val);
  window.__ccsBuf = __str;
  return {{ len: __str.length }};
}}, {json.dumps(arg)});
const __step = 70000;
const __flushAt = 560000;
const __paths = [];
let __buf = [];
let __bufLen = 0;
let __partIdx = 0;
for (let __off = 0; __off < __meta.len; __off += __step) {{
  const __chunk = await page.evaluate(([s, e]) => window.__ccsBuf.slice(s, e), [__off, __off + __step]);
  __buf.push(__chunk);
  __bufLen += __chunk.length;
  if (__bufLen >= __flushAt) {{
    const __p = await files.write({json.dumps(prefix)} + '.' + (__partIdx++) + '.part', __buf.join(''));
    __paths.push(__p);
    __buf = [];
    __bufLen = 0;
  }}
}}
if (__buf.length || !__paths.length) {{
  const __p = await files.write({json.dumps(prefix)} + '.' + (__partIdx++) + '.part', __buf.join(''));
  __paths.push(__p);
  __buf = [];
}}
await page.evaluate(() => {{ delete window.__ccsBuf; }});
return {{ paths: __paths, len: __meta.len, ok: true }};
"""
        meta = self.exec_js(wrapper, timeout_s=timeout_s)
        part_paths = [Path(p) for p in (meta.get("paths") or [])]
        chunks: list[str] = []
        try:
            for p in part_paths:
                chunks.append(p.read_text(encoding="utf-8"))
        finally:
            for p in part_paths:
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
        return json.loads("".join(chunks))

    def resolve_org(self, preferred_org_uuid: str = "") -> dict:
        code = f"""
await page.waitForTimeout(1200);
const url = page.url();
if (!url.includes('claude.ai') || url.includes('/login')) {{
  return {{ auth_error: true, reason: 'redirected', url }};
}}
return await page.evaluate(async (pref) => {{
  let r;
  try {{
    r = await fetch('/api/organizations', {{ credentials: 'include' }});
  }} catch (e) {{
    return {{ network_error: true, message: String(e) }};
  }}
  if (r.status === 401 || r.status === 403) {{
    return {{ auth_error: true, status: r.status }};
  }}
  if (!r.ok) {{
    return {{ http_error: true, status: r.status, body: (await r.text()).slice(0, 300) }};
  }}
  const orgs = await r.json();
  if (!Array.isArray(orgs) || !orgs.length) {{
    return {{ auth_error: true, reason: 'no_orgs' }};
  }}
  let chosen = pref ? orgs.find(o => o.uuid === pref) : null;
  if (!chosen) {{
    chosen = orgs.find(o => Array.isArray(o.capabilities) && o.capabilities.includes('chat')) || orgs[0];
  }}
  return {{ ok: true, org: {{ uuid: chosen.uuid, name: chosen.name, capabilities: chosen.capabilities || [] }} }};
}}, {json.dumps(preferred_org_uuid)});
"""
        res = self.exec_js(code, timeout_s=45)
        if res.get("network_error"):
            raise DeferredSyncError("network_error", res.get("message") or "Network error reaching claude.ai")
        if res.get("auth_error"):
            raise AuthRequiredError(
                f"claude.ai authentication required ({res.get('reason') or res.get('status')}); sign in via Chrome."
            )
        if not res.get("ok"):
            raise SyncError(f"Failed to list claude.ai organizations: {res}")
        return res["org"]

    def fetch_memory_bundle(self, org_uuid: str, existing_melange_versions: dict[str, str]) -> dict:
        """Fetch summary memory, settings, preferences, projects, and changed melange files."""
        fn_src = """async ({ orgId, existingVersions }) => {
  const out = {};
  async function getJson(url) {
    const r = await fetch(url, { credentials: 'include' });
    if (r.status === 401 || r.status === 403) throw new Error('AUTH_' + r.status);
    if (!r.ok) return { _status: r.status };
    return await r.json();
  }
  async function postJson(url, body) {
    const r = await fetch(url, {
      method: 'POST', credentials: 'include',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
    if (r.status === 401 || r.status === 403) throw new Error('AUTH_' + r.status);
    if (!r.ok) return { _status: r.status };
    return await r.json();
  }

  out.memory = await getJson(`/api/organizations/${orgId}/memory`);
  out.memory_settings = await getJson(`/api/organizations/${orgId}/memory/settings`);
  out.account_profile = await getJson('/api/account_profile');

  // Melange structured memory files
  const mlist = await postJson(`/api/organizations/${orgId}/melange/list`, {});
  const mfiles = Array.isArray(mlist.data) ? mlist.data : [];
  out.melange_list = mfiles;
  out.melange_contents = {};
  for (const f of mfiles) {
    const key = f.path;
    const ver = `${f.version || ''}|${f.updated_at || ''}`;
    if (existingVersions[key] && existingVersions[key] === ver) continue;
    const rd = await postJson(`/api/organizations/${orgId}/melange/read`, { path: key });
    if (rd && typeof rd.content === 'string') {
      out.melange_contents[key] = rd;
    }
  }

  // Projects (including harmony projects) + docs
  const projs = await getJson(`/api/organizations/${orgId}/projects?include_harmony_projects=true&limit=200&with_own_projects=true`);
  out.projects = [];
  if (Array.isArray(projs)) {
    for (const p of projs) {
      const detail = await getJson(`/api/organizations/${orgId}/projects/${p.uuid}`);
      const docs = await getJson(`/api/organizations/${orgId}/projects/${p.uuid}/docs`);
      const files = await getJson(`/api/organizations/${orgId}/projects/${p.uuid}/files`);
      out.projects.push({
        summary: p,
        detail: detail && !detail._status ? detail : p,
        docs: Array.isArray(docs) ? docs : [],
        files: Array.isArray(files) ? files : [],
      });
    }
  }
  return out;
}"""
        try:
            return self._exec_to_file(
                fn_src,
                {"orgId": org_uuid, "existingVersions": existing_melange_versions},
                timeout_s=120,
            )
        except Exception as exc:
            if "AUTH_401" in str(exc) or "AUTH_403" in str(exc):
                raise AuthRequiredError(str(exc)) from exc
            raise

    def list_all_conversations(self, org_uuid: str) -> list[dict]:
        """List every active and archived conversation, merging v1 and paginated v2."""
        fn_src = """async (orgId) => {
  const byId = new Map();
  function merge(list) {
    for (const c of (list || [])) {
      if (!c || !c.uuid) continue;
      const prev = byId.get(c.uuid);
      if (!prev) {
        byId.set(c.uuid, c);
      } else {
        byId.set(c.uuid, { ...prev, ...c });
      }
    }
  }

  const r1 = await fetch(`/api/organizations/${orgId}/chat_conversations`, { credentials: 'include' });
  if (r1.status === 401 || r1.status === 403) return { auth_error: r1.status };
  if (r1.ok) {
    const d1 = await r1.json();
    if (Array.isArray(d1)) merge(d1);
  }

  for (const archived of ['false', 'true']) {
    let cursor = null;
    for (let p = 0; p < 100; p++) {
      const qs = new URLSearchParams({ limit: '100', archived });
      if (cursor) qs.set('cursor', cursor);
      const r2 = await fetch(`/api/organizations/${orgId}/chat_conversations_v2?${qs}`, { credentials: 'include' });
      if (r2.status === 401 || r2.status === 403) return { auth_error: r2.status };
      if (!r2.ok) break;
      const j2 = await r2.json();
      merge(j2.data || []);
      if (!j2.has_more || !j2.next_cursor) break;
      cursor = j2.next_cursor;
    }
  }

  const items = Array.from(byId.values()).sort((a, b) =>
    String(b.updated_at || b.created_at || '').localeCompare(String(a.updated_at || a.created_at || ''))
  );
  // Return compact metadata fields (keeps list transfer tiny and fast)
  const compact = items.map(c => ({
    uuid: c.uuid,
    name: c.name || '',
    created_at: c.created_at || '',
    updated_at: c.updated_at || '',
    model: c.model || '',
    platform: c.platform || 'CLAUDE_AI',
    is_archived: !!c.is_archived,
    is_starred: !!c.is_starred,
    live_status: c.live_status || '',
    workspace_session_id: c.workspace_session_id || '',
    current_leaf_message_uuid: c.current_leaf_message_uuid || '',
    project: c.project || null,
    project_uuid: c.project_uuid || null,
  }));
  return { ok: true, items: compact };
}"""
        res = self._exec_to_file(fn_src, org_uuid, timeout_s=120)
        if res.get("auth_error"):
            raise AuthRequiredError(f"claude.ai returned HTTP {res['auth_error']} while listing conversations.")
        return res.get("items") or []

    def fetch_conversations_batch(self, org_uuid: str, items: list[dict]) -> list[dict]:
        """Fetch full message trees for a batch of conversations with bounded concurrency + retries."""
        specs = [
            {
                "uuid": it["uuid"],
                "workspace_session_id": it.get("workspace_session_id") or "",
                "live_status": it.get("live_status") or "",
            }
            for it in items
        ]
        fn_src = """async ({ orgId, specs }) => {
  const sleep = (ms) => new Promise(r => setTimeout(r, ms));

  async function fetchRetry(url, headers = {}) {
    let lastStatus = 0;
    for (let attempt = 0; attempt < 4; attempt++) {
      const r = await fetch(url, { credentials: 'include', headers });
      lastStatus = r.status;
      if (r.status === 401 || r.status === 403) return { auth_error: r.status };
      if (r.ok) return { ok: true, data: await r.json() };
      if (r.status === 429 || r.status >= 500) {
        const ra = Number(r.headers.get('retry-after') || 0);
        const waitMs = ra > 0 ? Math.min(ra * 1000, 15000) : (800 * Math.pow(2, attempt));
        await sleep(waitMs);
        continue;
      }
      return { ok: false, status: r.status, error: (await r.text()).slice(0, 200) };
    }
    return { ok: false, status: lastStatus, error: 'max_retries' };
  }

  const results = new Array(specs.length);
  let cursor = 0;
  const concurrency = 3;

  async function worker() {
    while (true) {
      const idx = cursor++;
      if (idx >= specs.length) break;
      const spec = specs[idx];
      const url = `/api/organizations/${orgId}/chat_conversations/${spec.uuid}?tree=True&rendering_mode=messages&render_all_tools=true`;
      const res = await fetchRetry(url);
      if (res.auth_error) {
        results[idx] = { uuid: spec.uuid, auth_error: res.auth_error };
        continue;
      }
      if (!res.ok) {
        results[idx] = { uuid: spec.uuid, ok: false, status: res.status, error: res.error };
        continue;
      }
      const detail = res.data;
      let fallbackEvents = null;
      const msgs = detail.chat_messages || [];
      const last = msgs.length ? msgs[msgs.length - 1] : null;
      if (spec.workspace_session_id && (!msgs.length || (last && last.sender === 'human'))) {
        const evRes = await fetchRetry(
          `/v1/code/sessions/${spec.workspace_session_id}/events`,
          { 'anthropic-version': '2023-06-01' }
        );
        if (evRes.ok && evRes.data && Array.isArray(evRes.data.data)) {
          fallbackEvents = evRes.data.data;
        }
      }
      results[idx] = { uuid: spec.uuid, ok: true, detail, fallback_events: fallbackEvents };
      await sleep(100);
    }
  }

  await Promise.all(Array.from({ length: Math.min(concurrency, specs.length) }, () => worker()));
  return results;
}"""
        results = self._exec_to_file(fn_src, {"orgId": org_uuid, "specs": specs}, timeout_s=240)
        for item in results:
            if item.get("auth_error"):
                raise AuthRequiredError(f"claude.ai returned HTTP {item['auth_error']} fetching conversation.")
        return results

    def download_files_batch(
        self,
        specs: list[dict],
        *,
        max_bytes: int = 26_214_400,
        max_batch_bytes: int = 5_000_000,
    ) -> list[dict]:
        """Download multiple files inside one Chrome call, streaming base64 via chunked _exec_to_file."""
        if not specs:
            return []
        fn_src = """async ({ specs, maxBytes, maxBatchBytes }) => {
  const out = [];
  let totalBytes = 0;

  for (const spec of specs) {
    if (totalBytes >= maxBatchBytes) {
      out.push({ file_uuid: spec.file_uuid, deferred_batch: true });
      continue;
    }
    let done = false;
    for (const url of (spec.urls || [])) {
      if (!url) continue;
      try {
        const r = await fetch(url, { credentials: 'include' });
        if (r.status === 401 || r.status === 403) {
          return { auth_error: r.status };
        }
        if (!r.ok) continue;
        const cl = Number(r.headers.get('content-length') || 0);
        if (cl > maxBytes) {
          out.push({ file_uuid: spec.file_uuid, skipped: 'too_large', size: cl, ct: r.headers.get('content-type') || '' });
          done = true;
          break;
        }
        const buf = await r.arrayBuffer();
        if (buf.byteLength > maxBytes) {
          out.push({ file_uuid: spec.file_uuid, skipped: 'too_large', size: buf.byteLength, ct: r.headers.get('content-type') || '' });
          done = true;
          break;
        }
        totalBytes += buf.byteLength;
        const bytes = new Uint8Array(buf);
        let bin = '';
        const chunk = 0x8000;
        for (let i = 0; i < bytes.length; i += chunk) {
          bin += String.fromCharCode(...bytes.subarray(i, i + chunk));
        }
        out.push({
          file_uuid: spec.file_uuid,
          ok: true,
          b64: btoa(bin),
          size: bytes.length,
          ct: r.headers.get('content-type') || '',
          url,
        });
        done = true;
        break;
      } catch (e) {
        // try next url
      }
    }
    if (!done) {
      out.push({ file_uuid: spec.file_uuid, ok: false, error: 'all_urls_failed' });
    }
  }
  return { ok: true, items: out };
}"""
        payload = self._exec_to_file(
            fn_src,
            {"specs": specs, "maxBytes": int(max_bytes), "maxBatchBytes": int(max_batch_bytes)},
            timeout_s=240,
        )
        if payload.get("auth_error"):
            raise AuthRequiredError(f"claude.ai returned HTTP {payload['auth_error']} downloading attachments.")
        return payload.get("items") or []


# ---- Conversation tree linearization & Markdown rendering -------------------


def linearize_messages(chat_messages: list[dict], current_leaf_uuid: str | None) -> tuple[list[dict], list[dict]]:
    """Return (active_path, alternate_messages) preserving full tree fidelity."""
    msgs = [m for m in (chat_messages or []) if isinstance(m, dict)]
    if not msgs:
        return [], []
    by_uuid = {m["uuid"]: m for m in msgs if m.get("uuid")}
    if current_leaf_uuid and current_leaf_uuid in by_uuid:
        active = []
        seen = set()
        cur = current_leaf_uuid
        while cur and cur in by_uuid and cur not in seen:
            seen.add(cur)
            node = by_uuid[cur]
            active.append(node)
            parent = node.get("parent_message_uuid")
            if not parent or parent == ROOT_PARENT_UUID:
                break
            cur = parent
        active.reverse()
        alts = [m for m in msgs if m.get("uuid") not in seen]
        alts.sort(key=lambda m: (m.get("index") if m.get("index") is not None else 10**9, m.get("created_at") or ""))
        return active, alts

    ordered = sorted(
        msgs,
        key=lambda m: (m.get("index") if m.get("index") is not None else 10**9, m.get("created_at") or ""),
    )
    return ordered, []


def _extract_fallback_assistant_turns(fallback_events: list[dict] | None, active_messages: list[dict]) -> list[dict]:
    """Extract trailing assistant text from workspace session events if missing in chat_messages."""
    if not fallback_events:
        return []
    last_ts = ""
    if active_messages:
        last_ts = str(active_messages[-1].get("created_at") or "")
    # Events come newest-first from /v1/code/sessions/{id}/events
    chron = list(reversed(fallback_events))
    extra = []
    for ev in chron:
        if ev.get("event_type") != "assistant":
            continue
        ts = str(ev.get("created_at") or "")
        if last_ts and ts and ts <= last_ts:
            continue
        payload = ev.get("payload") or {}
        if payload.get("isSynthetic") or payload.get("isMeta") or payload.get("parent_tool_use_id"):
            continue
        msg = payload.get("message") or {}
        content = msg.get("content")
        texts = []
        if isinstance(content, str) and content.strip():
            texts.append(content.strip())
        elif isinstance(content, list):
            for blk in content:
                if isinstance(blk, dict) and blk.get("type") == "text" and (blk.get("text") or "").strip():
                    texts.append(blk["text"].strip())
        if texts:
            extra.append({
                "uuid": ev.get("event_id") or "",
                "sender": "assistant",
                "created_at": ts,
                "content": [{"type": "text", "text": "\n\n".join(texts)}],
                "attachments": [],
                "files": [],
            })
    return extra


def collect_message_files(msg: dict) -> list[dict]:
    """Deduplicate files across msg['files'] and msg['files_v2'] preserving order."""
    out = []
    seen = set()
    for key in ("files", "files_v2"):
        for f in msg.get(key) or []:
            if not isinstance(f, dict):
                continue
            fid = f.get("file_uuid") or f.get("uuid") or f.get("id") or ""
            if fid and fid in seen:
                continue
            if fid:
                seen.add(fid)
            out.append(f)
    return out


def candidate_file_urls(org_uuid: str, f: dict, *, conv_uuid: str = "") -> list[str]:
    """Build prioritized download URLs for a claude.ai message file."""
    fid = f.get("file_uuid") or f.get("uuid") or ""
    kind = (f.get("file_kind") or "").lower()
    wiggle_path = f.get("path") or ""
    urls: list[str] = []

    def add(u):
        if u and isinstance(u, str) and u not in urls:
            urls.append(u)

    doc_asset = f.get("document_asset") if isinstance(f.get("document_asset"), dict) else {}
    orig_asset = f.get("original_asset") if isinstance(f.get("original_asset"), dict) else {}
    prev_asset = f.get("preview_asset") if isinstance(f.get("preview_asset"), dict) else {}

    if kind == "document":
        add(doc_asset.get("url"))
        if fid:
            add(f"/api/{org_uuid}/files/{fid}/document_pdf")
            add(f"/api/organizations/{org_uuid}/files/{fid}/contents")
        if conv_uuid and wiggle_path:
            add(f"/api/organizations/{org_uuid}/conversations/{conv_uuid}/wiggle/download-file?path={url_quote(wiggle_path, safe='')}")
    elif kind == "image":
        add(orig_asset.get("url"))
        if fid:
            add(f"/api/organizations/{org_uuid}/files/{fid}/contents")
        if conv_uuid and wiggle_path:
            add(f"/api/organizations/{org_uuid}/conversations/{conv_uuid}/wiggle/download-file?path={url_quote(wiggle_path, safe='')}")
        add(prev_asset.get("url"))
        add(f.get("preview_url"))
        if fid:
            add(f"/api/{org_uuid}/files/{fid}/preview")
    else:
        if conv_uuid and wiggle_path:
            add(f"/api/organizations/{org_uuid}/conversations/{conv_uuid}/wiggle/download-file?path={url_quote(wiggle_path, safe='')}")
        add(orig_asset.get("url"))
        add(doc_asset.get("url"))
        if fid:
            add(f"/api/organizations/{org_uuid}/files/{fid}/contents")
            add(f"/api/{org_uuid}/files/{fid}/document_pdf")
        add(prev_asset.get("url"))
        add(f.get("preview_url"))
    return urls


def _safe_fence(text: str, lang: str = "") -> str:
    """Wrap text in a Markdown fence guaranteed not to collide with inner backticks."""
    longest = 2
    for m in re.finditer(r"`{3,}", text or ""):
        longest = max(longest, len(m.group(0)))
    fence = "`" * (longest + 1)
    return f"{fence}{lang}\n{text}\n{fence}"


def _format_size(n: int | None) -> str:
    if not n or n <= 0:
        return "unknown size"
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


def _summarize_tool_use(block: dict) -> tuple[str | None, str | None]:
    """Return (artifact_markdown_or_None, compact_tool_line_or_None) for a tool_use block."""
    name = str(block.get("name") or "tool")
    inp = block.get("input") if isinstance(block.get("input"), dict) else {}

    # Inline text artifacts created or updated inside the conversation
    if name in ("artifacts", "create_artifact", "update_artifact") or (
        "artifact" in name.lower() and isinstance(inp.get("content"), str)
    ):
        content = inp.get("content") or inp.get("new_str") or ""
        title = inp.get("title") or inp.get("id") or "Artifact"
        cmd = inp.get("command") or "create"
        atype = inp.get("type") or inp.get("language") or ""
        if content.strip():
            lang = ""
            if "html" in atype:
                lang = "html"
            elif "svg" in atype:
                lang = "svg"
            elif "markdown" in atype:
                lang = "markdown"
            elif "react" in atype or "jsx" in atype:
                lang = "jsx"
            elif "mermaid" in atype:
                lang = "mermaid"
            elif inp.get("language"):
                lang = str(inp["language"])
            header = f"### Artifact ({cmd}): {title}" + (f" (`{atype}`)" if atype else "")
            return f"{header}\n\n{_safe_fence(content.strip(), lang)}", None
        return None, f"{name}({cmd}): {title}"

    # Compact 1-line summary for all other tool calls
    detail = ""
    for k in ("query", "q", "url", "path", "file_path", "command", "pattern", "title", "topic"):
        v = inp.get(k)
        if isinstance(v, str) and v.strip():
            detail = v.strip().replace("\n", " ")[:140]
            break
    return None, (f"{name}: {detail}" if detail else name)


def render_message_body(msg: dict, extracted_by_uuid: dict[str, dict]) -> tuple[str, bool]:
    """Render one claude.ai message to Markdown; return (body_text, has_attachments)."""
    parts: list[str] = []
    tool_lines: list[str] = []
    has_attachments = False

    content = msg.get("content")
    if isinstance(content, list) and content:
        for blk in content:
            if not isinstance(blk, dict):
                continue
            btype = blk.get("type")
            if btype == "text":
                txt = (blk.get("text") or "").strip()
                if txt:
                    parts.append(txt)
            elif btype == "tool_use":
                art_md, tline = _summarize_tool_use(blk)
                if art_md:
                    parts.append(art_md)
                if tline:
                    tool_lines.append(tline)
    else:
        legacy = (msg.get("text") or "").strip()
        if legacy:
            parts.append(legacy)

    if tool_lines:
        ledger = "\n".join(f"> [Tool] {ln}" for ln in tool_lines[:20])
        if len(tool_lines) > 20:
            ledger += f"\n> [Tool] ... (+{len(tool_lines) - 20} more tool calls)"
        parts.append(ledger)

    # Inline text attachments (`attachments[]` — pasted text, excerpts, docs Claude already extracted)
    for att in msg.get("attachments") or []:
        if not isinstance(att, dict):
            continue
        has_attachments = True
        fname = att.get("file_name") or "attachment.txt"
        ftype = att.get("file_type") or "text"
        fsize = _format_size(att.get("file_size"))
        extracted = (att.get("extracted_content") or "").strip()
        if extracted:
            parts.append(
                f"### Attachment: `{fname}` (`{ftype}`, {fsize})\n\n"
                + _safe_fence(extracted, "text")
            )
        else:
            parts.append(f"> [Attachment: `{fname}` (`{ftype}`, {fsize}) — empty]")

    # Binary/uploaded files (`files[]` / `files_v2[]`) with locally extracted text
    for f in collect_message_files(msg):
        has_attachments = True
        fid = f.get("file_uuid") or f.get("uuid") or ""
        fname = f.get("file_name") or (fid or "file")
        fkind = f.get("file_kind") or "file"
        mtype = f.get("media_type") or fkind
        fsize = _format_size(f.get("size_bytes"))
        ext = extracted_by_uuid.get(fid) if fid else None
        if ext and (ext.get("text") or "").strip():
            method = ext.get("method") or "extracted"
            parts.append(
                f"### Attachment: `{fname}` (`{mtype}`, {fsize}, extracted via `{method}`)\n\n"
                + _safe_fence(ext["text"].strip(), "text")
            )
        elif ext:
            method = ext.get("method") or "none"
            err = ext.get("error")
            reason = "no text detected" if method in ("vision_ocr_no_text", "pdftotext_empty", "empty") else (
                f"no extractable text ({method})" if not err else f"extraction skipped: {err}"
            )
            parts.append(f"> [Attachment: `{fname}` (`{mtype}`, {fsize}) — {reason}]")
        else:
            parts.append(f"> [Attachment: `{fname}` (`{mtype}`, {fsize})]")

    return "\n\n".join(p for p in parts if p).strip(), has_attachments


def _fmt_ts_human(ts: str | None) -> str:
    if not ts:
        return ""
    s = str(ts)
    if len(s) >= 16:
        return s[:16].replace("T", " ") + " UTC"
    return s


def render_conversation_markdown(
    summary: dict,
    detail: dict,
    extracted_by_uuid: dict[str, dict],
    *,
    fallback_events: list[dict] | None = None,
) -> tuple[str, int]:
    """Render one claude.ai conversation as YAML-frontmatter Markdown; return (markdown, turn_count)."""
    uuid = str(detail.get("uuid") or summary.get("uuid") or "")
    title = str(detail.get("name") or summary.get("name") or "").strip() or "(untitled)"
    created_at = str(detail.get("created_at") or summary.get("created_at") or "")
    updated_at = str(detail.get("updated_at") or summary.get("updated_at") or "")
    model = str(detail.get("model") or summary.get("model") or "")
    platform = str(detail.get("platform") or summary.get("platform") or "CLAUDE_AI")
    archived = bool(detail.get("is_archived") or summary.get("is_archived"))
    starred = bool(detail.get("is_starred") or summary.get("is_starred"))
    proj_obj = detail.get("project") or summary.get("project")
    project_name = proj_obj.get("name") if isinstance(proj_obj, dict) else ""
    project_uuid = detail.get("project_uuid") or (proj_obj.get("uuid") if isinstance(proj_obj, dict) else "") or ""

    active, alts = linearize_messages(
        detail.get("chat_messages") or [],
        detail.get("current_leaf_message_uuid") or summary.get("current_leaf_message_uuid"),
    )
    extra_turns = _extract_fallback_assistant_turns(fallback_events, active)
    if extra_turns:
        active = [*active, *extra_turns]

    rendered_turns: list[str] = []
    turn_seq = 0
    for msg in active:
        body, has_att = render_message_body(msg, extracted_by_uuid)
        if not body:
            continue
        turn_seq += 1
        sender = (msg.get("sender") or "").lower()
        role = "user" if sender in ("human", "user") else "assistant"
        origin = ("attachment" if has_att else "human") if role == "user" else "assistant"
        speaker = "Derek" if role == "user" else "Claude"
        ts = str(msg.get("created_at") or "")
        muuid = str(msg.get("uuid") or "")
        ts_disp = f" ({_fmt_ts_human(ts)})" if ts else ""
        rendered_turns.append(
            f"<!-- turn:{turn_seq} role:{role} origin:{origin} ts:{ts} uuid:{muuid} -->\n"
            f"## {speaker}{ts_disp}\n\n{body}"
        )

    alt_blocks: list[str] = []
    for msg in alts:
        body, has_att = render_message_body(msg, extracted_by_uuid)
        if not body:
            continue
        sender = (msg.get("sender") or "").lower()
        role = "user" if sender in ("human", "user") else "assistant"
        origin = ("attachment" if has_att else "human") if role == "user" else "assistant"
        speaker = "Derek" if role == "user" else "Claude"
        ts = str(msg.get("created_at") or "")
        muuid = str(msg.get("uuid") or "")
        ts_disp = f" ({_fmt_ts_human(ts)})" if ts else ""
        alt_blocks.append(
            f"<!-- alt role:{role} origin:{origin} ts:{ts} uuid:{muuid} -->\n"
            f"### {speaker}{ts_disp} (alternate branch)\n\n{body}"
        )

    fm_lines = [
        "---",
        f"uuid: {uuid}",
        f"title: {yaml_quote(title)}",
        f"url: https://claude.ai/chat/{uuid}",
        f"created_at: {created_at}",
        f"updated_at: {updated_at}",
        f"model: {yaml_quote(model)}",
        f"platform: {platform}",
        f"archived: {'true' if archived else 'false'}",
        f"starred: {'true' if starred else 'false'}",
    ]
    if project_name or project_uuid:
        fm_lines.append(f"project: {yaml_quote(project_name or project_uuid)}")
        if project_uuid:
            fm_lines.append(f"project_uuid: {project_uuid}")
    fm_lines.append(f"turn_count: {turn_seq}")
    fm_lines.append("---")

    doc_parts = ["\n".join(fm_lines), f"# {title}"]
    if rendered_turns:
        doc_parts.append("\n\n---\n\n".join(rendered_turns))
    else:
        doc_parts.append("*(No text turns in conversation)*")

    if alt_blocks:
        doc_parts.append("## Alternate branches\n\n" + "\n\n---\n\n".join(alt_blocks))

    return "\n\n".join(doc_parts).rstrip() + "\n", turn_seq


def transcript_rel_path(uuid: str, title: str, created_at: str) -> str:
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", created_at or "")
    if m:
        yyyy, mm, dd = m.group(1), m.group(2), m.group(3)
    else:
        yyyy, mm, dd = "unknown", "00", "0000-00-00"
    date_prefix = f"{yyyy}-{mm}-{dd}" if m else "undated"
    short_id = uuid.split("-")[0][:8] if uuid else "unknown"
    return f"transcripts/{yyyy}/{mm}/{date_prefix}--{slugify(title)}--{short_id}.md"


# ---- Memory writing ---------------------------------------------------------


def write_memory_bundle(dest_dir: Path, bundle: dict, manifest: dict) -> dict:
    """Write synthesized memory, preferences, projects, and melange markdown files."""
    mem_dir = dest_dir / "memory"
    melange_dir = mem_dir / "melange"
    projects_dir = mem_dir / "projects"
    mem_dir.mkdir(parents=True, exist_ok=True)
    melange_dir.mkdir(parents=True, exist_ok=True)
    projects_dir.mkdir(parents=True, exist_ok=True)

    written = 0
    changed = False

    # 1. Synthesized summary + controls (/api/organizations/{org}/memory)
    mem_obj = bundle.get("memory") or {}
    if isinstance(mem_obj, dict) and not mem_obj.get("_status"):
        mem_text = (mem_obj.get("memory") or "").strip()
        controls = [str(c).strip() for c in (mem_obj.get("controls") or []) if str(c).strip()]
        updated_at = str(mem_obj.get("updated_at") or "")
        controls_ver = str(mem_obj.get("controls_version") or "")
        settings = bundle.get("memory_settings") or {}
        mode = settings.get("memory_mode") if isinstance(settings, dict) else ""

        lines = [
            "---",
            "source: claude.ai/memory",
            f"updated_at: {updated_at}",
            f"memory_mode: {yaml_quote(mode or '')}",
            f"controls_version: {yaml_quote(controls_ver)}",
            "---",
            "",
            "# Claude.ai Synthesized Memory",
            "",
        ]
        if mem_text:
            lines.append(mem_text)
        else:
            lines.append("*(Empty)*")
        if controls:
            lines.extend(["", "## User Memory Controls", ""])
            for c in controls:
                lines.append(f"- {c}")
        content = "\n".join(lines).rstrip() + "\n"
        target = mem_dir / "summary.md"
        if not target.is_file() or target.read_text(encoding="utf-8") != content:
            _atomic_write_text(target, content)
            written += 1
            changed = True

    # 2. Preferences & memory settings (/api/account_profile + /memory/settings)
    prof = bundle.get("account_profile") or {}
    mset = bundle.get("memory_settings") or {}
    if isinstance(prof, dict) and not prof.get("_status"):
        conv_pref = (prof.get("conversation_preferences") or "").strip()
        cw_inst = (prof.get("cowork_global_instructions") or "").strip()
        work_fn = (prof.get("work_function") or "").strip()
        lines = [
            "---",
            "source: claude.ai/account_profile",
            f"memory_mode: {yaml_quote(str(mset.get('memory_mode') or ''))}",
            f"saffron_enabled: {'true' if mset.get('enabled_saffron') else 'false'}",
            f"saffron_search_enabled: {'true' if mset.get('enabled_saffron_search') else 'false'}",
            f"melange_imported_at: {yaml_quote(str(mset.get('melange_imported_at') or ''))}",
            "---",
            "",
            "# Claude.ai Instructions & Memory Settings",
            "",
            f"- **Work function:** {work_fn or '*(unset)*'}",
            "",
            "## Standing Instructions (`conversation_preferences`)",
            "",
            conv_pref or "*(None set)*",
            "",
            "## Cowork Global Instructions",
            "",
            cw_inst or "*(None set)*",
        ]
        content = "\n".join(lines).rstrip() + "\n"
        target = mem_dir / "preferences.md"
        if not target.is_file() or target.read_text(encoding="utf-8") != content:
            _atomic_write_text(target, content)
            written += 1
            changed = True

    # 3. Melange structured memory files (/melange/list + /melange/read)
    melange_list = bundle.get("melange_list") or []
    melange_contents = bundle.get("melange_contents") or {}
    prev_melange = manifest.setdefault("melange", {})
    seen_paths: set[str] = set()

    for item in melange_list:
        raw_path = str(item.get("path") or "").lstrip("/")
        if not raw_path or ".." in Path(raw_path).parts:
            continue
        key = "/" + raw_path
        seen_paths.add(key)
        ver_sig = f"{item.get('version') or ''}|{item.get('updated_at') or ''}"
        dest_file = melange_dir / raw_path

        rd = melange_contents.get(key)
        if rd and isinstance(rd.get("content"), str):
            text = rd["content"].replace("\r\n", "\n").rstrip() + "\n"
            if not dest_file.is_file() or dest_file.read_text(encoding="utf-8") != text:
                _atomic_write_text(dest_file, text)
                written += 1
                changed = True
        prev_melange[key] = {
            "rel_path": f"memory/melange/{raw_path}",
            "memory_id": item.get("memory_id") or "",
            "version": item.get("version") or "",
            "updated_at": item.get("updated_at") or "",
            "version_sig": ver_sig,
            "display_name": item.get("display_name") or "",
            "category_id": item.get("category_id") or "",
            "removed_on_remote": False,
        }

    # Archive any melange files removed on claude.ai without deleting backup history
    for old_key, meta in list(prev_melange.items()):
        if old_key not in seen_paths and not meta.get("removed_on_remote"):
            old_rel = meta.get("rel_path") or ""
            old_file = dest_dir / old_rel if old_rel else None
            if old_file and old_file.is_file():
                arch_rel = f"memory/melange/_removed/{old_key.lstrip('/')}"
                arch_file = dest_dir / arch_rel
                arch_file.parent.mkdir(parents=True, exist_ok=True)
                os.replace(old_file, arch_file)
                meta["rel_path"] = arch_rel
                changed = True
            meta["removed_on_remote"] = True

    # 4. Projects (description, prompt_template, docs)
    for pbundle in bundle.get("projects") or []:
        det = pbundle.get("detail") or pbundle.get("summary") or {}
        puuid = str(det.get("uuid") or "")
        if not puuid:
            continue
        pname = str(det.get("name") or "(untitled project)").strip()
        desc = str(det.get("description") or "").strip()
        ptmpl = str(det.get("prompt_template") or "").strip()
        docs = pbundle.get("docs") or []
        pfiles = pbundle.get("files") or []
        lines = [
            "---",
            f"uuid: {puuid}",
            f"name: {yaml_quote(pname)}",
            f"created_at: {det.get('created_at') or ''}",
            f"updated_at: {det.get('updated_at') or ''}",
            f"archived_at: {det.get('archived_at') or ''}",
            "---",
            "",
            f"# Project: {pname}",
            "",
            desc or "*(No description)*",
        ]
        if ptmpl:
            lines.extend(["", "## Instructions (`prompt_template`)", "", ptmpl])
        if docs:
            lines.extend(["", "## Project Knowledge Docs"])
            for d in docs:
                dname = d.get("file_name") or d.get("name") or d.get("uuid") or "doc"
                dcontent = (d.get("content") or "").strip()
                lines.extend(["", f"### {dname}", "", _safe_fence(dcontent, "text") if dcontent else "*(empty)*"])
        if pfiles:
            lines.extend(["", "## Project Files", ""])
            for pf in pfiles:
                lines.append(f"- `{pf.get('file_name') or pf.get('uuid')}` ({_format_size(pf.get('size_bytes'))})")
        content = "\n".join(lines).rstrip() + "\n"
        short = puuid.split("-")[0][:8]
        target = projects_dir / f"{slugify(pname)}--{short}.md"
        if not target.is_file() or target.read_text(encoding="utf-8") != content:
            _atomic_write_text(target, content)
            written += 1
            changed = True

    return {"melange_total": len(seen_paths), "projects_total": len(bundle.get("projects") or []), "files_written": written, "changed": changed}


# ---- Git, transcript-index, and README helpers ------------------------------


def ensure_dest_readme(dest_dir: Path):
    readme = dest_dir / "README.md"
    if readme.is_file():
        return
    text = """# Claude.ai Chats & Memory Archive

Ongoing automated text-only sync of `claude.ai` non-code chats and memory,
managed by `claude-chat-sync` (`com.derekbredensteiner.claude-chat-sync`) and
indexed into `~/.local/share/transcript-index/index.db` under runtime `claude_web`.

## Layout

- `memory/summary.md` — Claude.ai synthesized memory and user memory controls.
- `memory/preferences.md` — Account instructions and memory configuration.
- `memory/melange/` — Structured Markdown memory files (`areas/`, `people/`, `topics/`, `profile.md`, `preferences.md`).
- `memory/projects/` — Claude Projects descriptions, custom instructions, and project knowledge docs.
- `transcripts/YYYY/MM/YYYY-MM-DD--<slug>--<short-id>.md` — Full chat transcripts (active + archived, text + voice), with inline artifacts, text attachments, and text extracted from attached PDFs, Office documents, and images (OCR). Raw binaries are never stored here.
- `sync-manifest.json` — Incremental sync state and per-conversation metadata.

## Searching

```sh
transcript-index search "query" --runtime claude_web
transcript-index search "query" --human-only --sort newest
jsonl2md search "query"
claude-chat-sync status
```
"""
    _atomic_write_text(readme, text)


def register_transcript_index_source(dest_dir: Path, *, project_label: str = "claude-ai"):
    """Register dest_dir in ~/.config/transcript-index/sources.json so transcript-index picks it up automatically."""
    data = _load_json(INDEX_SOURCES_PATH, {"claude_web_dirs": []})
    entries = data.setdefault("claude_web_dirs", [])
    resolved = str(dest_dir.resolve())
    for e in entries:
        if isinstance(e, dict) and os.path.realpath(e.get("path") or "") == resolved:
            e["path"] = resolved
            e["project"] = e.get("project") or project_label
            _atomic_write_json(INDEX_SOURCES_PATH, data)
            return
    entries.append({"path": resolved, "project": project_label})
    _atomic_write_json(INDEX_SOURCES_PATH, data)


def run_transcript_index_update() -> tuple[bool, str]:
    cli = shutil.which("transcript-index") or os.path.expanduser("~/.local/bin/transcript-index")
    if not os.path.exists(cli):
        return False, "transcript-index not found"
    try:
        proc = subprocess.run(
            [cli, "update", "--runtime", "claude_web"],
            capture_output=True,
            text=True,
            timeout=180,
        )
        if proc.returncode != 0:
            return False, (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:300]
        return True, (proc.stdout or "ok").strip()
    except Exception as exc:
        return False, str(exc)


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
            msg = f"claude-chat-sync: {summary_line}"
            # Commit ONLY the sync directory so unrelated staged work in the repo is never swept in.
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
        ahead_n = int(ahead.stdout.strip()) if ahead.returncode == 0 and ahead.stdout.strip().isdigit() else (1 if res["committed"] else 0)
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


# ---- Main sync orchestration ------------------------------------------------


def load_config(config_path: Path = CONFIG_PATH) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if config_path.is_file():
        user_cfg = _load_json(config_path, {})
        if isinstance(user_cfg, dict):
            cfg.update(user_cfg)
    return cfg


def _extract_files_for_conversations(
    client: BrowseClaudeClient,
    org_uuid: str,
    fetched_records: list[dict],
    cache: ExtractCache,
    ocr_worker: VisionOCRWorker | None,
    *,
    extract_binaries: bool,
    max_file_bytes: int,
) -> tuple[dict[str, dict], dict]:
    """Ensure every file referenced in fetched_records has a cached extraction entry."""
    extracted: dict[str, dict] = {}
    stats = {"cache_hits": 0, "extracted": 0, "failed": 0, "skipped_disabled": 0}

    needed: list[tuple[str, dict]] = []
    seen: set[str] = set()
    for rec in fetched_records:
        detail = rec.get("detail") or {}
        conv_uuid = str(rec.get("uuid") or detail.get("uuid") or "")
        for msg in detail.get("chat_messages") or []:
            for f in collect_message_files(msg):
                fid = f.get("file_uuid") or f.get("uuid") or ""
                if not fid or fid in seen:
                    continue
                seen.add(fid)
                cached = cache.get(fid)
                if cached is not None:
                    extracted[fid] = cached
                    stats["cache_hits"] += 1
                else:
                    needed.append((conv_uuid, f))

    if not needed:
        return extracted, stats

    if not extract_binaries:
        stats["skipped_disabled"] = len(needed)
        return extracted, stats

    pending: list[tuple[dict, list[str]]] = []
    for conv_uuid, f in needed:
        fid = f.get("file_uuid") or f.get("uuid") or ""
        fname = f.get("file_name") or fid
        fkind = f.get("file_kind") or "file"
        mtype = f.get("media_type") or ""
        fsize = f.get("size_bytes")
        urls = candidate_file_urls(org_uuid, f, conv_uuid=conv_uuid)
        if not urls:
            entry = {
                "file_uuid": fid, "file_name": fname, "file_kind": fkind,
                "media_type": mtype, "size_bytes": fsize,
                "method": "no_download_url", "text": "", "error": None,
                "extracted_at": utc_now_iso(),
            }
            cache.put(fid, **{k: v for k, v in entry.items() if k != "file_uuid"})
            extracted[fid] = entry
        else:
            pending.append((f, urls))

    meta_by_id = {(f.get("file_uuid") or f.get("uuid") or ""): f for f, _ in pending}
    queue = [{"file_uuid": f.get("file_uuid") or f.get("uuid") or "", "urls": urls} for f, urls in pending]

    while queue:
        chunk_specs = queue[:6]
        rest = queue[6:]
        dl_items = client.download_files_batch(chunk_specs, max_bytes=max_file_bytes)
        deferred_next = []
        for item in dl_items:
            fid = item["file_uuid"]
            if item.get("deferred_batch"):
                orig_spec = next((s for s in chunk_specs if s["file_uuid"] == fid), None)
                if orig_spec:
                    deferred_next.append(orig_spec)
                continue
            f = meta_by_id[fid]
            fname = f.get("file_name") or fid
            fkind = f.get("file_kind") or "file"
            mtype = f.get("media_type") or item.get("ct") or ""
            fsize = f.get("size_bytes") or item.get("size")

            if item.get("skipped") == "too_large":
                entry = {
                    "file_uuid": fid, "file_name": fname, "file_kind": fkind,
                    "media_type": mtype, "size_bytes": fsize,
                    "method": "download_unavailable", "text": "",
                    "error": f"exceeds {max_file_bytes // (1024 * 1024)} MiB extraction cap ({fsize} bytes)",
                    "extracted_at": utc_now_iso(),
                }
                cache.put(fid, **{k: v for k, v in entry.items() if k != "file_uuid"})
                extracted[fid] = entry
                stats["failed"] += 1
                continue

            if not item.get("ok") or not item.get("b64"):
                entry = {
                    "file_uuid": fid, "file_name": fname, "file_kind": fkind,
                    "media_type": mtype, "size_bytes": fsize,
                    "method": "download_unavailable", "text": "",
                    "error": item.get("error") or "download_failed",
                    "extracted_at": utc_now_iso(),
                }
                cache.put(fid, **{k: v for k, v in entry.items() if k != "file_uuid"})
                extracted[fid] = entry
                stats["failed"] += 1
                continue

            raw_bytes = base64.b64decode(item["b64"])
            res = extract_text_from_bytes(raw_bytes, filename=fname, media_type=mtype, ocr_worker=ocr_worker)
            entry = {
                "file_uuid": fid, "file_name": fname, "file_kind": fkind,
                "media_type": mtype, "size_bytes": fsize or len(raw_bytes),
                "method": res["method"], "text": res["text"], "error": res.get("error"),
                "extracted_at": utc_now_iso(),
            }
            cache.put(fid, **{k: v for k, v in entry.items() if k != "file_uuid"})
            extracted[fid] = entry
            stats["extracted"] += 1

        queue = deferred_next + rest

    return extracted, stats


def sync_once(
    cfg: dict,
    *,
    force: bool = False,
    limit: int = 0,
    only_memory: bool = False,
    chat_uuid: str = "",
    dry_run: bool = False,
    verbose: bool = True,
) -> dict:
    dest_str = cfg.get("dest_dir") or ""
    if not dest_str:
        raise SyncError(f"No destination directory configured. Run `claude-chat-sync init --dest <dir>` or pass --dest.")
    dest_dir = Path(os.path.expanduser(dest_str))
    dest_dir.mkdir(parents=True, exist_ok=True)
    ensure_dest_readme(dest_dir)
    register_transcript_index_source(dest_dir)

    manifest_path = dest_dir / "sync-manifest.json"
    manifest = _load_json(manifest_path, {"version": 1, "conversations": {}, "melange": {}, "failed_uuids": []})
    manifest.setdefault("conversations", {})
    manifest.setdefault("melange", {})
    manifest.setdefault("failed_uuids", [])

    t0 = time.time()
    summary = {
        "started_at": utc_now_iso(),
        "dest_dir": str(dest_dir),
        "status": "ok",
        "memory_written": 0,
        "chats_total_remote": 0,
        "chats_synced": 0,
        "chats_skipped": 0,
        "chats_failed": 0,
        "binaries_extracted": 0,
        "binaries_cached": 0,
        "index_ok": None,
        "git": {},
    }

    with BrowseClaudeClient(browser=cfg.get("browser") or "") as client:
        org = client.resolve_org(cfg.get("org_uuid") or "")
        org_uuid = org["uuid"]
        manifest["org_uuid"] = org_uuid
        manifest["org_name"] = org.get("name") or ""

        # 1. Sync memory, preferences, projects, melange
        existing_melange_vers = {
            k: v.get("version_sig") or ""
            for k, v in (manifest.get("melange") or {}).items()
            if isinstance(v, dict) and not v.get("removed_on_remote") and not force
        }
        mem_bundle = client.fetch_memory_bundle(org_uuid, existing_melange_vers)
        if not dry_run:
            mem_res = write_memory_bundle(dest_dir, mem_bundle, manifest)
            summary["memory_written"] = mem_res["files_written"]
            summary["melange_total"] = mem_res["melange_total"]
            if verbose:
                print(
                    f"[memory] melange={mem_res['melange_total']} projects={mem_res['projects_total']} "
                    f"written={mem_res['files_written']}",
                    flush=True,
                )

        # 2. List conversations & decide delta
        if not only_memory:
            remote_convs = client.list_all_conversations(org_uuid)
            summary["chats_total_remote"] = len(remote_convs)
            if chat_uuid:
                remote_convs = [c for c in remote_convs if c.get("uuid") == chat_uuid]

            prev_convs = manifest["conversations"]
            prev_failed = set(manifest.get("failed_uuids") or [])
            to_fetch = []
            remote_ids = set()

            for c in remote_convs:
                cid = c["uuid"]
                remote_ids.add(cid)
                prev = prev_convs.get(cid)
                needs = (
                    force
                    or not prev
                    or cid in prev_failed
                    or prev.get("updated_at") != (c.get("updated_at") or "")
                    or prev.get("name") != (c.get("name") or "")
                    or prev.get("live_status") == "running"
                    or bool(prev.get("archived")) != bool(c.get("is_archived"))
                )
                if not needs and prev.get("rel_path"):
                    if not (dest_dir / prev["rel_path"]).is_file():
                        needs = True
                if needs:
                    to_fetch.append(c)
                else:
                    summary["chats_skipped"] += 1

            # Mark any previously backed-up chats missing from a full listing (keep backup files intact!)
            if not chat_uuid and remote_ids:
                for old_id, old_meta in prev_convs.items():
                    if old_id not in remote_ids:
                        old_meta["deleted_on_remote"] = True

            if limit and limit > 0:
                to_fetch = to_fetch[:limit]

            if verbose:
                print(
                    f"[chats] remote={len(remote_convs)} to_sync={len(to_fetch)} "
                    f"up_to_date={summary['chats_skipped']}",
                    flush=True,
                )

            if dry_run:
                summary["dry_run_would_sync"] = len(to_fetch)
                return summary

            new_failed: list[str] = []
            batch_size = max(1, int(cfg.get("batch_size") or 12))
            extract_bins = bool(cfg.get("extract_binaries", True))
            max_file_bytes = int(cfg.get("max_file_bytes") or 26_214_400)

            cache = ExtractCache(CACHE_DB_PATH)
            ocr_worker = VisionOCRWorker() if extract_bins else None
            try:
                for start in range(0, len(to_fetch), batch_size):
                    batch = to_fetch[start : start + batch_size]
                    batch_by_id = {c["uuid"]: c for c in batch}
                    fetched = client.fetch_conversations_batch(org_uuid, batch)

                    ok_records = [r for r in fetched if r.get("ok")]
                    for r in fetched:
                        if not r.get("ok"):
                            new_failed.append(r["uuid"])
                            summary["chats_failed"] += 1

                    extracted_map, bin_stats = _extract_files_for_conversations(
                        client,
                        org_uuid,
                        ok_records,
                        cache,
                        ocr_worker,
                        extract_binaries=extract_bins,
                        max_file_bytes=max_file_bytes,
                    )
                    summary["binaries_extracted"] += bin_stats["extracted"]
                    summary["binaries_cached"] += bin_stats["cache_hits"]

                    for rec in ok_records:
                        cid = rec["uuid"]
                        csum = batch_by_id[cid]
                        detail = rec["detail"]
                        title = str(detail.get("name") or csum.get("name") or "").strip() or "(untitled)"
                        created_at = str(detail.get("created_at") or csum.get("created_at") or "")
                        updated_at = str(detail.get("updated_at") or csum.get("updated_at") or "")
                        rel_path = transcript_rel_path(cid, title, created_at)
                        md, turn_count = render_conversation_markdown(
                            csum, detail, extracted_map, fallback_events=rec.get("fallback_events")
                        )

                        # Remove old path cleanly if title/slug changed
                        old_meta = prev_convs.get(cid)
                        if old_meta and old_meta.get("rel_path") and old_meta["rel_path"] != rel_path:
                            old_file = dest_dir / old_meta["rel_path"]
                            if old_file.is_file():
                                old_file.unlink()

                        target = dest_dir / rel_path
                        if not target.is_file() or target.read_text(encoding="utf-8") != md:
                            _atomic_write_text(target, md)

                        prev_convs[cid] = {
                            "uuid": cid,
                            "name": csum.get("name") or "",
                            "title": title,
                            "rel_path": rel_path,
                            "created_at": created_at,
                            "updated_at": updated_at,
                            "model": detail.get("model") or csum.get("model") or "",
                            "platform": detail.get("platform") or csum.get("platform") or "CLAUDE_AI",
                            "archived": bool(detail.get("is_archived") or csum.get("is_archived")),
                            "live_status": csum.get("live_status") or "",
                            "turn_count": turn_count,
                            "sha256": hashlib.sha256(md.encode("utf-8")).hexdigest()[:16],
                            "deleted_on_remote": False,
                            "synced_at": utc_now_iso(),
                        }
                        summary["chats_synced"] += 1

                    # Checkpoint manifest after every batch so backfill is 100% resumable
                    manifest["last_sync_at"] = utc_now_iso()
                    manifest["failed_uuids"] = sorted(set(new_failed))
                    _atomic_write_json(manifest_path, manifest)

                    if verbose and len(to_fetch) > batch_size:
                        done_n = min(start + batch_size, len(to_fetch))
                        print(
                            f"  batch {done_n}/{len(to_fetch)} | synced={summary['chats_synced']} "
                            f"failed={summary['chats_failed']} bins_extracted={summary['binaries_extracted']} "
                            f"({time.time() - t0:.1f}s)",
                            flush=True,
                        )
            finally:
                if ocr_worker is not None:
                    ocr_worker.close()
                cache.close()

        manifest["last_sync_at"] = utc_now_iso()
        _atomic_write_json(manifest_path, manifest)

    # 3. Update local transcript-index
    if cfg.get("index_update", True) and not dry_run:
        ok, msg = run_transcript_index_update()
        summary["index_ok"] = ok
        summary["index_msg"] = msg
        if verbose:
            print(f"[index] ok={ok} {msg}", flush=True)

    # 4. Commit and push only dest_dir to GitHub
    if (cfg.get("git_commit", True) or cfg.get("git_push", True)) and not dry_run:
        parts = []
        if summary["chats_synced"]:
            parts.append(f"{summary['chats_synced']} chat(s)")
        if summary["memory_written"]:
            parts.append(f"{summary['memory_written']} memory file(s)")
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


def _record_status(update: dict, status_path: Path = STATUS_PATH):
    cur = _load_json(status_path, {})
    cur.update(update)
    _atomic_write_json(status_path, cur)


def cmd_sync(args) -> int:
    _rotate_log_if_needed()
    cfg = load_config(Path(args.config) if args.config else CONFIG_PATH)
    if args.dest:
        cfg["dest_dir"] = args.dest
    if args.org_uuid:
        cfg["org_uuid"] = args.org_uuid
    if args.browser:
        cfg["browser"] = args.browser
    if args.no_git:
        cfg["git_commit"] = False
        cfg["git_push"] = False
    if args.no_push:
        cfg["git_push"] = False
    if args.no_index:
        cfg["index_update"] = False
    if args.no_binaries:
        cfg["extract_binaries"] = False
    if args.batch_size:
        cfg["batch_size"] = args.batch_size

    if not cfg.get("dest_dir"):
        if args.quiet_unconfigured:
            return 0
        sys.stderr.write("claude-chat-sync is not configured yet. Run `claude-chat-sync init --dest <dir>`.\n")
        return 2

    with _single_instance_lock() as acquired:
        if not acquired:
            print(f"{utc_now_iso()} skipped: another claude-chat-sync run is already in progress", flush=True)
            return 0

        now_ts = time.time()
        prev_status = _load_json(STATUS_PATH, {})
        try:
            res = sync_once(
                cfg,
                force=args.force,
                limit=args.limit,
                only_memory=args.only_memory,
                chat_uuid=args.chat_uuid or "",
                dry_run=args.dry_run,
                verbose=not args.json,
            )
            if not args.dry_run:
                _record_status({
                    "state": "ok" if not (res.get("git") or {}).get("pending_push") else "pending_push",
                    "last_run_at": utc_now_iso(),
                    "last_success_at": utc_now_iso(),
                    "last_success_ts": now_ts,
                    "first_deferred_ts": None,
                    "last_error": (res.get("git") or {}).get("error"),
                    "last_summary": res,
                })
                if not (res.get("git") or {}).get("pending_push") and res.get("chats_failed", 0) == 0:
                    _clear_alerts()
            if args.json:
                print(json.dumps(res, indent=2))
            else:
                print(
                    f"{utc_now_iso()} done: synced={res['chats_synced']} skipped={res['chats_skipped']} "
                    f"mem={res['memory_written']} bins={res['binaries_extracted']} failed={res['chats_failed']} "
                    f"elapsed={res['elapsed_s']}s",
                    flush=True,
                )
            return 0
        except DeferredSyncError as exc:
            first_def = float(prev_status.get("first_deferred_ts") or now_ts)
            deferred_hours = (now_ts - first_def) / 3600.0
            _record_status({
                "state": "deferred",
                "deferred_reason": exc.reason,
                "last_run_at": utc_now_iso(),
                "first_deferred_ts": first_def,
                "deferred_hours": round(deferred_hours, 2),
                "last_error": str(exc),
            })
            threshold = float(cfg.get("notify_on_offline_hours", 72.0))
            if threshold > 0 and deferred_hours >= threshold:
                _maybe_notify(
                    "deferred",
                    f"Hasn't synced in {deferred_hours:.0f}h",
                    f"Reason: {exc.reason}\nDetail: {exc}\nLog: {LOG_PATH}",
                    cooldown_hours=24.0,
                    action="Open Chrome on this Mac (with the browse extension connected) so daily claude.ai sync can catch up.",
                )
            print(f"{utc_now_iso()} deferred ({exc.reason}): {exc}", flush=True)
            return 0
        except AuthRequiredError as exc:
            _record_status({
                "state": "auth_required",
                "last_run_at": utc_now_iso(),
                "last_error": str(exc),
            })
            _maybe_notify(
                "auth_required",
                "Sign in to claude.ai in Chrome",
                f"Detail: {exc}\nOnce signed in, run `claude-chat-sync sync` or let the next daily tick pick it up.",
                cooldown_hours=float(cfg.get("notify_on_auth_hours", 24.0)),
                action="Sign in to https://claude.ai in Chrome on this Mac; daily sync will resume automatically.",
            )
            sys.stderr.write(f"{utc_now_iso()} AUTH REQUIRED: {exc}\n")
            return 3
        except Exception as exc:
            _record_status({
                "state": "error",
                "last_run_at": utc_now_iso(),
                "last_error": f"{type(exc).__name__}: {exc}",
            })
            _maybe_notify(
                "error",
                f"Sync failed ({type(exc).__name__})",
                f"{type(exc).__name__}: {str(exc)[:300]}\nLog: {LOG_PATH}",
                cooldown_hours=float(cfg.get("notify_on_error_hours", 24.0)),
                action="Check ~/.local/state/claude-chat-sync/sync.log or ask an agent to inspect `claude-chat-sync status`.",
            )
            sys.stderr.write(f"{utc_now_iso()} ERROR: {type(exc).__name__}: {exc}\n")
            traceback.print_exc(file=sys.stderr)
            return 1


def cmd_init(args) -> int:
    cfg = load_config(Path(args.config) if args.config else CONFIG_PATH)
    cfg["dest_dir"] = str(Path(os.path.expanduser(args.dest)).resolve())
    if args.org_uuid is not None:
        cfg["org_uuid"] = args.org_uuid
    if args.browser is not None:
        cfg["browser"] = args.browser
    cfg["git_commit"] = not args.no_git
    cfg["git_push"] = not (args.no_git or args.no_push)
    cfg["index_update"] = not args.no_index
    cfg["extract_binaries"] = not args.no_binaries

    cpath = Path(args.config) if args.config else CONFIG_PATH
    _atomic_write_json(cpath, cfg)
    dest = Path(cfg["dest_dir"])
    dest.mkdir(parents=True, exist_ok=True)
    ensure_dest_readme(dest)
    register_transcript_index_source(dest)
    print(f"Configured {cpath} -> {dest}")
    print(f"Registered transcript-index source in {INDEX_SOURCES_PATH}")
    return 0


def cmd_status(args) -> int:
    cfg = load_config(Path(args.config) if args.config else CONFIG_PATH)
    st = _load_json(STATUS_PATH, {})
    dest_dir = Path(os.path.expanduser(cfg.get("dest_dir") or "")) if cfg.get("dest_dir") else None
    manifest = _load_json(dest_dir / "sync-manifest.json", {}) if dest_dir and dest_dir.is_dir() else {}

    out = {
        "configured": bool(cfg.get("dest_dir")),
        "config_path": str(Path(args.config) if args.config else CONFIG_PATH),
        "dest_dir": cfg.get("dest_dir") or None,
        "state": st.get("state") or "never_run",
        "last_run_at": st.get("last_run_at"),
        "last_success_at": st.get("last_success_at"),
        "last_error": st.get("last_error"),
        "conversations_synced": len(manifest.get("conversations") or {}),
        "melange_files": len(manifest.get("melange") or {}),
        "failed_uuids": manifest.get("failed_uuids") or [],
        "log_path": str(LOG_PATH),
    }
    if args.json:
        print(json.dumps(out, indent=2))
        return 0

    print(f"State:          {out['state']}")
    print(f"Destination:    {out['dest_dir'] or '(unconfigured)'}")
    print(f"Last success:   {out['last_success_at'] or 'never'}")
    print(f"Last run:       {out['last_run_at'] or 'never'}")
    print(f"Synced archive: {out['conversations_synced']} chat(s), {out['melange_files']} memory file(s)")
    if out["failed_uuids"]:
        print(f"Pending retry:  {len(out['failed_uuids'])} chat(s)")
    if out["last_error"]:
        print(f"Last note/err:  {out['last_error']}")
    print(f"Log:            {out['log_path']}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="claude-chat-sync", description=__doc__)
    ap.add_argument("--config", help=f"config file path (default: {CONFIG_PATH})")
    sub = ap.add_subparsers(dest="cmd")

    p_sync = sub.add_parser("sync", help="run an incremental (or full backfill) sync")
    p_sync.add_argument("--dest", help="override destination directory")
    p_sync.add_argument("--org-uuid", help="override claude.ai organization UUID")
    p_sync.add_argument("--browser", help="override browse browser id/name")
    p_sync.add_argument("--batch-size", type=int, help="conversations per fetch batch (default 12)")
    p_sync.add_argument("--limit", type=int, default=0, help="sync at most N changed chats")
    p_sync.add_argument("--chat-uuid", help="sync only one specific conversation UUID")
    p_sync.add_argument("--only-memory", action="store_true", help="sync only memory/preferences/projects")
    p_sync.add_argument("--force", action="store_true", help="re-fetch even unchanged conversations and memories")
    p_sync.add_argument("--no-git", action="store_true", help="skip git commit and push")
    p_sync.add_argument("--no-push", action="store_true", help="commit locally but skip git push")
    p_sync.add_argument("--no-index", action="store_true", help="skip transcript-index update")
    p_sync.add_argument("--no-binaries", action="store_true", help="skip downloading/extracting binary attachments")
    p_sync.add_argument("--dry-run", action="store_true", help="report what would sync without writing")
    p_sync.add_argument("--quiet-unconfigured", action="store_true", help="exit 0 silently if config.json has no dest_dir")
    p_sync.add_argument("--json", action="store_true")
    p_sync.set_defaults(func=cmd_sync)

    p_init = sub.add_parser("init", help="configure local destination, browser, and transcript-index registration")
    p_init.add_argument("--dest", required=True, help="destination directory inside your private git repo")
    p_init.add_argument("--org-uuid", default=None, help="optional claude.ai organization UUID")
    p_init.add_argument("--browser", default=None, help="optional browse browser id/name")
    p_init.add_argument("--no-git", action="store_true")
    p_init.add_argument("--no-push", action="store_true")
    p_init.add_argument("--no-index", action="store_true")
    p_init.add_argument("--no-binaries", action="store_true")
    p_init.set_defaults(func=cmd_init)

    p_st = sub.add_parser("status", help="show sync health, counts, and any pending retries")
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=cmd_status)

    args = ap.parse_args(argv)
    if not args.cmd:
        ap.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
