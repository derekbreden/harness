"""Capture web chat transcripts directly from Chrome via the `browse` CLI.

Supports authenticated conversations in:
  - Claude.ai  (https://claude.ai/chat/<id>)
  - Gemini     (https://gemini.google.com/app/<id> or /u/<n>/app/<id>)
  - ChatGPT    (https://chatgpt.com/c/<id> or https://chat.openai.com/c/<id>)

Every call opens its own background tab in a dedicated browse tab group and
closes it in a `finally` block so the user's open tabs stay untouched.
"""

from contextlib import contextmanager
import json
import os
import re
import shutil
import subprocess
from urllib.parse import urljoin, urlparse


SITES = ("claude", "gemini", "chatgpt")

_SITE_LIST_URLS = {
    "claude": "https://claude.ai/new",
    "gemini": "https://gemini.google.com/app",
    "chatgpt": "https://chatgpt.com/",
}

_CLAUDE_NOISE_LINES = {
    "Searched past chats, read memory",
    "Create a doc",
    "Message collapsed",
    "Show more",
    "Compacted conversation",
    "Claude is AI and can make mistakes.",
    "Auto",
    "Claude finished the response",
    "Web browsing",
    "A preview card is available — press Tab until focus enters the card, Escape to return.",
}

_CLAUDE_NOISE_RES = (
    re.compile(r"^Batch — \d+ actions$"),
    re.compile(r"^\+\d+$"),
    re.compile(r"^Used Claude in Chrome \(\d+ actions\).*$"),
    re.compile(r"^Claude saved a memory\b.*$"),
    re.compile(r"^\d+\s+(?:second|minute|hour|day)s?\s+ago$"),
    re.compile(r"^Opus\s+\d+(?:\.\d+)?$"),
    re.compile(r"^Sonnet\s+\d+(?:\.\d+)?$"),
    re.compile(r"^Haiku\s+\d+(?:\.\d+)?$"),
)

_PRIVATE_USE_RE = re.compile(r"[\ue000-\uf8ff]+")
_CLAUDE_PREVIEW_HINT_RE = re.compile(
    r"[ \t]*A preview card is available — press Tab until focus enters the card, Escape to return\."
)


class ChromeError(Exception):
    """Raised when `browse` is unavailable, disconnected, or fails to capture a chat."""


def find_browse_cli():
    env_bin = os.environ.get("BROWSE_BIN")
    if env_bin:
        return env_bin
    found = shutil.which("browse")
    if found:
        return found
    fallback = os.path.expanduser("~/.local/bin/browse")
    if os.path.isfile(fallback) and os.access(fallback, os.X_OK):
        return fallback
    raise ChromeError(
        "Could not find the `browse` CLI on PATH (or at ~/.local/bin/browse). "
        "Install `browse` or set BROWSE_BIN."
    )


def detect_site(url):
    """Return ('claude'|'gemini'|'chatgpt', normalized_url, chat_id) or (None, '', '')."""
    if not url or not isinstance(url, str):
        return None, "", ""
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        return None, "", ""
    host = (parsed.hostname or "").lower()
    path = parsed.path or ""

    if host in ("claude.ai", "www.claude.ai"):
        m = re.match(r"^/chat/([^/?#]+)", path)
        cid = m.group(1) if m else ""
        clean = f"https://claude.ai/chat/{cid}" if cid else f"https://claude.ai{path}"
        return "claude", clean, cid

    if host == "gemini.google.com":
        m = re.match(r"^(?:/u/(\d+))?/app/([^/?#]+)", path)
        if m:
            u_prefix = f"/u/{m.group(1)}" if m.group(1) else ""
            cid = m.group(2)
            return "gemini", f"https://gemini.google.com{u_prefix}/app/{cid}", cid
        return "gemini", f"https://gemini.google.com{path}", ""

    if host in ("chatgpt.com", "www.chatgpt.com", "chat.openai.com"):
        m = re.match(r"^/c/([^/?#]+)", path)
        cid = m.group(1) if m else ""
        clean = f"https://{host}/c/{cid}" if cid else f"https://{host}{path}"
        return "chatgpt", clean, cid

    return None, "", ""


def is_chat_url(value):
    site, _, _ = detect_site(value)
    return site is not None


def _run_browse(args, *, browse_bin=None, timeout=60):
    cli = browse_bin or find_browse_cli()
    try:
        proc = subprocess.run(
            [cli, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise ChromeError(f"`browse` executable not found: {cli}") from exc
    except subprocess.TimeoutExpired as exc:
        raise ChromeError(f"`browse {' '.join(args[:2])}` timed out after {timeout}s") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise ChromeError(f"`browse {' '.join(args[:2])}` failed (exit {proc.returncode}): {detail}")
    return proc.stdout


def parse_execute_output(stdout):
    """Parse JSON returned by `browse execute` (which prefixes output with `tab: <id>`)."""
    text = (stdout or "").strip()
    if text.startswith("tab:"):
        _, _, rest = text.partition("\n")
        text = rest.lstrip()
    if not text:
        raise ChromeError("`browse execute` returned empty output")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Handle trailing page-change notes printed after the JSON payload.
        dec = json.JSONDecoder()
        start = text.find("{")
        arr_start = text.find("[")
        if arr_start != -1 and (start == -1 or arr_start < start):
            start = arr_start
        if start != -1:
            try:
                obj, _ = dec.raw_decode(text[start:])
                return obj
            except json.JSONDecodeError:
                pass
        raise ChromeError(f"Could not parse JSON from `browse execute`: {text[:240]}")


def ensure_connected(*, runner=_run_browse, browser=None):
    raw = runner(["status", "--json"], timeout=15)
    try:
        status = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ChromeError(f"Invalid JSON from `browse status --json`: {raw[:200]}") from exc
    ext = status.get("extension") or {}
    browsers = ext.get("browsers") or []
    connected = status.get("connected") and (ext.get("browserConnected") or any(b.get("connected") for b in browsers))
    if not connected:
        step = status.get("nextStep") or "Connect Chrome via the `browse` extension."
        raise ChromeError(f"No browser connected to `browse`. {step}")
    if browser:
        matched = [b for b in browsers if b.get("id") == browser or b.get("name") == browser]
        if not matched:
            avail = ", ".join(f"{b.get('id')} ({b.get('name')})" for b in browsers) or "none"
            raise ChromeError(f"Browser {browser!r} not found. Connected: {avail}")
    return status


@contextmanager
def _chrome_tab(url, *, runner=_run_browse, browser=None, group="jsonl2md-chrome"):
    payload = {"action": "new", "url": url, "group": group}
    if browser:
        payload["browser"] = browser
    raw = runner(["tabs", "--json", json.dumps(payload)], timeout=35)
    try:
        info = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ChromeError(f"Invalid JSON from `browse tabs new`: {raw[:200]}") from exc
    tab_id = info.get("tab")
    if tab_id is None:
        raise ChromeError(f"`browse tabs new` did not return a tab id: {raw[:200]}")
    try:
        yield tab_id
    finally:
        try:
            runner(["tabs", "--json", json.dumps({"action": "close", "tab": tab_id})], timeout=15)
        except Exception:
            pass


def _exec_js(tab_id, code, *, runner=_run_browse, timeout_s=90):
    timeout_ms = max(10000, int(timeout_s * 1000))
    out = runner(
        ["execute", "--tab", str(tab_id), "--timeoutMs", str(timeout_ms), "--code", code],
        timeout=max(30, int(timeout_s) + 15),
    )
    return parse_execute_output(out)


# --- Pure turn cleaners & normalizers ----------------------------------------


def _collapse_blanks(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.rstrip() for ln in text.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _format_quotes(quotes):
    cleaned = [q.strip() for q in (quotes or []) if q and q.strip()]
    if not cleaned:
        return ""
    return "\n".join(f"> [Quote] {q}" for q in cleaned)


def clean_claude_turn(role, text, quotes=None):
    t = _PRIVATE_USE_RE.sub("\n", text or "")
    if role == "assistant":
        t = re.sub(r"^Claude responded:\s*[^\n]*\n?", "", t)
    kept = []
    for ln in t.splitlines():
        s = _CLAUDE_PREVIEW_HINT_RE.sub("", ln).strip()
        if not s and ln.strip():
            continue
        if s in _CLAUDE_NOISE_LINES:
            continue
        if any(p.match(s) for p in _CLAUDE_NOISE_RES):
            continue
        kept.append(_CLAUDE_PREVIEW_HINT_RE.sub("", ln).rstrip())
    body = _collapse_blanks("\n".join(kept))
    if role == "user" and quotes:
        filtered = [q for q in quotes if q and q.strip() and q.strip() not in body]
        qblock = _format_quotes(filtered)
        if qblock:
            return f"{qblock}\n\n{body}" if body else qblock
    return body


def clean_gemini_turn(role, text):
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if role == "user":
        lines = raw.splitlines()
        ys_idx = next((i for i, ln in enumerate(lines) if ln.startswith("You said ")), None)
        if ys_idx is not None:
            quote_prefix = "\n".join(lines[:ys_idx]).strip()
            after = "\n".join(lines[ys_idx + 1 :]).strip()
            if not after:
                after = lines[ys_idx][len("You said ") :].strip()
            body = _collapse_blanks(after)
            if quote_prefix:
                qblock = _format_quotes([_collapse_blanks(quote_prefix)])
                return f"{qblock}\n\n{body}" if body else qblock
            return body
        return _collapse_blanks(raw)

    t = re.sub(r"^Gemini said\s*\n+", "", raw)
    return _collapse_blanks(t)


_CHATGPT_ACTIVITY_RE = re.compile(r"^(?:Worked|Thought|Reasoned|Searched)\s+for\s+[\w\s]+$", re.I)


def clean_chatgpt_turn(role, text):
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if role == "user":
        raw = re.sub(r"^You said:\s*\n+", "", raw)
    else:
        raw = re.sub(r"^ChatGPT said:\s*\n+", "", raw)
    lines = []
    for ln in raw.splitlines():
        if _CHATGPT_ACTIVITY_RE.match(ln.strip()):
            continue
        lines.append(ln)
    return _collapse_blanks("\n".join(lines))


def split_chatgpt_turn_block(text):
    """Split a ChatGPT `[data-turn-key]` block into [('user'|'assistant', text), ...]."""
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    marker_re = re.compile(r"(?m)^(You said:|ChatGPT said:)\s*$")
    matches = list(marker_re.finditer(raw))
    if not matches:
        return []
    out = []
    for idx, m in enumerate(matches):
        role = "user" if m.group(1) == "You said:" else "assistant"
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw)
        chunk = clean_chatgpt_turn(role, raw[start:end])
        if chunk:
            out.append((role, chunk))
    return out


def normalize_extracted_turns(site, raw_turns):
    """Clean raw JS-extracted turns into canonical [(role, text)] pairs."""
    turns = []
    for item in raw_turns or []:
        role = item.get("role")
        raw_text = item.get("text") or ""
        if site == "chatgpt" and role == "block":
            turns.extend(split_chatgpt_turn_block(raw_text))
            continue
        if role not in ("user", "assistant"):
            continue
        if site == "claude":
            text = clean_claude_turn(role, raw_text, item.get("quotes"))
        elif site == "gemini":
            text = clean_gemini_turn(role, raw_text)
        elif site == "chatgpt":
            text = clean_chatgpt_turn(role, raw_text)
        else:
            text = _collapse_blanks(raw_text)
        if text:
            turns.append((role, text))
    return turns


def slice_from_turn(turns, from_turn):
    """Keep turns starting at the 1-indexed `from_turn`-th user message."""
    if not from_turn or from_turn <= 1:
        return list(turns)
    user_seen = 0
    for idx, (role, _) in enumerate(turns):
        if role == "user":
            user_seen += 1
            if user_seen == from_turn:
                return list(turns[idx:])
    return []


def clean_page_title(site, title, fallback_id=""):
    t = (title or "").strip()
    if site == "claude":
        t = re.sub(r"\s*-\s*Claude$", "", t)
    elif site == "gemini":
        t = re.sub(r"\s*-\s*Google Gemini$", "", t)
        if t in ("Google Gemini", "Gemini"):
            t = ""
    elif site == "chatgpt":
        t = re.sub(r"\s*[-|]\s*ChatGPT$", "", t)
        if t == "ChatGPT":
            t = ""
    return t.strip() or fallback_id or f"{site}-chat"


# --- Site JS scripts ---------------------------------------------------------


def _list_js(site, limit):
    if site == "claude":
        return f"""
await page.waitForTimeout(2500);
const items = await page.evaluate((limit) => {{
  const seen = new Set();
  const out = [];
  for (const a of Array.from(document.querySelectorAll('a[href^="/chat/"]'))) {{
    const href = a.getAttribute('href') || '';
    const m = href.match(/^\\/chat\\/([^/?#]+)/);
    if (!m || seen.has(m[1])) continue;
    seen.add(m[1]);
    const title = (a.innerText || '').trim().split('\\n')[0].trim();
    out.push({{ id: m[1], title: title || '(untitled)', href: '/chat/' + m[1] }});
    if (out.length >= limit) break;
  }}
  return out;
}}, {int(limit)});
return {{ site: 'claude', origin: 'https://claude.ai', items }};
"""
    if site == "gemini":
        return f"""
await page.waitForTimeout(2500);
// Expand sidebar if collapsed and no conversation links are visible.
const initialCount = await page.evaluate(() => document.querySelectorAll('a[href*="/app/"]').length);
if (initialCount === 0) {{
  await page.evaluate(() => {{
    const btn = document.querySelector('button[aria-label*="menu" i], button[aria-label*="sidebar" i], button[aria-label*="Expand" i]');
    if (btn) btn.click();
  }});
  await page.waitForTimeout(1200);
}}
const items = await page.evaluate((limit) => {{
  const seen = new Set();
  const out = [];
  for (const a of Array.from(document.querySelectorAll('a[href*="/app/"]'))) {{
    const href = a.getAttribute('href') || '';
    const m = href.match(/^(?:\\/u\\/(\\d+))?\\/app\\/([^/?#]+)/);
    if (!m || seen.has(m[2])) continue;
    seen.add(m[2]);
    const title = (a.innerText || '').trim().split('\\n')[0].trim();
    const cleanHref = (m[1] ? '/u/' + m[1] : '') + '/app/' + m[2];
    out.push({{ id: m[2], title: title || '(untitled)', href: cleanHref }});
    if (out.length >= limit) break;
  }}
  return out;
}}, {int(limit)});
return {{ site: 'gemini', origin: 'https://gemini.google.com', items }};
"""
    if site == "chatgpt":
        return f"""
await page.waitForTimeout(2500);
const items = await page.evaluate((limit) => {{
  const seen = new Set();
  const out = [];
  for (const a of Array.from(document.querySelectorAll('a[href^="/c/"]'))) {{
    const href = a.getAttribute('href') || '';
    const m = href.match(/^\\/c\\/([^/?#]+)/);
    if (!m || seen.has(m[1])) continue;
    seen.add(m[1]);
    const title = (a.innerText || '').trim().split('\\n')[0].trim();
    out.push({{ id: m[1], title: title || '(untitled)', href: '/c/' + m[1] }});
    if (out.length >= limit) break;
  }}
  return out;
}}, {int(limit)});
return {{ site: 'chatgpt', origin: 'https://chatgpt.com', items }};
"""
    raise ChromeError(f"Unsupported site: {site!r}")


def _extract_js(site):
    if site == "claude":
        return r"""
await page.waitForTimeout(2500);
for (let tries = 0; tries < 25; tries++) {
  const clicked = await page.evaluate(() => {
    const btn = Array.from(document.querySelectorAll('button')).find(
      el => (el.innerText || '').trim() === 'Load earlier messages'
    );
    if (btn) { btn.scrollIntoView({ block: 'center' }); btn.click(); return true; }
    return false;
  });
  if (!clicked) break;
  await page.waitForTimeout(1500);
}
await page.evaluate(() => {
  for (const b of Array.from(document.querySelectorAll('button'))) {
    const t = (b.innerText || '').trim();
    if (t === 'Show more' || t === 'Expand') {
      try { b.click(); } catch {}
    }
  }
});
await page.waitForTimeout(600);
return await page.evaluate(() => {
  const turns = [];
  const seen = new Set();
  const els = Array.from(document.querySelectorAll(
    '[data-testid="user-message"], [data-is-streaming], .font-claude-response'
  ));
  for (const el of els) {
    if (seen.has(el)) continue;
    // Skip nested assistant containers (e.g. .font-claude-response inside [data-is-streaming]).
    if (el.getAttribute('data-testid') !== 'user-message') {
      const outer = el.parentElement && el.parentElement.closest('[data-is-streaming], .font-claude-response');
      if (outer) continue;
    }
    seen.add(el);
    if (el.getAttribute('data-testid') === 'user-message') {
      const quotes = [];
      let parent = el.parentElement;
      for (let d = 0; d < 4 && parent; d++, parent = parent.parentElement) {
        if (parent.querySelector('[data-is-streaming], .font-claude-response')) break;
        const prevs = Array.from(parent.querySelectorAll('blockquote, [data-testid*="quote" i]'))
          .filter(q => !el.contains(q));
        if (prevs.length) {
          for (const q of prevs) {
            const qt = (q.innerText || '').trim();
            if (qt && !quotes.includes(qt)) quotes.push(qt);
          }
          break;
        }
      }
      turns.push({ role: 'user', text: el.innerText || '', quotes });
    } else {
      const mdBlocks = Array.from(el.querySelectorAll('.standard-markdown, .progressive-markdown'))
        .filter(b => !b.closest('[data-testid="user-message"]'));
      const text = mdBlocks.length
        ? mdBlocks.map(b => (b.innerText || '').trim()).filter(Boolean).join('\n\n')
        : (el.innerText || '');
      if (text.trim()) turns.push({ role: 'assistant', text });
    }
  }
  const heading = document.querySelector('h2, [data-testid="chat-title-button"]');
  const title = (heading && heading.innerText ? heading.innerText.trim() : '') || document.title || '';
  return { url: location.href, title, turns };
});
"""
    if site == "gemini":
        return r"""
await page.waitForTimeout(2500);
const count = await page.evaluate(() => Math.max(
  document.querySelectorAll('user-query').length,
  document.querySelectorAll('model-response').length
));
const turns = [];
for (let i = 0; i < count; i++) {
  await page.evaluate((idx) => {
    const uq = document.querySelectorAll('user-query')[idx];
    if (uq) uq.scrollIntoView({ block: 'center' });
  }, i);
  await page.waitForTimeout(350);
  await page.evaluate((idx) => {
    const uq = document.querySelectorAll('user-query')[idx];
    if (!uq) return;
    const exp = uq.querySelector('button[aria-label*="Expand" i]');
    if (exp && exp.getAttribute('aria-expanded') === 'false') exp.click();
  }, i);
  await page.waitForTimeout(250);
  await page.evaluate((idx) => {
    const mr = document.querySelectorAll('model-response')[idx];
    if (mr) mr.scrollIntoView({ block: 'center' });
  }, i);
  await page.waitForTimeout(350);
  const pair = await page.evaluate((idx) => {
    const uq = document.querySelectorAll('user-query')[idx];
    const mr = document.querySelectorAll('model-response')[idx];
    return {
      user: uq ? (uq.innerText || '') : '',
      model: mr ? (mr.innerText || '') : ''
    };
  }, i);
  if (pair.user.trim()) turns.push({ role: 'user', text: pair.user });
  if (pair.model.trim()) turns.push({ role: 'assistant', text: pair.model });
}
const title = await page.evaluate(() => {
  const active = document.querySelector('a.selected, [aria-current="page"]');
  const t = active ? (active.innerText || '').trim().split('\n')[0].trim() : '';
  return t || document.title || '';
});
return { url: page.url(), title, turns };
"""
    if site == "chatgpt":
        return r"""
try { await page.waitForSelector('[data-message-author-role], [data-turn-key]', { timeout: 10000 }); } catch {}
await page.waitForTimeout(1500);
const roleCount = await page.evaluate(() => document.querySelectorAll('[data-message-author-role]').length);
if (roleCount > 0) {
  for (let i = 0; i < roleCount; i += 4) {
    await page.evaluate((idx) => {
      const el = document.querySelectorAll('[data-message-author-role]')[idx];
      if (el) el.scrollIntoView({ block: 'center' });
    }, i);
    await page.waitForTimeout(200);
  }
  return await page.evaluate(() => {
    const turns = [];
    for (const el of Array.from(document.querySelectorAll('[data-message-author-role]'))) {
      const role = el.getAttribute('data-message-author-role');
      if (role !== 'user' && role !== 'assistant') continue;
      const body = el.querySelector('.markdown, .whitespace-pre-wrap') || el;
      const text = (body.innerText || '').trim();
      if (text) turns.push({ role, text });
    }
    return { url: location.href, title: document.title || '', turns };
  });
}
// ChatGPT keeps only a window of `[data-turn-key]` blocks in the page and swaps them as the
// thread scrolls, so no single read holds a long thread: go to the top, then sweep down
// collecting each block by its key.
const readWindow = () => page.evaluate(() => {
  const sc = document.querySelector('.thread-scroll-container')
    || Array.from(document.querySelectorAll('main *')).find((e) => e.scrollHeight > e.clientHeight + 200 && /auto|scroll/.test(getComputedStyle(e).overflowY));
  return {
    blocks: Array.from(document.querySelectorAll('[data-turn-key]')).map((e) => [e.getAttribute('data-turn-key'), e.innerText || '']),
    top: sc ? sc.scrollTop : 0,
    height: sc ? sc.scrollHeight : 0,
    view: sc ? sc.clientHeight : 0,
    scroller: !!sc,
    loading: /Loading older messages/.test((document.querySelector('main') || document.body).innerText || ''),
  };
});
const scrollTo = (y) => page.evaluate((y) => {
  const sc = document.querySelector('.thread-scroll-container')
    || Array.from(document.querySelectorAll('main *')).find((e) => e.scrollHeight > e.clientHeight + 200 && /auto|scroll/.test(getComputedStyle(e).overflowY));
  if (sc) sc.scrollTop = y;
}, y);
let w = await readWindow();
let atTop = !w.scroller;
let settled = 0;
for (let i = 0; i < 80 && !atTop; i++) {
  const before = w.blocks.length ? w.blocks[0][0] : '';
  await scrollTo(0);
  await page.waitForTimeout(700);
  w = await readWindow();
  const first = w.blocks.length ? w.blocks[0][0] : '';
  settled = (w.top <= 1 && !w.loading && first === before) ? settled + 1 : 0;
  atTop = settled >= 2;
}
const order = [];
const texts = {};
let complete = false;
let atBottom = 0;
for (let i = 0; i < 600; i++) {
  w = await readWindow();
  for (const [key, text] of w.blocks) {
    if (!(key in texts)) { order.push(key); texts[key] = ''; }
    if (text.length > texts[key].length) texts[key] = text;
  }
  if (!w.scroller) { complete = true; break; }
  atBottom = (w.top + w.view >= w.height - 4) ? atBottom + 1 : 0;
  if (atBottom >= 2) { complete = atTop; break; }
  await scrollTo(w.top + Math.max(200, Math.floor(w.view * 0.6)));
  await page.waitForTimeout(450);
}
const turns = order.filter((key) => texts[key].trim()).map((key) => ({ role: 'block', text: texts[key] }));
return { url: page.url(), title: await page.title(), turns, complete };
"""
    raise ChromeError(f"Unsupported site: {site!r}")


# --- Public API --------------------------------------------------------------


def list_chrome_chats(*, site="all", limit=30, browser=None, runner=_run_browse):
    """List recent web chats from Chrome for one site or all supported sites."""
    ensure_connected(runner=runner, browser=browser)
    sites = SITES if site == "all" else (site,)
    results = []
    for s in sites:
        if s not in _SITE_LIST_URLS:
            raise ChromeError(f"Unsupported site {s!r}; choose from {', '.join(SITES)} or 'all'")
        with _chrome_tab(_SITE_LIST_URLS[s], runner=runner, browser=browser) as tab_id:
            data = _exec_js(tab_id, _list_js(s, limit), runner=runner, timeout_s=45)
        origin = data.get("origin") or _SITE_LIST_URLS[s]
        for item in data.get("items") or []:
            href = item.get("href") or ""
            full_url = urljoin(origin, href)
            results.append({
                "site": s,
                "id": item.get("id") or "",
                "title": item.get("title") or "(untitled)",
                "url": full_url,
            })
    return results


def resolve_chrome_target(target, *, site="all", limit=30, browser=None, runner=_run_browse):
    """Resolve a URL, exact chat title, or unique id prefix to a chat descriptor dict."""
    if is_chat_url(target):
        detected_site, clean_url, cid = detect_site(target)
        if not cid:
            raise ChromeError(
                f"URL {target!r} looks like {detected_site} but is missing a conversation id path."
            )
        if site != "all" and site != detected_site:
            raise ChromeError(f"URL is for {detected_site}, which conflicts with --site {site}")
        return {"site": detected_site, "id": cid, "title": "", "url": clean_url}

    chats = list_chrome_chats(site=site, limit=limit, browser=browser, runner=runner)
    exact = [c for c in chats if c["title"] == target]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        desc = "\n".join(f"  [{c['site']}] {c['id']}  {c['title']}  {c['url']}" for c in exact)
        raise ChromeError(
            f"{target!r} matches {len(exact)} Chrome chats; pass --site or the full URL:\n{desc}"
        )

    by_id = [c for c in chats if c["id"] and c["id"].startswith(target)]
    if len(by_id) == 1:
        return by_id[0]
    if len(by_id) > 1:
        desc = "\n".join(f"  [{c['site']}] {c['id']}  {c['title']}  {c['url']}" for c in by_id)
        raise ChromeError(f"{target!r} matches {len(by_id)} Chrome chat ids; be more specific:\n{desc}")

    raise ChromeError(
        f"No Chrome chat matching {target!r} in site={site!r} (top {limit}). "
        f"Pass the full chat URL or run 'jsonl2md list-chrome-chats --site {site}'."
    )


def fetch_chrome_chat(url, *, site=None, browser=None, timeout_s=90, runner=_run_browse):
    """Open `url` in a fresh background Chrome tab, extract spoken turns, and close the tab."""
    detected_site, clean_url, cid = detect_site(url)
    use_site = site or detected_site
    if use_site not in SITES:
        raise ChromeError(
            f"Unsupported chat URL {url!r}. Supported hosts: claude.ai, gemini.google.com, chatgpt.com."
        )
    ensure_connected(runner=runner, browser=browser)
    with _chrome_tab(clean_url or url, runner=runner, browser=browser) as tab_id:
        data = _exec_js(tab_id, _extract_js(use_site), runner=runner, timeout_s=timeout_s)
    if data.get("complete") is False:
        raise ChromeError(
            f"Could not read the whole thread at {clean_url or url}: the page never settled at both ends, "
            "so part of it may be missing. Nothing was written. Try again, or raise --timeout for a very long thread."
        )
    turns = normalize_extracted_turns(use_site, data.get("turns"))
    title = clean_page_title(use_site, data.get("title"), fallback_id=cid)
    return {
        "site": use_site,
        "id": cid,
        "title": title,
        "url": data.get("url") or clean_url or url,
        "turns": turns,
    }
