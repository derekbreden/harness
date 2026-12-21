"""Derek's canonical Cold Arrival library, multi-channel threshold renderer, and blind evaluator.

Pure standard library Python 3.9+.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import html
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")

CHANNELS: dict[str, dict[str, str]] = {
    "google-search": {
        "name": "Google Search & Paid Ad",
        "sequence": "Search query → Sponsored ad or organic result among rivals → Live landing & first input",
        "prompt_context": "You just searched Google for the query shown on screen.",
    },
    "app-store": {
        "name": "Apple App Store Search",
        "sequence": "App Store query → Listing + 3 screenshots among rivals → Get → Open → Launch splash → Welcome & first tap",
        "prompt_context": "You are on your iPhone in the Apple App Store and just searched for the phrase shown on screen.",
    },
    "play-store": {
        "name": "Google Play Store Search",
        "sequence": "Play Store query → Listing among rivals → Install → Open → Launch splash → Welcome & first tap",
        "prompt_context": "You are on your Android phone in the Google Play Store and just searched for the phrase shown on screen.",
    },
    "text-invite": {
        "name": "Text / Group Chat Invite",
        "sequence": "Incoming text message + link preview bubble → Tap link → Live room or shared page",
        "prompt_context": "Someone just texted you a link on your phone.",
    },
    "email-inbox": {
        "name": "Email Inbox",
        "sequence": "Inbox row beside ordinary mail → Open message → Click primary link → Landing screen",
        "prompt_context": "You are checking your email inbox and see a new message alongside ordinary mail.",
    },
    "desktop-download": {
        "name": "Desktop Web Download & Install",
        "sequence": "Website download click → OS download / DMG / installer prompt → First app launch window",
        "prompt_context": "You are on your computer downloading and opening a desktop app for the first time.",
    },
    "qr-scan": {
        "name": "Physical or Screen QR Scan",
        "sequence": "Camera QR banner → Tap notification → Live room or join flow",
        "prompt_context": "You just pointed your phone camera at a QR code and tapped the link banner.",
    },
}

FORBIDDEN_BRIEF_KEYS = frozenset(
    {
        "story",
        "scenario",
        "persona",
        "backstory",
        "prompt_context",
        "example",
        "checklist",
        "rubric",
        "hint",
        "hints",
        "expected",
        "goal",
        "instructions",
    }
)

FORBIDDEN_SPOILER_PATTERNS = (
    re.compile(r"\bcold[\s_-]?arrival\s+(test|eval|rubric|harness)\b", re.I),
    re.compile(r"\bclick here to test our\b", re.I),
    re.compile(r"\bfor blind (agent|reader|evaluator)\b", re.I),
    re.compile(r"\btest fixture\b", re.I),
)


def default_module_root() -> Path:
    env = os.environ.get("COLD_ARRIVAL_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    return Path(__file__).resolve().parent


def arrivals_dir(root: Path) -> Path:
    return root / "arrivals"


def index_path(root: Path) -> Path:
    return root / "references" / "index.md"


def gallery_path(root: Path) -> Path:
    return root / "gallery.html"


def to_local_url(path: Path | str) -> str:
    resolved = Path(path).expanduser().resolve()
    if shutil.which("local-url"):
        proc = subprocess.run(
            ["local-url", "--no-check", str(resolved)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip().splitlines()[0]
    dev_root = (Path.home() / "Developer").resolve()
    if resolved.is_relative_to(dev_root):
        return "http://localhost:4777/dev/" + resolved.relative_to(dev_root).as_posix()
    return str(resolved)


def resolve_entry_path(entry_path: str, base_dir: Path | None = None) -> Path | None:
    if not entry_path:
        return None
    if entry_path.startswith(("http://", "https://")):
        return None
    expanded = Path(entry_path).expanduser()
    if expanded.is_absolute():
        return expanded.resolve()
    if entry_path.startswith("dev/"):
        return (Path.home() / "Developer" / entry_path[4:]).resolve()
    if base_dir is not None:
        return (base_dir / entry_path).resolve()
    return (Path.home() / "Developer" / entry_path).resolve()


def resolve_entry_url(arrival: dict[str, Any]) -> str:
    raw = str(arrival.get("entry_url") or "").strip()
    if raw.startswith(("http://", "https://")):
        return raw
    ep = str(arrival.get("entry_path") or "").strip()
    if ep:
        p = resolve_entry_path(ep, arrival.get("_dir"))
        if p is not None:
            return to_local_url(p)
    return raw


def load_arrival(folder: Path) -> dict[str, Any]:
    meta_path = folder / "arrival.json"
    if not meta_path.is_file():
        raise ValueError(f"{folder.name}: missing arrival.json")
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{folder.name}: invalid JSON in arrival.json ({exc})") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{folder.name}: arrival.json must contain a JSON object")
    out = dict(data)
    out["_dir"] = folder
    out["_meta_path"] = meta_path
    return out


def discover_arrivals(root: Path) -> list[dict[str, Any]]:
    adir = arrivals_dir(root)
    if not adir.is_dir():
        return []
    found: list[dict[str, Any]] = []
    for entry in sorted(adir.iterdir()):
        if entry.is_dir() and not entry.name.startswith("."):
            found.append(load_arrival(entry))
    found.sort(key=lambda a: (str(a.get("date", "")), str(a.get("slug", ""))), reverse=True)
    return found


def find_arrival(root: Path, slug: str) -> dict[str, Any]:
    folder = arrivals_dir(root) / slug
    if not folder.is_dir():
        available = [a["slug"] for a in discover_arrivals(root)]
        raise KeyError(
            f"unknown arrival '{slug}'. Available: {', '.join(available) if available else '(none)'}"
        )
    return load_arrival(folder)


def combined_verbatim_quotes(arrival: dict[str, Any]) -> str:
    parts: list[str] = []
    for item in arrival.get("verbatim_reactions", []):
        if isinstance(item, dict) and isinstance(item.get("text"), str):
            parts.append(item["text"])
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# Structurally isolated bare-trigger blind brief
# ---------------------------------------------------------------------------


def build_bare_brief(payload: dict[str, Any]) -> dict[str, str]:
    """Validate and return ONLY {channel, trigger, url, device}.

    Rejects story/rubric/hint contamination structurally (Wrench #1).
    """
    if not isinstance(payload, dict):
        raise ValueError("brief payload must be a JSON object")
    allowed = {"channel", "trigger", "url", "device"}
    extra = sorted(set(payload.keys()) - allowed)
    if extra:
        bad = ", ".join(extra)
        raise ValueError(
            f"bare brief rejects extra context keys ({bad}); only {sorted(allowed)} are permitted"
        )
    channel = str(payload.get("channel") or "").strip()
    if channel not in CHANNELS:
        raise ValueError(
            f"unsupported channel {channel!r}; expected one of {', '.join(sorted(CHANNELS))}"
        )
    trigger = str(payload.get("trigger") or "").strip()
    if not trigger:
        raise ValueError("trigger must be a non-empty single-line string")
    if "\n" in trigger or "\r" in trigger:
        raise ValueError("trigger must be a single line (no multi-line story injection)")
    if len(trigger) > 140:
        raise ValueError("trigger exceeds 140 characters; keep it to the real search/message trigger")
    url = str(payload.get("url") or "").strip()
    if not url:
        raise ValueError("url must be non-empty")
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"url must be http:// or https:// (got {url!r})")
    device = str(payload.get("device") or "phone").strip().lower()
    if device not in ("phone", "desktop"):
        raise ValueError(f"device must be 'phone' or 'desktop' (got {device!r})")
    return {
        "channel": channel,
        "trigger": trigger,
        "url": url,
        "device": device,
    }


def render_bare_prompt(brief: dict[str, str], *, staged_screenshots: bool = False) -> str:
    clean = build_bare_brief(brief)
    ch = CHANNELS[clean["channel"]]
    if staged_screenshots:
        opening = (
            f"{ch['prompt_context']}\n"
            f"Trigger: {clean['trigger']}\n"
            f"Device: {clean['device']}\n\n"
            "You are seeing the exact screens in order as you arrive from outside and tap through.\n"
            "React candidly as an ordinary first-time person — not a designer or developer.\n"
        )
    else:
        opening = (
            f"{ch['prompt_context']}\n"
            f"Trigger: {clean['trigger']}\n"
            f"Device: {clean['device']}\n"
            f"Start URL: {clean['url']}\n\n"
            "Open the Start URL and act naturally as an ordinary first-time person.\n"
            "You are completely free to pick any result, tap a competitor instead, go back, or stop whenever you lose interest.\n"
        )
    return (
        opening
        + "\nReport honestly in plain language:\n"
        "1. First impression at the threshold — what caught your eye, what felt off, and which option you would actually choose (and why).\n"
        "2. Transition & first 3 seconds after landing — did what opened match what you expected from the step before?\n"
        "3. First move — what did you think you were supposed to do first, and where (if anywhere) did you pause or think 'what are you asking me for?'\n"
        "4. Stay or leave — would you keep going, try a different option, or close it?\n"
    )


# ---------------------------------------------------------------------------
# Multi-channel offline threshold renderer (`cold-arrival render`)
# ---------------------------------------------------------------------------


def _esc(value: Any) -> str:
    return html.escape(str(value or ""), quote=True)


def _check_html_spoilers(rendered_html: str) -> list[str]:
    hits: list[str] = []
    for pat in FORBIDDEN_SPOILER_PATTERNS:
        m = pat.search(rendered_html)
        if m:
            hits.append(m.group(0))
    return hits


def _render_google_search(spec: dict[str, Any]) -> str:
    query = str(spec.get("trigger") or spec.get("query") or "").strip()
    if not query:
        raise ValueError("google-search spec requires 'trigger' (search query)")
    results = spec.get("results")
    if not isinstance(results, list) or not results:
        raise ValueError("google-search spec requires a non-empty 'results' list")
    stats = str(spec.get("stats") or "About 12,400,000 results (0.31 seconds)")
    rival_mode = str(spec.get("rival_mode") or "capture").strip().lower()
    if rival_mode not in ("capture", "external"):
        raise ValueError("rival_mode must be 'capture' or 'external'")

    cards_html: list[str] = []
    for idx, item in enumerate(results, 1):
        if not isinstance(item, dict):
            raise ValueError(f"results[{idx - 1}] must be an object")
        title = str(item.get("title") or "").strip()
        site = str(item.get("site") or "").strip()
        display_url = str(item.get("display_url") or item.get("url") or "").strip()
        desc = str(item.get("description") or "").strip()
        href = str(item.get("href") or item.get("url") or "#").strip()
        is_ours = bool(item.get("ours"))
        is_sponsored = bool(item.get("sponsored"))
        icon_text = str(item.get("icon_text") or (site[:1].upper() if site else "•"))
        icon_bg = str(item.get("icon_bg") or ("#111315" if is_ours else "#f1f3f4"))
        icon_fg = str(item.get("icon_fg") or ("#fbf9f4" if is_ours else "#202124"))
        icon_img = str(item.get("icon_img") or "").strip()
        meta_line = str(item.get("meta") or "").strip()
        sitelinks = item.get("sitelinks") or []

        if icon_img:
            fav = f'<span class="g-fav"><img src="{_esc(icon_img)}" alt=""></span>'
        else:
            fav = (
                f'<span class="g-fav" style="background:{_esc(icon_bg)};color:{_esc(icon_fg)};'
                f'border-color:{_esc(icon_bg)}">{_esc(icon_text)}</span>'
            )

        sponsored_html = '<div class="g-sponsored">Sponsored</div>' if is_sponsored else ""
        kind = "ours" if is_ours else "rival"
        target_attr = ' target="_blank" rel="noopener"' if (not is_ours and rival_mode == "external") else ""
        sitelinks_html = ""
        if isinstance(sitelinks, list) and sitelinks:
            sl_parts = []
            for sl in sitelinks:
                sl_parts.append(
                    f'<div class="g-sitelink">'
                    f'<a href="{_esc(sl.get("href") or href)}" data-kind="{kind}" data-pos="{idx}">'
                    f'{_esc(sl.get("title"))}</a>'
                    f'<p>{_esc(sl.get("description"))}</p></div>'
                )
            sitelinks_html = f'<div class="g-sitelinks">{"".join(sl_parts)}</div>'
        meta_html = f'<div class="g-meta">{_esc(meta_line)}</div>' if meta_line else ""
        cls = "g-result ad" if is_sponsored else "g-result"
        cards_html.append(
            f'<article class="{cls}" data-kind="{kind}" data-pos="{idx}">'
            f"{sponsored_html}"
            f'<div class="g-cite">{fav}<div class="g-site-meta">'
            f'<div class="g-site">{_esc(site)}</div>'
            f'<div class="g-url">{_esc(display_url)}</div>'
            f"</div></div>"
            f'<a class="g-title" href="{_esc(href)}" data-kind="{kind}" data-pos="{idx}"'
            f' data-title="{_esc(title)}" data-site="{_esc(site)}"{target_attr}>{_esc(title)}</a>'
            f'<p class="g-desc">{_esc(desc)}</p>'
            f"{sitelinks_html}{meta_html}</article>"
        )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<link rel="icon" href="data:,">
<title>{_esc(query)} - Google Search</title>
<style>
*, *::before, *::after {{ box-sizing: border-box; }}
:root {{
  --bg: #ffffff; --text: #202124; --muted: #4d5156; --subtle: #70757a;
  --link: #1a0dab; --border: #dadce0; --line: #ebebeb; --focus: #1a73e8;
}}
html, body {{
  margin: 0; padding: 0; background: var(--bg); color: var(--text);
  font: 14px/1.58 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif;
  -webkit-font-smoothing: antialiased;
}}
a {{ color: var(--link); text-decoration: none; }}
a:hover {{ text-decoration: underline; }}
a:focus-visible, button:focus-visible {{ outline: 2px solid var(--focus); outline-offset: 2px; border-radius: 4px; }}
.g-header {{ border-bottom: 1px solid var(--line); padding: 20px 24px 0; background: #fff; }}
.g-top {{ display: flex; align-items: center; gap: 28px; max-width: 1180px; }}
.g-logo {{
  display: inline-flex; align-items: center; flex-shrink: 0; user-select: none;
  font: 600 28px/1 "Product Sans", -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif;
  letter-spacing: -0.03em;
}}
.g-logo .b {{ color: #4285f4; }} .g-logo .r {{ color: #ea4335; }}
.g-logo .y {{ color: #fbbc05; }} .g-logo .g {{ color: #34a853; }}
.g-searchbox {{
  flex: 1; max-width: 692px; display: flex; align-items: center; height: 46px;
  border-radius: 24px; background: #fff; border: 1px solid #dfe1e5;
  box-shadow: 0 1px 6px rgba(32,33,36,0.14); padding: 0 14px 0 20px; gap: 10px;
}}
.g-searchbox input {{
  flex: 1; min-width: 0; border: 0; outline: 0; background: transparent;
  font: 16px/1.2 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif; color: var(--text);
}}
.g-icon-btn {{
  display: inline-flex; align-items: center; justify-content: center; width: 32px; height: 32px;
  border: 0; background: none; color: #5f6368; cursor: pointer; padding: 0; flex-shrink: 0;
}}
.g-divider {{ width: 1px; height: 24px; background: #dadce0; flex-shrink: 0; }}
.g-tabs {{
  display: flex; align-items: center; gap: 22px; margin-top: 14px; padding-left: 120px;
  overflow-x: auto; scrollbar-width: none;
}}
.g-tabs::-webkit-scrollbar {{ display: none; }}
.g-tab {{
  font-size: 14px; font-weight: 500; color: #5f6368; padding: 0 4px 11px;
  border-bottom: 3px solid transparent; white-space: nowrap;
}}
.g-tab.active {{ color: var(--text); border-bottom-color: var(--text); font-weight: 600; }}
.g-main {{ max-width: 1180px; padding: 18px 24px 64px; }}
.g-col {{ margin-left: 120px; max-width: 652px; }}
.g-stats {{ font-size: 13px; color: var(--subtle); margin: 0 0 18px; }}
.g-result {{ margin-bottom: 28px; }}
.g-result.ad {{ padding-bottom: 22px; margin-bottom: 24px; border-bottom: 1px solid var(--line); }}
.g-sponsored {{ font-size: 13px; font-weight: 700; color: var(--text); margin-bottom: 6px; }}
.g-cite {{ display: flex; align-items: center; gap: 12px; margin-bottom: 5px; }}
.g-fav {{
  width: 28px; height: 28px; border-radius: 50%; border: 1px solid #e2e4e8;
  display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0;
  font-size: 13px; font-weight: 800; overflow: hidden;
}}
.g-fav img {{ width: 100%; height: 100%; object-fit: cover; }}
.g-site-meta {{ min-width: 0; line-height: 1.3; }}
.g-site {{ font-size: 14px; color: var(--text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.g-url {{ font-size: 13px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.g-title {{ display: inline-block; font-size: 20px; line-height: 1.3; color: var(--link); margin: 2px 0 4px; }}
.g-desc {{ margin: 0; font-size: 14px; line-height: 1.58; color: var(--muted); }}
.g-sitelinks {{
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 24px;
  margin-top: 12px; padding-top: 10px; border-top: 1px solid #f1f3f4;
}}
.g-sitelink a {{ display: block; font-size: 15px; line-height: 1.35; margin-bottom: 2px; }}
.g-sitelink p {{ margin: 0; font-size: 13px; line-height: 1.45; color: var(--muted); }}
.g-meta {{ font-size: 13px; color: var(--subtle); margin-top: 4px; }}
.rival-modal[hidden] {{ display: none; }}
.rival-modal {{
  position: fixed; inset: 0; background: rgba(32,33,36,0.45);
  display: flex; align-items: center; justify-content: center; padding: 20px; z-index: 50;
}}
.rival-card {{
  background: #fff; border-radius: 14px; padding: 24px; max-width: 440px; width: 100%;
  box-shadow: 0 12px 36px rgba(0,0,0,0.2);
}}
.rival-card h2 {{ margin: 0 0 8px; font-size: 18px; }}
.rival-card p {{ margin: 0 0 16px; color: var(--muted); font-size: 14px; }}
.rival-card button {{
  background: #1a73e8; color: #fff; border: 0; border-radius: 999px;
  padding: 10px 18px; font-size: 14px; font-weight: 600; cursor: pointer;
}}
@media (max-width: 820px) {{
  .g-header {{ padding: 14px 16px 0; }}
  .g-top {{ flex-direction: column; align-items: stretch; gap: 12px; }}
  .g-logo {{ justify-content: center; font-size: 26px; }}
  .g-searchbox {{ max-width: none; height: 44px; padding: 0 10px 0 16px; }}
  .g-tabs {{ padding-left: 0; margin-top: 12px; gap: 18px; }}
  .g-main {{ padding: 14px 16px 48px; }}
  .g-col {{ margin-left: 0; max-width: none; }}
  .g-title {{ font-size: 19px; }}
  .g-sitelinks {{ grid-template-columns: 1fr; gap: 10px; }}
}}
</style>
</head>
<body>
<header class="g-header">
  <div class="g-top">
    <div class="g-logo" aria-label="Google">
      <span class="b">G</span><span class="r">o</span><span class="y">o</span><span class="b">g</span><span class="g">l</span><span class="r">e</span>
    </div>
    <form class="g-searchbox" role="search" onsubmit="return false">
      <input type="search" aria-label="Search" value="{_esc(query)}" readonly>
      <button type="button" class="g-icon-btn" aria-label="Clear search" tabindex="-1">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6L6 18M6 6l12 12"/></svg>
      </button>
      <span class="g-divider" aria-hidden="true"></span>
      <button type="submit" class="g-icon-btn" aria-label="Search" style="color:#4285f4">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="M20 20l-4.2-4.2"/></svg>
      </button>
    </form>
  </div>
  <nav class="g-tabs" aria-label="Search categories">
    <span class="g-tab active" aria-current="page">All</span>
    <span class="g-tab">Shopping</span>
    <span class="g-tab">Images</span>
    <span class="g-tab">Videos</span>
    <span class="g-tab">Forums</span>
  </nav>
</header>
<main class="g-main">
  <div class="g-col">
    <p class="g-stats">{_esc(stats)}</p>
    {"".join(cards_html)}
  </div>
</main>
<div class="rival-modal" id="rivalModal" hidden role="dialog" aria-modal="true">
  <div class="rival-card">
    <h2 id="rivalTitle"></h2>
    <p id="rivalBody"></p>
    <button type="button" id="rivalBack">Back to search results</button>
  </div>
</div>
<script>
(function() {{
  const rivalMode = {json.dumps(rival_mode)};
  window.__coldArrivalTrace = {{ channel: "google-search", trigger: {json.dumps(query)}, events: [] }};
  const modal = document.getElementById("rivalModal");
  const rTitle = document.getElementById("rivalTitle");
  const rBody = document.getElementById("rivalBody");
  document.getElementById("rivalBack").addEventListener("click", () => {{ modal.hidden = true; }});
  document.addEventListener("click", (ev) => {{
    const a = ev.target.closest("a[data-kind]");
    if (!a) return;
    const kind = a.getAttribute("data-kind");
    window.__coldArrivalTrace.events.push({{
      at: new Date().toISOString(),
      kind,
      position: Number(a.getAttribute("data-pos") || 0),
      title: a.getAttribute("data-title") || a.textContent.trim(),
      href: a.getAttribute("href"),
    }});
    if (kind === "rival" && rivalMode === "capture") {{
      ev.preventDefault();
      rTitle.textContent = a.getAttribute("data-site") || a.textContent.trim();
      rBody.textContent = "You selected an external result outside this preview (" + (a.getAttribute("href") || "") + ").";
      modal.hidden = false;
    }}
  }});
}})();
</script>
</body>
</html>
"""


def _render_app_store(spec: dict[str, Any]) -> str:
    query = str(spec.get("trigger") or spec.get("query") or "").strip()
    if not query:
        raise ValueError("app-store spec requires 'trigger' (App Store search phrase)")
    app = spec.get("app")
    if not isinstance(app, dict):
        raise ValueError("app-store spec requires an 'app' object")
    app_name = str(app.get("name") or "").strip()
    if not app_name:
        raise ValueError("app-store app requires 'name'")
    app_subtitle = str(app.get("subtitle") or "").strip()
    app_developer = str(app.get("developer") or "").strip()
    app_category = str(app.get("category") or "Games").strip()
    app_age = str(app.get("age") or "4+").strip()
    app_price = str(app.get("price") or "Free").strip()
    app_icon = str(app.get("icon") or "").strip()
    app_description = str(app.get("description") or "").strip()
    app_screenshots = app.get("screenshots") or []
    app_meta_chips = app.get("meta_chips") or [app_category, app_developer]
    app_rating_stars = int(app.get("rating_stars") or 0)
    app_rating_count = str(app.get("rating_count") or "").strip()

    rivals_above = spec.get("rivals_above") or []
    rivals_below = spec.get("rivals_below") or []
    splash = spec.get("splash") or {"bg": "#0b1a16", "duration_ms": 650}
    download_ms = int(spec.get("download_ms") or 850)
    landing_url = str(spec.get("landing_url") or "").strip()
    start_screen = str(spec.get("start_screen") or "").strip()
    screens = spec.get("screens") or {}
    theme = str(spec.get("theme") or "dark").strip().lower()
    if theme not in ("dark", "light"):
        raise ValueError("app-store theme must be 'dark' or 'light'")

    if not landing_url and (not isinstance(screens, dict) or not start_screen or start_screen not in screens):
        raise ValueError("app-store spec requires either 'landing_url' or 'screens' with a valid 'start_screen'")

    def render_stars(n: int) -> str:
        full = max(0, min(5, n))
        return "★" * full + "☆" * (5 - full)

    above_html = ""
    if rivals_above:
        top_r = rivals_above[0]
        top_shots = top_r.get("screenshots") or []
        if top_shots:
            shot_imgs = "".join(f'<img src="{_esc(s)}" alt="">' for s in top_shots[:3])
            above_html = f'<div class="ios-peek-strip" data-rival="{_esc(top_r.get("name", "Other app"))}">{shot_imgs}</div>'
        else:
            above_html = (
                f'<div class="ios-peek-banner" data-rival="{_esc(top_r.get("name", "Other app"))}">'
                f'<div class="ios-peek-card" style="background:{_esc(top_r.get("bg_a", "#2b5876"))}">'
                f'<span>{_esc(top_r.get("badge_a", "Popular"))}</span></div>'
                f'<div class="ios-peek-card" style="background:{_esc(top_r.get("bg_b", "#3a4d8f"))}">'
                f'<span>{_esc(top_r.get("badge_b", "Party"))}</span></div>'
                f'<div class="ios-peek-card" style="background:{_esc(top_r.get("bg_c", "#6c3483"))}">'
                f'<span>{_esc(top_r.get("badge_c", "Classic"))}</span></div>'
                f"</div>"
            )

    our_shots_html = "".join(
        f'<button type="button" class="ios-shot-btn" data-open-detail="1" aria-label="View screenshot {i}">'
        f'<img src="{_esc(src)}" alt=""></button>'
        for i, src in enumerate(app_screenshots[:3], 1)
    )

    detail_shots_html = "".join(
        f'<img class="ios-detail-shot" src="{_esc(src)}" alt="">'
        for src in app_screenshots
    )

    rivals_below_html = []
    for r in rivals_below:
        r_name = str(r.get("name") or "App")
        r_sub = str(r.get("subtitle") or "")
        r_btn = str(r.get("button") or "Get")
        r_stars = int(r.get("rating_stars") or 4)
        r_cnt = str(r.get("rating_count") or "12K")
        r_meta = " · ".join(str(x) for x in (r.get("meta_chips") or []))
        r_bg = str(r.get("icon_bg") or "#2c2c2e")
        r_fg = str(r.get("icon_fg") or "#ffffff")
        r_txt = str(r.get("icon_text") or r_name[:2].upper())
        r_img = str(r.get("icon") or "").strip()
        icon_el = (
            f'<img class="ios-app-icon" src="{_esc(r_img)}" alt="">'
            if r_img
            else f'<div class="ios-app-icon ios-icon-text" style="background:{_esc(r_bg)};color:{_esc(r_fg)}">{_esc(r_txt)}</div>'
        )
        r_shots = r.get("screenshots") or []
        r_shots_html = ""
        if r_shots:
            r_shots_html = '<div class="ios-shots">' + "".join(
                f'<div class="ios-shot-btn"><img src="{_esc(s)}" alt=""></div>' for s in r_shots[:3]
            ) + "</div>"
        rivals_below_html.append(
            f'<article class="ios-listing ios-rival" data-rival="{_esc(r_name)}">'
            f'<div class="ios-row">{icon_el}'
            f'<div class="ios-info"><div class="ios-name">{_esc(r_name)}</div>'
            f'<div class="ios-sub">{_esc(r_sub)}</div>'
            f'<div class="ios-stars">{render_stars(r_stars)} <span>{_esc(r_cnt)}</span></div></div>'
            f'<button type="button" class="ios-get-btn rival-btn" data-rival="{_esc(r_name)}">{_esc(r_btn)}</button>'
            f"</div>"
            f'{(f"<div class=ios-chips>{_esc(r_meta)}</div>" if r_meta else "")}'
            f"{r_shots_html}</article>"
        )

    chips_html = "".join(
        f'<span class="ios-chip">{_esc(c)}</span>' for c in app_meta_chips if str(c).strip()
    )
    our_icon_el = (
        f'<img class="ios-app-icon" src="{_esc(app_icon)}" alt="">'
        if app_icon
        else f'<div class="ios-app-icon ios-icon-text" style="background:#0d4a49;color:#fff">{_esc(app_name[:2].upper())}</div>'
    )
    splash_icon_el = (
        f'<img class="ios-splash-mark" src="{_esc(splash.get("icon") or "")}" alt="">'
        if splash.get("icon")
        else ""
    )

    screens_payload = json.dumps(
        {
            "query": query,
            "appName": app_name,
            "landingUrl": landing_url,
            "startScreen": start_screen,
            "downloadMs": download_ms,
            "splashMs": int(splash.get("duration_ms") or 650),
            "screens": screens,
        },
        ensure_ascii=False,
    ).replace("<", r"\u003c")

    is_dark = theme == "dark"
    store_bg = "#000000" if is_dark else "#ffffff"
    store_fg = "#ffffff" if is_dark else "#1c1c1e"
    store_muted = "#8e8e93" if is_dark else "#6e6e73"
    pill_bg = "#1c1c1e" if is_dark else "#efeff4"
    btn_bg = "#1c1c1e" if is_dark else "#f0f0f5"
    btn_fg = "#0a84ff" if is_dark else "#007aff"
    divider = "rgba(255,255,255,0.12)" if is_dark else "rgba(0,0,0,0.09)"
    tab_bg = "rgba(24,24,26,0.9)" if is_dark else "rgba(248,248,250,0.92)"
    search_bar_bg = "rgba(44,44,46,0.88)" if is_dark else "rgba(235,235,240,0.92)"

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex">
<link rel="icon" href="data:,">
<title>{_esc(query)} — App Store</title>
<style>
*, *::before, *::after {{ box-sizing: border-box; }}
:root {{
  --store-bg: {store_bg};
  --store-fg: {store_fg};
  --store-muted: {store_muted};
  --pill-bg: {pill_bg};
  --btn-bg: {btn_bg};
  --btn-fg: {btn_fg};
  --divider: {divider};
  --tab-bg: {tab_bg};
  --search-bg: {search_bar_bg};
}}
html, body {{
  margin: 0; padding: 0; min-height: 100%;
  background: #eceae4;
  color: var(--store-fg);
  font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "SF Pro Display", "Helvetica Neue", sans-serif;
  -webkit-font-smoothing: antialiased;
}}
body.stage-wrap {{
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  min-height: 100vh; padding: 24px 16px 28px;
}}
.phone-shell {{
  position: relative;
  width: 406px;
  height: 860px;
  border-radius: 52px;
  background: #0d0d0f;
  padding: 8px;
  box-shadow: 0 28px 70px rgba(0,0,0,0.28), 0 0 0 1px rgba(255,255,255,0.12) inset;
}}
.phone-screen {{
  position: relative;
  width: 100%;
  height: 100%;
  border-radius: 42px;
  overflow: hidden;
  background: var(--store-bg);
  user-select: none;
}}
.dynamic-island {{
  position: absolute; top: 10px; left: 50%; transform: translateX(-50%);
  width: 112px; height: 32px; border-radius: 20px; background: #000;
  z-index: 40; pointer-events: none;
}}
.ios-status {{
  position: absolute; top: 0; left: 0; right: 0; height: 50px;
  display: flex; align-items: center; justify-content: space-between;
  padding: 14px 26px 0; font-size: 15px; font-weight: 600; color: var(--store-fg);
  z-index: 35; pointer-events: none;
}}
.ios-status-icons {{ display: flex; align-items: center; gap: 6px; }}
.ios-view {{
  position: absolute; inset: 0; display: flex; flex-direction: column;
  background: var(--store-bg); transition: opacity 220ms ease, transform 240ms ease;
}}
.ios-view[hidden] {{ display: none; }}
.ios-scroll {{
  flex: 1; overflow-y: auto; padding-bottom: 104px; scrollbar-width: none;
}}
.ios-scroll::-webkit-scrollbar {{ display: none; }}
.ios-search-overlay {{
  position: absolute; top: 52px; left: 16px; right: 16px; z-index: 25;
  display: flex; align-items: center; gap: 10px;
}}
.ios-search-pill {{
  flex: 1; height: 42px; border-radius: 21px; background: var(--search-bg);
  backdrop-filter: blur(18px); -webkit-backdrop-filter: blur(18px);
  display: flex; align-items: center; padding: 0 12px 0 14px; gap: 8px;
  border: 1px solid rgba(255,255,255,0.12);
}}
.ios-search-query {{
  flex: 1; min-width: 0; font-size: 16px; color: var(--store-fg); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}}
.ios-search-x {{
  flex: 0 0 20px; width: 20px; height: 20px; border-radius: 50%; background: rgba(142,142,147,0.45);
  color: var(--store-bg); display: inline-flex; align-items: center; justify-content: center;
  font-size: 13px; font-weight: 700; line-height: 1;
}}
.ios-cancel-btn {{
  width: 40px; height: 40px; border-radius: 50%; border: 0;
  background: var(--search-bg); backdrop-filter: blur(18px); -webkit-backdrop-filter: blur(18px);
  color: var(--store-fg); font-size: 18px; display: inline-flex; align-items: center; justify-content: center;
  cursor: pointer; border: 1px solid rgba(255,255,255,0.12);
}}
.ios-peek-banner {{
  display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px;
  padding: 0 16px; height: 158px; overflow: hidden; opacity: 0.92; cursor: pointer;
}}
.ios-peek-card {{
  border-radius: 0 0 14px 14px; display: flex; align-items: flex-end; justify-content: center;
  padding: 14px 8px; color: #fff; font-weight: 800; font-size: 14px; text-align: center;
}}
.ios-peek-strip {{
  display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px;
  padding: 0 16px; height: 158px; overflow: hidden; cursor: pointer;
}}
.ios-peek-strip img {{ width: 100%; height: 100%; object-fit: cover; border-radius: 0 0 14px 14px; }}
.ios-listing {{ padding: 18px 16px 20px; border-bottom: 1px solid var(--divider); }}
.ios-row {{ display: flex; align-items: center; gap: 12px; }}
.ios-app-icon {{
  width: 62px; height: 62px; border-radius: 14px; flex-shrink: 0;
  object-fit: cover; border: 1px solid rgba(255,255,255,0.12);
}}
.ios-icon-text {{
  display: inline-flex; align-items: center; justify-content: center; font-weight: 800; font-size: 20px;
}}
.ios-info {{ flex: 1; min-width: 0; cursor: pointer; }}
.ios-name {{
  font-size: 17px; font-weight: 600; color: var(--store-fg); line-height: 1.22;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}}
.ios-sub {{
  font-size: 13.5px; color: var(--store-muted); margin-top: 2px; line-height: 1.25;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}}
.ios-stars {{ font-size: 12.5px; color: var(--store-muted); margin-top: 4px; letter-spacing: 1px; }}
.ios-stars span {{ letter-spacing: 0; }}
.ios-get-btn {{
  min-width: 74px; height: 32px; border-radius: 16px; border: 0;
  background: var(--btn-bg); color: var(--btn-fg);
  font-size: 15px; font-weight: 700; cursor: pointer; padding: 0 16px;
  display: inline-flex; align-items: center; justify-content: center;
  transition: transform 120ms ease, background 180ms ease;
}}
.ios-get-btn:active {{ transform: scale(0.95); }}
.ios-get-btn.is-open {{ background: #0a84ff; color: #fff; }}
.ios-get-btn.is-loading {{ background: transparent; padding: 0; min-width: 34px; width: 34px; }}
.ios-ring {{ width: 28px; height: 28px; position: relative; display: inline-flex; align-items: center; justify-content: center; }}
.ios-ring svg {{ width: 28px; height: 28px; transform: rotate(-90deg); }}
.ios-ring-stop {{ width: 8px; height: 8px; border-radius: 1.5px; background: #0a84ff; position: absolute; }}
.ios-chips {{
  display: flex; flex-wrap: wrap; align-items: center; gap: 8px;
  margin-top: 12px; font-size: 12.5px; color: var(--store-muted);
}}
.ios-chip {{ display: inline-flex; align-items: center; gap: 4px; }}
.ios-chip + .ios-chip::before {{ content: "·"; margin-right: 4px; opacity: 0.6; }}
.ios-shots {{
  display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-top: 12px;
}}
.ios-shot-btn {{
  padding: 0; border: 0; background: none; cursor: pointer; border-radius: 12px; overflow: hidden;
  border: 1px solid rgba(255,255,255,0.1);
}}
.ios-shot-btn img {{ width: 100%; aspect-ratio: 9 / 19.5; object-fit: cover; display: block; }}
.ios-tabbar {{
  position: absolute; left: 12px; right: 12px; bottom: 16px; height: 60px;
  border-radius: 30px; background: var(--tab-bg);
  backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px);
  border: 1px solid rgba(255,255,255,0.14);
  display: grid; grid-template-columns: repeat(5, 1fr); align-items: center;
  padding: 0 8px; z-index: 25;
}}
.ios-tab {{
  display: flex; flex-direction: column; align-items: center; gap: 2px;
  font-size: 10px; font-weight: 500; color: var(--store-muted);
}}
.ios-tab.active {{ color: #0a84ff; font-weight: 600; }}
.ios-tab svg {{ width: 21px; height: 21px; }}

/* Product Page Detail Sheet */
.ios-detail {{ z-index: 28; background: var(--store-bg); }}
.ios-detail-nav {{
  padding: 54px 16px 10px; display: flex; align-items: center; justify-content: space-between;
  border-bottom: 1px solid var(--divider);
}}
.ios-back-link {{
  border: 0; background: none; color: #0a84ff; font-size: 16px; font-weight: 500;
  cursor: pointer; padding: 4px 0; display: inline-flex; align-items: center; gap: 4px;
}}
.ios-detail-head {{ display: flex; gap: 16px; padding: 18px 16px 14px; align-items: center; }}
.ios-detail-head .ios-app-icon {{ width: 92px; height: 92px; border-radius: 21px; }}
.ios-detail-head h1 {{ margin: 0; font-size: 21px; font-weight: 700; line-height: 1.2; }}
.ios-detail-head p {{ margin: 4px 0 12px; font-size: 14px; color: var(--store-muted); }}
.ios-detail-facts {{
  display: grid; grid-template-columns: repeat(3, 1fr); border-top: 1px solid var(--divider);
  border-bottom: 1px solid var(--divider); margin: 0 16px; padding: 12px 0; text-align: center;
}}
.ios-fact small {{ display: block; font-size: 10.5px; color: var(--store-muted); text-transform: uppercase; letter-spacing: 0.04em; }}
.ios-fact strong {{ display: block; font-size: 15px; margin-top: 2px; }}
.ios-detail-strip {{
  display: flex; gap: 10px; overflow-x: auto; padding: 16px; scrollbar-width: none;
}}
.ios-detail-strip::-webkit-scrollbar {{ display: none; }}
.ios-detail-shot {{
  width: 210px; height: auto; border-radius: 16px; flex-shrink: 0;
  border: 1px solid rgba(255,255,255,0.12);
}}
.ios-detail-desc {{ padding: 0 16px 32px; font-size: 14.5px; line-height: 1.5; color: var(--store-fg); opacity: 0.92; }}

/* Launch Splash Screen */
.ios-splash {{
  z-index: 32; align-items: center; justify-content: center;
  background: {_esc(splash.get("bg") or "#071E18")};
}}
.ios-splash-mark {{ width: 88px; height: 88px; object-fit: contain; opacity: 0.96; }}

/* Interactive App Screen View */
.ios-app-view {{ z-index: 30; background: #071e18; }}
.ios-screen-stage {{ position: relative; width: 100%; height: 100%; }}
.ios-screen-img {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
.ios-hotspot {{
  position: absolute; border: 0; background: transparent; padding: 0; cursor: pointer;
  border-radius: 14px; -webkit-tap-highlight-color: transparent;
}}
.ios-hotspot:active {{ background: rgba(255,255,255,0.14); }}
.ios-hotspot:focus-visible {{ outline: 2px solid #f7ca57; outline-offset: 2px; }}

/* Native Modal / Rival Notice / Purchase Sheet */
.ios-sheet-backdrop[hidden] {{ display: none; }}
.ios-sheet-backdrop {{
  position: absolute; inset: 0; z-index: 38; background: rgba(0,0,0,0.58);
  display: flex; align-items: flex-end; justify-content: center; padding: 12px;
}}
.ios-sheet {{
  width: 100%; background: #1c1c1e; color: #fff; border-radius: 26px; padding: 20px;
  border: 1px solid rgba(255,255,255,0.14); box-shadow: 0 16px 40px rgba(0,0,0,0.45);
}}
.ios-sheet h3 {{ margin: 0 0 6px; font-size: 18px; }}
.ios-sheet p {{ margin: 0 0 16px; font-size: 14px; line-height: 1.45; color: #c7c7cc; }}
.ios-sheet-actions {{ display: flex; flex-direction: column; gap: 8px; }}
.ios-sheet-btn {{
  width: 100%; height: 44px; border-radius: 12px; border: 0; font-size: 15px; font-weight: 600; cursor: pointer;
}}
.ios-sheet-btn.primary {{ background: #0a84ff; color: #fff; }}
.ios-sheet-btn.secondary {{ background: #2c2c2e; color: #fff; }}

/* Quiet replay pill outside phone bezel on desktop (hidden when ?blind=1) */
.outer-utility {{
  margin-top: 14px; display: flex; align-items: center; gap: 10px;
  font-size: 12.5px; color: #5b5954;
}}
.outer-utility button {{
  border: 1px solid #cfc9bc; background: #faf8f3; color: #2b2926;
  border-radius: 999px; padding: 5px 12px; font-size: 12.5px; font-weight: 500; cursor: pointer;
}}
.outer-utility button:hover {{ background: #fff; border-color: #9e9686; }}
body.is-blind .outer-utility {{ display: none !important; }}

/* Real mobile viewport: go full-bleed */
@media (max-width: 500px) {{
  body.stage-wrap {{ padding: 0; background: var(--store-bg); display: block; }}
  .phone-shell {{ width: 100vw; height: 100dvh; border-radius: 0; padding: 0; box-shadow: none; background: var(--store-bg); }}
  .phone-screen {{ border-radius: 0; }}
  .dynamic-island, .ios-status, .outer-utility {{ display: none; }}
  .ios-search-overlay {{ top: 12px; }}
  .ios-detail-nav {{ padding-top: 14px; }}
}}
</style>
</head>
<body class="stage-wrap">
<div class="phone-shell">
  <div class="phone-screen" id="phoneScreen">
    <div class="dynamic-island" aria-hidden="true"></div>
    <div class="ios-status" id="iosStatus" aria-hidden="true">
      <span>9:41</span>
      <span class="ios-status-icons">
        <svg width="17" height="11" viewBox="0 0 17 11" fill="currentColor"><rect x="0" y="6" width="3" height="5" rx="0.8"/><rect x="4.5" y="4" width="3" height="7" rx="0.8"/><rect x="9" y="2" width="3" height="9" rx="0.8"/><rect x="13.5" y="0" width="3" height="11" rx="0.8"/></svg>
        <svg width="15" height="11" viewBox="0 0 15 11" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"><path d="M1.5 3.6a8.8 8.8 0 0 1 12 0"/><path d="M4 6.4a5.2 5.2 0 0 1 7 0"/><circle cx="7.5" cy="9.4" r="1.1" fill="currentColor" stroke="none"/></svg>
        <svg width="24" height="11" viewBox="0 0 24 11" fill="none"><rect x="0.7" y="0.7" width="20" height="9.6" rx="2.5" stroke="currentColor" stroke-width="1.2" opacity="0.55"/><rect x="2.2" y="2.2" width="17" height="6.6" rx="1.4" fill="currentColor"/><rect x="21.8" y="3.5" width="1.6" height="4" rx="0.8" fill="currentColor" opacity="0.55"/></svg>
      </span>
    </div>

    <!-- View 0: App Store Search -->
    <section class="ios-view" id="viewSearch" aria-label="App Store Search">
      <div class="ios-search-overlay">
        <div class="ios-search-pill">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" opacity="0.7" style="flex-shrink:0"><circle cx="11" cy="11" r="7"/><path d="M20 20l-4.2-4.2"/></svg>
          <span class="ios-search-query">{_esc(query)}</span>
          <span class="ios-search-x" aria-hidden="true">×</span>
        </div>
        <button type="button" class="ios-cancel-btn" id="cancelSearchBtn" aria-label="Cancel search">×</button>
      </div>
      <div class="ios-scroll">
        {above_html}
        <article class="ios-listing" id="ourListing">
          <div class="ios-row">
            <div data-open-detail="1" style="cursor:pointer">{our_icon_el}</div>
            <div class="ios-info" data-open-detail="1">
              <div class="ios-name">{_esc(app_name)}</div>
              <div class="ios-sub">{_esc(app_subtitle)}</div>
              <div class="ios-stars">{render_stars(app_rating_stars)} <span>{_esc(app_rating_count)}</span></div>
            </div>
            <button type="button" class="ios-get-btn" id="getBtn" data-action="get">Get</button>
          </div>
          <div class="ios-chips">{chips_html}</div>
          <div class="ios-shots">{our_shots_html}</div>
        </article>
        {"".join(rivals_below_html)}
      </div>
      <nav class="ios-tabbar" aria-label="App Store tabs">
        <span class="ios-tab"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="4" y="3" width="16" height="18" rx="3"/><path d="M8 8h8M8 12h8M8 16h5"/></svg>Today</span>
        <span class="ios-tab"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 3l3 6 6 3-6 3-3 6-3-6-6-3 6-3z"/></svg>Games</span>
        <span class="ios-tab"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/></svg>Apps</span>
        <span class="ios-tab"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="7" width="18" height="10" rx="5"/><path d="M8 12h4M10 10v4"/><circle cx="15.5" cy="11" r="1" fill="currentColor"/><circle cx="17.5" cy="13" r="1" fill="currentColor"/></svg>Arcade</span>
        <span class="ios-tab active"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1"><circle cx="11" cy="11" r="6.5"/><path d="M19.5 19.5l-4-4"/></svg>Search</span>
      </nav>
    </section>

    <!-- View 0b: App Store Product Page -->
    <section class="ios-view ios-detail" id="viewDetail" hidden aria-label="App Details">
      <div class="ios-detail-nav">
        <button type="button" class="ios-back-link" id="detailBack">‹ Search</button>
      </div>
      <div class="ios-scroll" style="padding-bottom:32px">
        <div class="ios-detail-head">
          {our_icon_el}
          <div style="min-width:0;flex:1">
            <h1>{_esc(app_name)}</h1>
            <p>{_esc(app_subtitle)}</p>
            <button type="button" class="ios-get-btn" id="detailGetBtn" data-action="get">Get</button>
          </div>
        </div>
        <div class="ios-detail-facts">
          <div class="ios-fact"><small>Category</small><strong>{_esc(app_category)}</strong></div>
          <div class="ios-fact"><small>Age</small><strong>{_esc(app_age)}</strong></div>
          <div class="ios-fact"><small>Price</small><strong>{_esc(app_price)}</strong></div>
        </div>
        <div class="ios-detail-strip">{detail_shots_html}</div>
        <div class="ios-detail-desc">{_esc(app_description)}</div>
      </div>
    </section>

    <!-- View 1: Native iOS Launch Splash Screen -->
    <section class="ios-view ios-splash" id="viewSplash" hidden aria-label="Launching app">
      {splash_icon_el}
    </section>

    <!-- View 2+: Interactive App Screens -->
    <section class="ios-view ios-app-view" id="viewApp" hidden aria-label="App">
      <div class="ios-screen-stage" id="appStage"></div>
    </section>

    <!-- Native Sheet (rival click or simulated StoreKit sheet) -->
    <div class="ios-sheet-backdrop" id="sheetBackdrop" hidden>
      <div class="ios-sheet" role="dialog" aria-modal="true">
        <h3 id="sheetTitle"></h3>
        <p id="sheetBody"></p>
        <div class="ios-sheet-actions">
          <button type="button" class="ios-sheet-btn primary" id="sheetPrimary">OK</button>
          <button type="button" class="ios-sheet-btn secondary" id="sheetCancel" hidden>Cancel</button>
        </div>
      </div>
    </div>
  </div>
</div>

<div class="outer-utility" id="outerUtility">
  <button type="button" id="restartBtn">↻ Start over</button>
</div>

<script id="arrival-config" type="application/json">{screens_payload}</script>
<script>
(function() {{
  const cfg = JSON.parse(document.getElementById("arrival-config").textContent);
  if (new URLSearchParams(location.search).get("blind") === "1") {{
    document.body.classList.add("is-blind");
  }}
  window.__coldArrivalTrace = {{
    channel: "app-store",
    trigger: cfg.query,
    events: []
  }};
  function logEvent(type, detail) {{
    window.__coldArrivalTrace.events.push(Object.assign({{ at: new Date().toISOString(), type }}, detail || {{}}));
  }}

  const viewSearch = document.getElementById("viewSearch");
  const viewDetail = document.getElementById("viewDetail");
  const viewSplash = document.getElementById("viewSplash");
  const viewApp = document.getElementById("viewApp");
  const iosStatus = document.getElementById("iosStatus");
  const appStage = document.getElementById("appStage");
  const getBtns = [document.getElementById("getBtn"), document.getElementById("detailGetBtn")];
  const sheetBackdrop = document.getElementById("sheetBackdrop");
  const sheetTitle = document.getElementById("sheetTitle");
  const sheetBody = document.getElementById("sheetBody");
  const sheetPrimary = document.getElementById("sheetPrimary");
  const sheetCancel = document.getElementById("sheetCancel");

  let installState = "get"; // get | downloading | open
  let screenHistory = [];
  let activeTimers = [];

  function clearTimers() {{
    activeTimers.forEach((id) => clearTimeout(id));
    activeTimers = [];
  }}

  function showOnly(el, hideStatus) {{
    [viewSearch, viewDetail, viewSplash, viewApp].forEach((v) => {{ v.hidden = (v !== el); }});
    iosStatus.style.display = hideStatus ? "none" : "";
  }}

  function setGetState(state) {{
    installState = state;
    getBtns.forEach((btn) => {{
      btn.classList.remove("is-open", "is-loading");
      if (state === "get") {{
        btn.textContent = "Get";
        btn.setAttribute("aria-label", "Get " + cfg.appName);
      }} else if (state === "downloading") {{
        btn.classList.add("is-loading");
        btn.setAttribute("aria-label", "Downloading " + cfg.appName);
        btn.innerHTML =
          '<span class="ios-ring"><svg viewBox="0 0 32 32">' +
          '<circle cx="16" cy="16" r="12" fill="none" stroke="rgba(142,142,147,0.35)" stroke-width="2.5"/>' +
          '<circle class="ring-prog" cx="16" cy="16" r="12" fill="none" stroke="#0a84ff" stroke-width="2.5" ' +
          'stroke-dasharray="75.4" stroke-dashoffset="75.4" stroke-linecap="round"/></svg>' +
          '<span class="ios-ring-stop"></span></span>';
        requestAnimationFrame(() => {{
          const c = btn.querySelector(".ring-prog");
          if (c) {{
            c.style.transition = "stroke-dashoffset " + Math.max(250, cfg.downloadMs - 80) + "ms linear";
            c.style.strokeDashoffset = "0";
          }}
        }});
      }} else if (state === "open") {{
        btn.classList.add("is-open");
        btn.textContent = "Open";
        btn.setAttribute("aria-label", "Open " + cfg.appName);
      }}
    }});
  }}

  let sheetConfirmTarget = null;
  function openSheet(title, body, primaryLabel, cancelLabel, confirmTo) {{
    sheetTitle.textContent = title;
    sheetBody.textContent = body;
    sheetPrimary.textContent = primaryLabel || "OK";
    sheetConfirmTarget = confirmTo || null;
    if (cancelLabel) {{
      sheetCancel.textContent = cancelLabel;
      sheetCancel.hidden = false;
    }} else {{
      sheetCancel.hidden = true;
    }}
    sheetBackdrop.hidden = false;
  }}

  sheetPrimary.addEventListener("click", () => {{
    const next = sheetConfirmTarget;
    sheetConfirmTarget = null;
    sheetBackdrop.hidden = true;
    if (next) renderAppScreen(next, true);
  }});
  sheetCancel.addEventListener("click", () => {{
    sheetConfirmTarget = null;
    sheetBackdrop.hidden = true;
  }});

  function renderAppScreen(screenId, pushHistory) {{
    const screen = cfg.screens[screenId];
    if (!screen) return;
    if (pushHistory) {{
      const existing = screenHistory.indexOf(screenId);
      if (existing >= 0) {{
        screenHistory = screenHistory.slice(0, existing + 1);
      }} else {{
        screenHistory.push(screenId);
      }}
    }}
    logEvent("screen", {{ screen: screenId, title: screen.title || screenId }});
    appStage.innerHTML = "";
    const img = document.createElement("img");
    img.className = "ios-screen-img";
    img.src = screen.image;
    img.alt = screen.title || screenId;
    appStage.appendChild(img);

    (screen.hotspots || []).forEach((hs) => {{
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "ios-hotspot";
      btn.setAttribute("aria-label", hs.label || "Tap");
      btn.style.left = hs.box[0] + "%";
      btn.style.top = hs.box[1] + "%";
      btn.style.width = hs.box[2] + "%";
      btn.style.height = hs.box[3] + "%";
      btn.addEventListener("click", () => {{
        logEvent("tap", {{ screen: screenId, label: hs.label || "" }});
        if (hs.back) {{
          screenHistory.pop();
          const prev = screenHistory[screenHistory.length - 1] || cfg.startScreen;
          renderAppScreen(prev, false);
        }} else if (hs.to) {{
          renderAppScreen(hs.to, true);
        }} else if (hs.url) {{
          location.href = hs.url;
        }} else if (hs.sheet) {{
          openSheet(hs.sheet.title, hs.sheet.body, hs.sheet.primary || "Done", hs.sheet.cancel || "", hs.sheet.confirm_to || null);
        }}
      }});
      appStage.appendChild(btn);
    }});
    showOnly(viewApp, Boolean(screen.has_status_bar !== false));
  }}

  function launchApp() {{
    logEvent("open_app");
    showOnly(viewSplash, true);
    const t = setTimeout(() => {{
      logEvent("splash_done");
      if (cfg.landingUrl) {{
        location.href = cfg.landingUrl;
      }} else {{
        screenHistory = [cfg.startScreen];
        renderAppScreen(cfg.startScreen, false);
      }}
    }}, cfg.splashMs);
    activeTimers.push(t);
  }}

  getBtns.forEach((btn) => {{
    btn.addEventListener("click", (ev) => {{
      ev.stopPropagation();
      if (installState === "get") {{
        logEvent("tap_get");
        setGetState("downloading");
        const t = setTimeout(() => {{
          logEvent("download_complete");
          setGetState("open");
        }}, cfg.downloadMs);
        activeTimers.push(t);
      }} else if (installState === "open") {{
        launchApp();
      }}
    }});
  }});

  document.querySelectorAll("[data-open-detail]").forEach((el) => {{
    el.addEventListener("click", () => {{
      logEvent("open_product_page");
      showOnly(viewDetail, false);
    }});
  }});
  document.getElementById("detailBack").addEventListener("click", () => {{
    logEvent("back_to_search");
    showOnly(viewSearch, false);
  }});

  document.querySelectorAll("[data-rival]").forEach((el) => {{
    el.addEventListener("click", (ev) => {{
      ev.stopPropagation();
      const name = el.getAttribute("data-rival") || "Another app";
      logEvent("tap_rival", {{ rival: name }});
      openSheet(name, "You tapped another App Store listing outside this app.", "Back to App Store Search");
    }});
  }});

  function restart() {{
    clearTimers();
    sheetBackdrop.hidden = true;
    screenHistory = [];
    setGetState("get");
    showOnly(viewSearch, false);
    logEvent("restart");
  }}
  document.getElementById("restartBtn").addEventListener("click", restart);
  document.getElementById("cancelSearchBtn").addEventListener("click", () => {{
    logEvent("cancel_search");
  }});

  showOnly(viewSearch, false);
}})();
</script>
</body>
</html>
"""


def _render_play_store(spec: dict[str, Any]) -> str:
    query = str(spec.get("trigger") or spec.get("query") or "").strip()
    app = spec.get("app") or {}
    app_name = str(app.get("name") or "").strip()
    if not query or not app_name:
        raise ValueError("play-store spec requires 'trigger' and app.name")
    app_dev = str(app.get("developer") or "").strip()
    app_sub = str(app.get("subtitle") or "").strip()
    app_icon = str(app.get("icon") or "").strip()
    app_shots = app.get("screenshots") or []
    landing_url = str(spec.get("landing_url") or "#").strip()
    splash_bg = str((spec.get("splash") or {}).get("bg") or "#071e18")
    rivals = spec.get("rivals_below") or []
    icon_el = (
        f'<img class="ps-icon" src="{_esc(app_icon)}" alt="">'
        if app_icon
        else f'<div class="ps-icon ps-icon-txt">{_esc(app_name[:2].upper())}</div>'
    )
    shots_html = "".join(f'<img class="ps-shot" src="{_esc(s)}" alt="">' for s in app_shots[:3])
    rivals_html = "".join(
        f'<div class="ps-rival" data-rival="{_esc(r.get("name", "App"))}">'
        f'<div class="ps-r-icon">{_esc(str(r.get("name", "A"))[:2].upper())}</div>'
        f'<div><div class="ps-r-name">{_esc(r.get("name"))}</div>'
        f'<div class="ps-r-sub">{_esc(r.get("subtitle"))}</div></div></div>'
        for r in rivals
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>{_esc(query)} — Google Play</title>
<style>
*{{box-sizing:border-box}} body{{margin:0;background:#eceae4;font-family:Roboto,-apple-system,sans-serif;display:flex;justify-content:center;padding:24px 12px}}
.frame{{width:390px;min-height:780px;background:#fff;border-radius:36px;overflow:hidden;box-shadow:0 24px 60px rgba(0,0,0,.22);position:relative;color:#1f1f1f}}
.bar{{margin:16px;padding:12px 16px;border-radius:28px;background:#f0f4f9;font-size:15px;display:flex;justify-content:space-between}}
.card{{padding:16px;border-bottom:1px solid #e3e3e3}}
.row{{display:flex;gap:14px;align-items:center}}
.ps-icon{{width:64px;height:64px;border-radius:16px;object-fit:cover;background:#0d4a49;color:#fff;display:flex;align-items:center;justify-content:center;font-weight:700}}
.name{{font-size:18px;font-weight:600}} .dev{{font-size:13px;color:#01875f;margin-top:2px}} .sub{{font-size:13px;color:#5f6368;margin-top:3px}}
.install{{margin-top:14px;width:100%;height:40px;border-radius:20px;border:0;background:#01875f;color:#fff;font-size:14px;font-weight:600;cursor:pointer}}
.shots{{display:flex;gap:10px;overflow-x:auto;margin-top:14px}}
.ps-shot{{width:130px;border-radius:10px;border:1px solid #e0e0e0}}
.ps-rival{{display:flex;gap:12px;align-items:center;padding:14px 16px;border-bottom:1px solid #efefef;cursor:pointer}}
.ps-r-icon{{width:48px;height:48px;border-radius:12px;background:#3c4043;color:#fff;display:flex;align-items:center;justify-content:center;font-weight:700}}
.ps-r-name{{font-size:15px;font-weight:500}} .ps-r-sub{{font-size:12.5px;color:#5f6368}}
.splash{{position:absolute;inset:0;background:{_esc(splash_bg)};display:flex;align-items:center;justify-content:center}}
.splash[hidden]{{display:none}}
@media(max-width:500px){{body{{padding:0;background:#fff}}.frame{{width:100vw;min-height:100dvh;border-radius:0;box-shadow:none}}}}
</style>
</head>
<body>
<div class="frame">
  <div class="bar"><span>{_esc(query)}</span><span>×</span></div>
  <div class="card">
    <div class="row">{icon_el}<div><div class="name">{_esc(app_name)}</div><div class="dev">{_esc(app_dev)}</div><div class="sub">{_esc(app_sub)}</div></div></div>
    <button type="button" class="install" id="installBtn">Install</button>
    <div class="shots">{shots_html}</div>
  </div>
  {rivals_html}
  <div class="splash" id="splash" hidden></div>
</div>
<script>
const btn = document.getElementById("installBtn");
let state = "install";
btn.addEventListener("click", () => {{
  if (state === "install") {{
    state = "installing"; btn.textContent = "Installing…";
    setTimeout(() => {{ state = "open"; btn.textContent = "Open"; }}, 800);
  }} else if (state === "open") {{
    document.getElementById("splash").hidden = false;
    setTimeout(() => {{ location.href = {json.dumps(landing_url)}; }}, 600);
  }}
}});
</script>
</body>
</html>
"""


def _render_text_invite(spec: dict[str, Any]) -> str:
    sender = str(spec.get("sender") or "Family").strip()
    messages = spec.get("messages") or [str(spec.get("trigger") or "Come join us!")]
    link = spec.get("link") or {}
    link_title = str(link.get("title") or "Open link").strip()
    link_domain = str(link.get("domain") or "").strip()
    link_href = str(link.get("href") or spec.get("landing_url") or "#").strip()
    link_img = str(link.get("image") or "").strip()
    bubbles = "".join(f'<div class="bubble">{_esc(m)}</div>' for m in messages)
    thumb = f'<img src="{_esc(link_img)}" alt="">' if link_img else ""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>Messages — {_esc(sender)}</title>
<style>
*{{box-sizing:border-box}} body{{margin:0;background:#eceae4;font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text",sans-serif;display:flex;justify-content:center;padding:24px 12px}}
.phone{{width:390px;min-height:760px;background:#fff;border-radius:42px;overflow:hidden;box-shadow:0 24px 60px rgba(0,0,0,.22);display:flex;flex-direction:column}}
.head{{padding:18px 16px 12px;text-align:center;border-bottom:1px solid #e5e5ea;background:#f9f9fb}}
.avatar{{width:42px;height:42px;border-radius:50%;background:#8e8e93;color:#fff;margin:0 auto 4px;display:flex;align-items:center;justify-content:center;font-weight:700}}
.sender{{font-size:13px;font-weight:600;color:#1c1c1e}}
.thread{{flex:1;padding:18px 14px;display:flex;flex-direction:column;gap:8px}}
.stamp{{text-align:center;font-size:11px;color:#8e8e93;margin-bottom:6px}}
.bubble{{max-width:78%;background:#e9e9eb;color:#1c1c1e;padding:10px 14px;border-radius:18px;font-size:15px;line-height:1.38}}
.preview{{display:block;max-width:78%;border-radius:18px;overflow:hidden;background:#f2f2f7;border:1px solid #e5e5ea;text-decoration:none;color:#1c1c1e}}
.preview img{{width:100%;max-height:170px;object-fit:cover;display:block}}
.pmeta{{padding:10px 12px}} .ptitle{{font-size:14px;font-weight:600;line-height:1.3}} .pdom{{font-size:12px;color:#8e8e93;margin-top:2px}}
@media(max-width:500px){{body{{padding:0;background:#fff}}.phone{{width:100vw;min-height:100dvh;border-radius:0;box-shadow:none}}}}
</style>
</head>
<body>
<div class="phone">
  <div class="head"><div class="avatar">{_esc(sender[:1].upper())}</div><div class="sender">{_esc(sender)}</div></div>
  <div class="thread">
    <div class="stamp">Today 3:55 PM</div>
    {bubbles}
    <a class="preview" href="{_esc(link_href)}">{thumb}<div class="pmeta"><div class="ptitle">{_esc(link_title)}</div><div class="pdom">{_esc(link_domain)}</div></div></a>
  </div>
</div>
</body>
</html>
"""


def _render_email_inbox(spec: dict[str, Any]) -> str:
    subject = str(spec.get("trigger") or spec.get("subject") or "").strip()
    sender = str(spec.get("sender") or "Sender").strip()
    body = str(spec.get("body") or "").strip()
    cta_label = str(spec.get("cta_label") or "Open").strip()
    cta_href = str(spec.get("landing_url") or spec.get("cta_href") or "#").strip()
    noise = spec.get("noise_emails") or [
        {"sender": "Calendar", "subject": "Upcoming event tomorrow", "time": "2:14 PM"},
        {"sender": "City Library", "subject": "Hold ready for pickup", "time": "11:08 AM"},
    ]
    noise_rows = "".join(
        f'<div class="row read"><b>{_esc(n.get("sender"))}</b><span>{_esc(n.get("subject"))}</span><small>{_esc(n.get("time", ""))}</small></div>'
        for n in noise
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>Inbox — {_esc(subject)}</title>
<style>
*{{box-sizing:border-box}} body{{margin:0;background:#f6f7f9;font-family:-apple-system,BlinkMacSystemFont,sans-serif;color:#1f1f1f;padding:24px 16px}}
.shell{{max-width:760px;margin:0 auto;background:#fff;border-radius:14px;border:1px solid #e1e3e8;overflow:hidden}}
.top{{padding:14px 20px;border-bottom:1px solid #eceef2;font-weight:700;font-size:16px}}
.row{{display:grid;grid-template-columns:160px 1fr auto;gap:12px;padding:14px 20px;border-bottom:1px solid #f0f1f4;cursor:pointer;font-size:14px}}
.row.unread{{background:#f5f8ff;font-weight:600}} .row.read{{color:#5f6368}}
.msg{{padding:24px 20px}} .msg[hidden]{{display:none}} .msg h2{{margin:0 0 8px;font-size:20px}} .msg p{{line-height:1.6;color:#333}}
.cta{{display:inline-block;margin-top:12px;padding:11px 20px;border-radius:8px;background:#1a73e8;color:#fff;text-decoration:none;font-weight:600}}
.back{{border:0;background:none;color:#1a73e8;cursor:pointer;padding:0;margin-bottom:14px;font-size:14px}}
</style>
</head>
<body>
<div class="shell">
  <div class="top">Inbox</div>
  <div id="list">
    <div class="row unread" id="ourMail"><b>{_esc(sender)}</b><span>{_esc(subject)}</span><small>Just now</small></div>
    {noise_rows}
  </div>
  <div class="msg" id="msg" hidden>
    <button type="button" class="back" id="backBtn">← Back to Inbox</button>
    <h2>{_esc(subject)}</h2>
    <p><strong>{_esc(sender)}</strong></p>
    <p>{_esc(body)}</p>
    <a class="cta" href="{_esc(cta_href)}">{_esc(cta_label)}</a>
  </div>
</div>
<script>
document.getElementById("ourMail").onclick = () => {{ document.getElementById("list").hidden = true; document.getElementById("msg").hidden = false; }};
document.getElementById("backBtn").onclick = () => {{ document.getElementById("msg").hidden = true; document.getElementById("list").hidden = false; }};
</script>
</body>
</html>
"""


def _render_desktop_download(spec: dict[str, Any]) -> str:
    app_name = str(spec.get("app_name") or spec.get("trigger") or "Desktop App").strip()
    filename = str(spec.get("filename") or f"{app_name}.dmg").strip()
    subtitle = str(spec.get("subtitle") or "macOS · Universal").strip()
    landing_url = str(spec.get("landing_url") or "#").strip()
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>Download {_esc(app_name)}</title>
<style>
*{{box-sizing:border-box}} body{{margin:0;background:#f4f2ec;font-family:-apple-system,BlinkMacSystemFont,sans-serif;color:#1a1c1e;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px}}
.card{{background:#fff;border:1px solid #ddd8cd;border-radius:18px;padding:32px;max-width:460px;width:100%;text-align:center;box-shadow:0 12px 32px rgba(0,0,0,.08)}}
h1{{margin:0 0 8px;font-size:24px}} p{{margin:0 0 22px;color:#5b6066}}
button{{padding:13px 24px;border-radius:10px;border:0;background:#12483c;color:#fff;font-size:15px;font-weight:600;cursor:pointer}}
.shelf{{margin-top:20px;padding:14px;border-radius:12px;background:#f7f7f9;border:1px solid #e1e3e8;display:flex;align-items:center;justify-content:space-between;text-align:left}}
.shelf[hidden]{{display:none}}
</style>
</head>
<body>
<div class="card">
  <h1>{_esc(app_name)}</h1>
  <p>{_esc(subtitle)}</p>
  <button type="button" id="dlBtn">Download {_esc(filename)}</button>
  <div class="shelf" id="shelf" hidden>
    <div><strong>{_esc(filename)}</strong><div style="font-size:12px;color:#5f6368">Downloaded · Ready to open</div></div>
    <button type="button" id="openBtn" style="padding:8px 14px;font-size:13px">Open</button>
  </div>
</div>
<script>
document.getElementById("dlBtn").onclick = () => {{
  const b = document.getElementById("dlBtn"); b.textContent = "Downloading…";
  setTimeout(() => {{ b.textContent = "Downloaded"; document.getElementById("shelf").hidden = false; }}, 700);
}};
document.getElementById("openBtn").onclick = () => {{ location.href = {json.dumps(landing_url)}; }};
</script>
</body>
</html>
"""


def render_threshold_html(spec: dict[str, Any]) -> str:
    channel = str(spec.get("channel") or "").strip()
    if channel == "google-search":
        rendered = _render_google_search(spec)
    elif channel == "app-store":
        rendered = _render_app_store(spec)
    elif channel == "play-store":
        rendered = _render_play_store(spec)
    elif channel == "text-invite":
        rendered = _render_text_invite(spec)
    elif channel == "email-inbox":
        rendered = _render_email_inbox(spec)
    elif channel == "desktop-download":
        rendered = _render_desktop_download(spec)
    else:
        raise ValueError(
            f"render does not yet support channel {channel!r} "
            "(supported: google-search, app-store, play-store, text-invite, email-inbox, desktop-download)"
        )
    spoilers = _check_html_spoilers(rendered)
    if spoilers:
        raise ValueError(f"rendered threshold contains spoiler text: {', '.join(spoilers)}")
    return rendered


# ---------------------------------------------------------------------------
# Index & Gallery generation (`sync`)
# ---------------------------------------------------------------------------


def render_index_md(arrivals: list[dict[str, Any]]) -> str:
    lines = [
        "<!-- Generated by `cold-arrival sync`. Edit arrivals/ and re-run `cold-arrival sync`. -->",
        "",
        "# Cold Arrival Index",
        "",
        "Clickable, spoiler-free entry journeys starting outside the product (Google Search, Apple App Store, Play Store, text invites, email, installers) shared by Derek and isolated blind evaluator agents.",
        "Run `cold-arrival show <slug>` for full details and verbatim reactions, or `cold-arrival gallery --open` for the visual showcase.",
        "",
        "## The seven channels",
        "",
        "| Channel | Threshold sequence |",
        "| --- | --- |",
    ]
    for cid, meta in CHANNELS.items():
        lines.append(f"| `{cid}` ({meta['name']}) | {meta['sequence']} |")
    lines.extend(
        [
            "",
            "## Documented results",
            "",
            "| Arrival | Channel | Project | Catches | Live walkthrough |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for arr in arrivals:
        url = resolve_entry_url(arr)
        url_cell = f"[Walk it yourself]({url})" if url else "(no URL)"
        catches = len(arr.get("catches") or [])
        lines.append(
            f"| `{arr['slug']}` — {arr['title']} | `{arr['channel']}` | `{arr['project']}` | {catches} | {url_cell} |"
        )

    for arr in arrivals:
        ch_meta = CHANNELS.get(arr["channel"], {"name": arr["channel"]})
        url = resolve_entry_url(arr)
        lines.extend(
            [
                "",
                f"## `{arr['slug']}` — {arr['title']}",
                "",
                f"- **Date / Channel / Project:** {arr['date']} · `{arr['channel']}` ({ch_meta['name']}) · `{arr['project']}`",
                f"- **Trigger:** `{arr['trigger']}`",
                f"- **Live walkthrough:** {url}",
                f"- **Summary:** {arr['summary']}",
            ]
        )
        steps = arr.get("steps") or []
        if steps:
            step_str = " → ".join(s["label"] for s in steps)
            lines.append(f"- **Path:** {step_str}")
        catches = arr.get("catches") or []
        if catches:
            lines.append("")
            lines.append("**What walking it cold caught:**")
            for c in catches:
                lines.append(f"- **{c['name']}** — {c['fix']}")
        lessons = arr.get("lessons") or []
        if lessons:
            lines.append("")
            lines.append("**Reusable lessons:**")
            for lesson in lessons:
                lines.append(f"- {lesson}")
        lines.extend(
            [
                "",
                f"Inspect full record: `cold-arrival show {arr['slug']}`  ",
                f"Run isolated blind eval: `cold-arrival eval {arr['slug']} --runner codex`",
            ]
        )
    lines.append("")
    return "\n".join(lines)


def _img_src_for_gallery(root: Path, arr_dir: Path, rel_img: str) -> str:
    p = (arr_dir / rel_img).resolve()
    try:
        return p.relative_to(root.resolve()).as_posix()
    except ValueError:
        return p.as_posix()


def render_gallery_html(root: Path, arrivals: list[dict[str, Any]]) -> str:
    channel_cards = []
    used_channels = {a["channel"] for a in arrivals}
    for cid, meta in CHANNELS.items():
        badge = '<span class="ch-tag live">Exemplar live</span>' if cid in used_channels else '<span class="ch-tag">Ready</span>'
        channel_cards.append(
            f'<div class="ch-card">'
            f'<div class="ch-top"><code>{_esc(cid)}</code>{badge}</div>'
            f'<h3>{_esc(meta["name"])}</h3>'
            f'<p>{_esc(meta["sequence"])}</p></div>'
        )

    arrival_sections = []
    for arr in arrivals:
        ch_meta = CHANNELS.get(arr["channel"], {"name": arr["channel"]})
        live_url = resolve_entry_url(arr)
        steps = arr.get("steps") or []
        strip_items = []
        for idx, step in enumerate(steps, 1):
            img_rel = step.get("image")
            img_html = ""
            if img_rel:
                src = _img_src_for_gallery(root, arr["_dir"], img_rel)
                img_html = f'<div class="step-frame"><img src="{_esc(src)}" alt="{_esc(step["label"])}"></div>'
            else:
                img_html = f'<div class="step-frame step-placeholder"><span>{_esc(step.get("note") or step["label"])}</span></div>'
            strip_items.append(
                f'<figure class="step-card">'
                f'{img_html}'
                f'<figcaption><span class="step-num">0{idx}</span>'
                f'<strong>{_esc(step["label"])}</strong>'
                f'<small>{_esc(step.get("note") or "")}</small></figcaption></figure>'
            )

        catches_html = []
        for c in arr.get("catches") or []:
            excerpt = c.get("excerpt")
            quote_html = f'<blockquote>“{_esc(excerpt)}”</blockquote>' if excerpt else ""
            catches_html.append(
                f'<div class="catch-item">'
                f'<div class="catch-head"><span class="catch-pill">{_esc(c.get("id", "catch"))}</span>'
                f'<strong>{_esc(c["name"])}</strong></div>'
                f'{quote_html}'
                f'<p><strong>What broke:</strong> {_esc(c["symptom"])}</p>'
                f'<p><strong>What changed:</strong> {_esc(c["fix"])}</p></div>'
            )

        lessons_html = "".join(f"<li>{_esc(item)}</li>" for item in (arr.get("lessons") or []))
        walk_btn = (
            f'<a class="walk-btn" href="{_esc(live_url)}" target="_blank" rel="noopener">Walk it yourself ↗</a>'
            if live_url
            else ""
        )
        arrival_sections.append(
            f'<article class="arrival-card" id="{_esc(arr["slug"])}">'
            f'<div class="arrival-head"><div>'
            f'<div class="meta-row"><span class="meta-pill">{_esc(ch_meta["name"])}</span>'
            f'<span class="meta-pill subtle">{_esc(arr["project"])}</span>'
            f'<span class="meta-pill subtle">{_esc(arr["date"])}</span></div>'
            f'<h2>{_esc(arr["title"])}</h2>'
            f'<p class="trigger-line">External trigger: <code>{_esc(arr["trigger"])}</code></p>'
            f'<p class="summary">{_esc(arr["summary"])}</p>'
            f'</div><div class="head-cta">{walk_btn}</div></div>'
            f'<div class="filmstrip">{"".join(strip_items)}</div>'
            f'<div class="evidence-grid">'
            f'<div class="evidence-col"><h3>What walking it cold caught</h3>{"".join(catches_html)}</div>'
            f'<div class="evidence-col"><h3>What held true</h3><ul class="lesson-list">{lessons_html}</ul>'
            f'<div class="cmd-box"><small>Re-run isolated blind eval</small>'
            f'<code>cold-arrival eval {_esc(arr["slug"])} --runner codex</code></div></div>'
            f"</div></article>"
        )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" href="data:,">
<title>Cold Arrival — Canonical External-Threshold Evaluations</title>
<style>
*, *::before, *::after {{ box-sizing: border-box; }}
:root {{
  --bg: #f6f3ec;
  --surface: #fbf9f4;
  --ink: #14181a;
  --muted: #4b555a;
  --line: #ddd6c8;
  --forest: #12483c;
  --forest-soft: #e6f0ec;
  --rust: #b84220;
  --rust-soft: #faeae4;
}}
body {{
  margin: 0; background: var(--bg); color: var(--ink);
  font: 15px/1.55 -apple-system, BlinkMacSystemFont, "SF Pro Text", "Helvetica Neue", sans-serif;
  -webkit-font-smoothing: antialiased;
}}
header {{
  background: #103730; color: #fbf8f0; padding: 36px 28px 32px;
  border-bottom: 1px solid rgba(255,255,255,0.12);
}}
.wrap {{ max-width: 1240px; margin: 0 auto; }}
.eyebrow {{
  font-size: 12px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase;
  color: #a9cfc3; margin-bottom: 8px;
}}
header h1 {{ margin: 0 0 10px; font-size: clamp(26px, 3.6vw, 38px); line-height: 1.15; letter-spacing: -0.02em; }}
header p {{ margin: 0; max-width: 78ch; color: #d5e6df; font-size: 15.5px; }}
.dual-bar {{
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; margin-top: 22px;
}}
.dual-pill {{
  background: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.16);
  border-radius: 12px; padding: 14px 16px;
}}
.dual-pill strong {{ display: block; font-size: 14px; color: #fff; margin-bottom: 3px; }}
.dual-pill span {{ font-size: 13.5px; color: #cde1da; }}
main {{ padding: 32px 28px 72px; }}
section.sec {{ margin-bottom: 44px; }}
.sec-title {{ font-size: 20px; font-weight: 800; margin: 0 0 6px; letter-spacing: -0.015em; }}
.sec-sub {{ margin: 0 0 18px; color: var(--muted); font-size: 14.5px; }}
.ch-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 14px; }}
.ch-card {{
  background: var(--surface); border: 1px solid var(--line); border-radius: 14px; padding: 16px;
}}
.ch-top {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 8px; }}
.ch-top code {{ font-size: 12px; background: #ede8dc; padding: 2px 7px; border-radius: 6px; color: #243033; }}
.ch-tag {{ font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 999px; background: #ebe6db; color: #545c60; }}
.ch-tag.live {{ background: var(--forest-soft); color: var(--forest); }}
.ch-card h3 {{ margin: 0 0 6px; font-size: 15.5px; }}
.ch-card p {{ margin: 0; font-size: 13px; color: var(--muted); line-height: 1.45; }}
.arrival-card {{
  background: var(--surface); border: 1px solid var(--line); border-radius: 18px;
  padding: 24px; margin-bottom: 28px; box-shadow: 0 4px 18px rgba(20,24,26,0.04);
}}
.arrival-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 20px; flex-wrap: wrap; }}
.meta-row {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }}
.meta-pill {{
  font-size: 12px; font-weight: 700; padding: 3px 10px; border-radius: 999px;
  background: var(--forest-soft); color: var(--forest);
}}
.meta-pill.subtle {{ background: #ece7dc; color: #434c50; font-weight: 600; }}
.arrival-card h2 {{ margin: 0 0 6px; font-size: 22px; letter-spacing: -0.015em; }}
.trigger-line {{ margin: 0 0 8px; font-size: 13.5px; color: var(--muted); }}
.trigger-line code {{ background: #ede8dc; padding: 2px 8px; border-radius: 6px; color: var(--ink); font-weight: 600; }}
.summary {{ margin: 0; max-width: 72ch; color: #2a3337; }}
.walk-btn {{
  display: inline-flex; align-items: center; gap: 6px; background: var(--forest); color: #fff;
  text-decoration: none; font-weight: 700; font-size: 14px; padding: 11px 18px; border-radius: 10px;
  white-space: nowrap;
}}
.walk-btn:hover {{ background: #0d362d; }}
.filmstrip {{
  display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 16px;
  margin: 22px 0 24px;
}}
.step-card {{
  margin: 0; background: #f1ede4; border: 1px solid var(--line); border-radius: 14px;
  padding: 12px; display: flex; flex-direction: column; gap: 10px;
}}
.step-frame {{
  border-radius: 10px; overflow: hidden; background: #14181a; aspect-ratio: 9 / 17.5;
  max-height: 410px; margin: 0 auto; width: 100%;
  display: flex; align-items: center; justify-content: center;
}}
.step-frame img {{ width: 100%; height: 100%; object-fit: cover; object-position: top center; display: block; }}
.step-placeholder {{ padding: 16px; color: #dce8e3; font-size: 13px; text-align: center; background: #0c3128; }}
.step-card figcaption {{ display: flex; flex-direction: column; gap: 2px; }}
.step-num {{ font-size: 11px; font-weight: 800; color: var(--rust); letter-spacing: 0.06em; }}
.step-card figcaption strong {{ font-size: 14px; }}
.step-card figcaption small {{ font-size: 12.5px; color: var(--muted); line-height: 1.4; }}
.evidence-grid {{ display: grid; grid-template-columns: 1.35fr 1fr; gap: 22px; padding-top: 18px; border-top: 1px solid var(--line); }}
.evidence-col h3 {{ margin: 0 0 12px; font-size: 15.5px; }}
.catch-item {{
  background: #fff; border: 1px solid var(--line); border-radius: 12px; padding: 14px 16px; margin-bottom: 12px;
}}
.catch-head {{ display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }}
.catch-pill {{
  font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 6px;
  background: var(--rust-soft); color: var(--rust);
}}
.catch-item blockquote {{
  margin: 0 0 10px; padding: 8px 12px; border-left: 3px solid var(--rust);
  background: #faf6f1; font-size: 13.5px; color: #2b241f; font-style: italic;
}}
.catch-item p {{ margin: 4px 0; font-size: 13.5px; color: #2c353a; }}
.lesson-list {{ margin: 0 0 16px; padding-left: 18px; display: flex; flex-direction: column; gap: 8px; font-size: 14px; }}
.cmd-box {{
  background: #f1ede4; border: 1px solid var(--line); border-radius: 10px; padding: 12px 14px;
}}
.cmd-box small {{ display: block; font-size: 11.5px; color: var(--muted); margin-bottom: 4px; }}
.cmd-box code {{ font-size: 12.5px; word-break: break-all; }}
@media (max-width: 860px) {{
  .dual-bar, .evidence-grid {{ grid-template-columns: 1fr; }}
  header, main {{ padding-left: 16px; padding-right: 16px; }}
}}
</style>
</head>
<body>
<header>
  <div class="wrap">
    <div class="eyebrow">Harness Craft Studio · Cold Arrival</div>
    <h1>Start outside the door. Click straight in.</h1>
    <p>A <strong>Cold Arrival</strong> is a clickable, spoiler-free, offline-first entry journey starting on the real external surface where a person begins — among real rivals and ordinary noise — crossing every real transition into the live product.</p>
    <div class="dual-bar">
      <div class="dual-pill">
        <strong>For Derek (Human walkthrough)</strong>
        <span>Open one <code>localhost:4777</code> URL in Chrome and experience the search, ad, App Store <em>Get → Open → Splash</em>, or text invite first-hand.</span>
      </div>
      <div class="dual-pill">
        <strong>For Blind Evaluator Agents</strong>
        <span>Walk the exact same zero-spoiler artifact with a structurally bare <code>&#123;channel, trigger, url, device&#125;</code> brief — zero invented story or builder checklist.</span>
      </div>
    </div>
  </div>
</header>
<main>
  <div class="wrap">
    <section class="sec">
      <h2 class="sec-title">Documented Good Results</h2>
      <p class="sec-sub">Real Cold Arrivals that exposed real first-sight failures — each paired with a live clickable walkthrough.</p>
      {"".join(arrival_sections)}
    </section>

    <section class="sec">
      <h2 class="sec-title">The Seven Arrival Channels</h2>
      <p class="sec-sub">One shared craft standard across web search, app stores, invites, email, installers, and QR scans.</p>
      <div class="ch-grid">{"".join(channel_cards)}</div>
    </section>
  </div>
</main>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Validation (`validate`)
# ---------------------------------------------------------------------------


def validate_all(root: Path) -> list[str]:
    errors: list[str] = []
    arrivals = discover_arrivals(root)
    if not arrivals:
        errors.append("no canonical arrivals found under arrivals/")
        return errors

    for arr in arrivals:
        slug = str(arr.get("slug") or "")
        folder: Path = arr["_dir"]
        if not SLUG_RE.fullmatch(slug) or slug != folder.name:
            errors.append(f"{folder.name}: slug '{slug}' must match folder name and ^[a-z0-9][a-z0-9-]*$")
        if arr.get("public_safe") is not True:
            errors.append(f"{slug}: public_safe must be true (harness is public)")
        if arr.get("channel") not in CHANNELS:
            errors.append(f"{slug}: unknown channel {arr.get('channel')!r}")
        for req in ("title", "date", "project", "trigger", "summary"):
            if not str(arr.get(req) or "").strip():
                errors.append(f"{slug}: missing required field '{req}'")
        resolved_url = resolve_entry_url(arr)
        brief_url = resolved_url if resolved_url.startswith(("http://", "https://")) else "http://localhost:4777/dev/example"
        try:
            build_bare_brief(
                {
                    "channel": arr.get("channel"),
                    "trigger": arr.get("trigger"),
                    "url": brief_url,
                    "device": arr.get("device", "phone"),
                }
            )
        except ValueError as exc:
            errors.append(f"{slug}: bare brief check failed ({exc})")

        entry_path = str(arr.get("entry_path") or "").strip()
        if entry_path:
            resolved = resolve_entry_path(entry_path, folder)
            if resolved is None or not resolved.is_file():
                errors.append(f"{slug}: entry_path does not exist ({entry_path})")
            elif resolved.suffix.lower() in (".html", ".htm"):
                spoilers = _check_html_spoilers(resolved.read_text(encoding="utf-8", errors="replace"))
                if spoilers:
                    errors.append(f"{slug}: entry HTML contains spoiler text: {', '.join(spoilers)}")

        steps = arr.get("steps")
        if not isinstance(steps, list) or len(steps) < 2:
            errors.append(f"{slug}: steps must list at least 2 arrival stages")
        else:
            for i, step in enumerate(steps):
                if not isinstance(step, dict) or not str(step.get("label") or "").strip():
                    errors.append(f"{slug}: steps[{i}] missing label")
                    continue
                img = step.get("image")
                if img:
                    img_p = folder / str(img)
                    if not img_p.is_file():
                        errors.append(f"{slug}: steps[{i}] image not found ({img})")

        verbatim_all = combined_verbatim_quotes(arr)
        catches = arr.get("catches") or []
        if not isinstance(catches, list) or not catches:
            errors.append(f"{slug}: catches must contain at least one documented catch or proof finding")
        else:
            for c in catches:
                for field in ("id", "name", "symptom", "fix"):
                    if not str(c.get(field) or "").strip():
                        errors.append(f"{slug}: catch missing '{field}'")
                ex = c.get("excerpt")
                if ex:
                    if ex not in verbatim_all:
                        errors.append(f"{slug}: catch '{c.get('id')}' excerpt is not a verbatim substring of verbatim_reactions")

    expected_index = render_index_md(arrivals)
    idx_p = index_path(root)
    if not idx_p.is_file() or idx_p.read_text(encoding="utf-8") != expected_index:
        errors.append("references/index.md is out of date — run `cold-arrival sync`")

    expected_gallery = render_gallery_html(root, arrivals)
    gal_p = gallery_path(root)
    if not gal_p.is_file() or gal_p.read_text(encoding="utf-8") != expected_gallery:
        errors.append("gallery.html is out of date — run `cold-arrival sync`")

    return errors


# ---------------------------------------------------------------------------
# Isolated blind evaluator (`eval`)
# ---------------------------------------------------------------------------


def run_eval(
    root: Path,
    slug: str,
    runner: str,
    model: str | None = None,
    effort: str = "high",
) -> Path:
    arr = find_arrival(root, slug)
    resolved_url = resolve_entry_url(arr)
    brief = build_bare_brief(
        {
            "channel": arr["channel"],
            "trigger": arr["trigger"],
            "url": resolved_url if resolved_url.startswith(("http://", "https://")) else "http://localhost:4777/dev/example",
            "device": arr.get("device", "phone"),
        }
    )
    prompt = render_bare_prompt(brief, staged_screenshots=True)

    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = root / ".local" / "evals" / f"{stamp}-{slug}-{runner}"
    sandbox_dir = out_dir / "sandbox"
    sandbox_dir.mkdir(parents=True, exist_ok=True)

    staged_images: list[Path] = []
    for idx, step in enumerate(arr.get("steps") or [], 1):
        img = step.get("image")
        if img:
            src = arr["_dir"] / str(img)
            if src.is_file():
                dst = sandbox_dir / f"step-{idx:02d}{src.suffix.lower()}"
                shutil.copy2(src, dst)
                staged_images.append(dst)

    packet = {
        "brief": brief,
        "staged_images": [p.name for p in staged_images],
    }
    (out_dir / "packet.json").write_text(json.dumps(packet, indent=2) + "\n", encoding="utf-8")
    (out_dir / "prompt.txt").write_text(prompt, encoding="utf-8")

    if runner == "dry-run":
        reply = "(dry-run — no model invoked; inspect packet.json and prompt.txt)"
    else:
        blind_bin = shutil.which("blind-run")
        if not blind_bin:
            candidate = Path(__file__).resolve().parents[2] / "tools" / "blind-run" / "blind-run"
            if candidate.is_file():
                blind_bin = str(candidate)
        if not blind_bin:
            raise RuntimeError("blind-run CLI not found on PATH")
        cmd = [
            blind_bin,
            "--runner",
            runner,
            "--sandbox",
            str(sandbox_dir),
            "--prompt-file",
            str(out_dir / "prompt.txt"),
            "--out",
            str(out_dir / "reply.md"),
            "--effort",
            effort,
        ]
        if model:
            cmd.extend(["--model", model])
        for img_p in staged_images:
            cmd.extend(["--image", str(img_p)])
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"blind-run failed (exit {proc.returncode}): {proc.stderr.strip()}")
        reply = (out_dir / "reply.md").read_text(encoding="utf-8")

    (out_dir / "reply.md").write_text(reply, encoding="utf-8")

    # Side-by-side HTML review sheet
    imgs_html = []
    for p in staged_images:
        mime = mimetypes.guess_type(p.name)[0] or "image/png"
        b64 = base64.b64encode(p.read_bytes()).decode("ascii")
        imgs_html.append(f'<figure><img src="data:{mime};base64,{b64}" alt="{_esc(p.name)}"><figcaption>{_esc(p.name)}</figcaption></figure>')
    catches_md = "\n".join(
        f"- **{c['name']}** — {c['symptom']}" for c in (arr.get("catches") or [])
    )
    eval_html = f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><link rel="icon" href="data:,"><title>Cold Arrival Eval — {_esc(slug)}</title>
<style>
body{{margin:0;background:#f6f3ec;color:#14181a;font:14.5px/1.55 -apple-system,sans-serif;padding:24px}}
.wrap{{max-width:1180px;margin:0 auto}}
.strip{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px;margin:18px 0}}
figure{{margin:0;background:#fff;border:1px solid #ddd6c8;border-radius:12px;padding:10px}}
img{{width:100%;height:300px;object-fit:contain;background:#14181a;border-radius:8px;display:block}}
figcaption{{margin-top:6px;font-size:12px;color:#555}}
.cols{{display:grid;grid-template-columns:1.2fr 1fr;gap:18px}}
.panel{{background:#fff;border:1px solid #ddd6c8;border-radius:12px;padding:18px}}
pre{{white-space:pre-wrap;font:13.5px/1.55 -apple-system,sans-serif;margin:0}}
@media(max-width:800px){{.cols{{grid-template-columns:1fr}}}}
</style>
<div class="wrap">
<h1>Cold Arrival Blind Eval · {_esc(arr["title"])} ({_esc(runner)})</h1>
<p>Trigger: <code>{_esc(brief["trigger"])}</code> · Channel: <code>{_esc(brief["channel"])}</code> · Device: <code>{_esc(brief["device"])}</code></p>
<div class="strip">{"".join(imgs_html)}</div>
<div class="cols">
  <div class="panel"><h2>Blind Evaluator Reaction</h2><pre>{_esc(reply)}</pre></div>
  <div class="panel"><h2>Canonical Recorded Catches</h2><pre>{_esc(catches_md)}</pre></div>
</div>
</div>
</html>
"""
    (out_dir / "eval.html").write_text(eval_html, encoding="utf-8")
    return out_dir


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def cmd_list(args: argparse.Namespace) -> int:
    root = default_module_root()
    arrivals = discover_arrivals(root)
    if not arrivals:
        print("No canonical arrivals recorded yet.")
        return 0
    for arr in arrivals:
        url = resolve_entry_url(arr)
        catches = len(arr.get("catches") or [])
        print(f"{arr['slug']}  [{arr['channel']}]  {arr['project']}  ({catches} catches)")
        print(f"  {arr['title']}")
        if url:
            print(f"  {url}")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    root = default_module_root()
    try:
        arr = find_arrival(root, args.slug)
    except KeyError as exc:
        print(f"cold-arrival: {exc}", file=sys.stderr)
        return 1
    print(f"# {arr['title']} ({arr['slug']})")
    print(f"Channel: {arr['channel']} ({CHANNELS.get(arr['channel'], {}).get('name', arr['channel'])})")
    print(f"Project: {arr['project']} · Date: {arr['date']} · Device: {arr.get('device', 'phone')}")
    print(f"Trigger: {arr['trigger']}")
    print(f"Live URL: {resolve_entry_url(arr)}")
    print(f"\n{arr['summary']}\n")
    print("Steps:")
    for i, s in enumerate(arr.get("steps") or [], 1):
        img = f"  [{arr['_dir'] / s['image']}]" if s.get("image") else ""
        print(f"  {i}. {s['label']} — {s.get('note', '')}{img}")
    if arr.get("verbatim_reactions"):
        print("\nVerbatim reactions:")
        for r in arr["verbatim_reactions"]:
            print(f"  {r.get('speaker', 'Derek')}: {r.get('text', '')}\n")
    print("Catches:")
    for c in arr.get("catches") or []:
        print(f"  - [{c['id']}] {c['name']}")
        print(f"    Symptom: {c['symptom']}")
        print(f"    Fix: {c['fix']}")
    if arr.get("lessons"):
        print("\nLessons:")
        for lesson in arr["lessons"]:
            print(f"  - {lesson}")
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    spec_path = Path(args.spec).expanduser().resolve()
    if not spec_path.is_file():
        print(f"cold-arrival: spec not found: {spec_path}", file=sys.stderr)
        return 1
    try:
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        rendered = render_threshold_html(spec)
    except Exception as exc:
        print(f"cold-arrival: render failed: {exc}", file=sys.stderr)
        return 1
    out_path = Path(args.output).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(rendered, encoding="utf-8")
    print(to_local_url(out_path))
    return 0


def cmd_brief(args: argparse.Namespace) -> int:
    root = default_module_root()
    if args.slug:
        try:
            arr = find_arrival(root, args.slug)
        except KeyError as exc:
            print(f"cold-arrival: {exc}", file=sys.stderr)
            return 1
        payload = {
            "channel": arr["channel"],
            "trigger": arr["trigger"],
            "url": args.url or resolve_entry_url(arr),
            "device": args.device or arr.get("device", "phone"),
        }
    else:
        payload = {
            "channel": args.channel,
            "trigger": args.trigger,
            "url": args.url,
            "device": args.device or "phone",
        }
    try:
        brief = build_bare_brief(payload)
    except ValueError as exc:
        print(f"cold-arrival: {exc}", file=sys.stderr)
        return 1
    out_text = render_bare_prompt(brief) if args.prompt else (json.dumps(brief, indent=2) + "\n")
    if args.out:
        out_p = Path(args.out).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(out_text, encoding="utf-8")
    else:
        sys.stdout.write(out_text)
    return 0


def cmd_eval(args: argparse.Namespace) -> int:
    root = default_module_root()
    try:
        out_dir = run_eval(root, args.slug, args.runner, model=args.model, effort=args.effort)
    except Exception as exc:
        print(f"cold-arrival: eval failed: {exc}", file=sys.stderr)
        return 1
    print(f"Eval dir:  {out_dir}")
    print(f"Report:    {to_local_url(out_dir / 'eval.html')}")
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    root = default_module_root()
    arrivals = discover_arrivals(root)
    idx_p = index_path(root)
    idx_p.parent.mkdir(parents=True, exist_ok=True)
    idx_p.write_text(render_index_md(arrivals), encoding="utf-8")
    gal_p = gallery_path(root)
    gal_p.write_text(render_gallery_html(root, arrivals), encoding="utf-8")
    print(f"Synced {len(arrivals)} arrival(s) -> {idx_p.name}, {gal_p.name}")
    return 0


def cmd_gallery(args: argparse.Namespace) -> int:
    root = default_module_root()
    cmd_sync(args)
    gal_p = gallery_path(root)
    url = to_local_url(gal_p)
    print(url)
    if args.open and shutil.which("local-url"):
        subprocess.run(["local-url", "--open", str(gal_p)], check=False)
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    root = default_module_root()
    errors = validate_all(root)
    if errors:
        for err in errors:
            print(f"FAIL: {err}", file=sys.stderr)
        return 2
    arrivals = discover_arrivals(root)
    print(f"OK: {len(arrivals)} canonical Cold Arrival(s) validated.")
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    root = default_module_root()
    slug = args.slug.strip()
    if not SLUG_RE.fullmatch(slug):
        print(f"cold-arrival: invalid slug '{slug}' (use lowercase kebab-case)", file=sys.stderr)
        return 1
    if args.channel not in CHANNELS:
        print(f"cold-arrival: unknown channel '{args.channel}'", file=sys.stderr)
        return 1
    folder = arrivals_dir(root) / slug
    if folder.exists():
        print(f"cold-arrival: arrival '{slug}' already exists", file=sys.stderr)
        return 1
    folder.mkdir(parents=True)
    meta = {
        "slug": slug,
        "title": args.title,
        "date": dt.date.today().isoformat(),
        "channel": args.channel,
        "project": args.project,
        "device": args.device,
        "trigger": args.trigger,
        "entry_path": args.entry_path or "",
        "public_safe": True,
        "summary": args.summary or "Documented Cold Arrival exemplar.",
        "steps": [
            {"label": "External threshold", "note": "Starting outside the product."},
            {"label": "First screen", "note": "Landing inside the product."},
        ],
        "verbatim_reactions": [],
        "catches": [
            {
                "id": "initial-finding",
                "name": "Describe what walking it cold caught",
                "symptom": "What broke or confused the arriving user.",
                "fix": "Structural fix made in response.",
            }
        ],
        "lessons": [],
    }
    (folder / "arrival.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"Scaffolded {folder / 'arrival.json'}")
    return 0


def cmd_publish(args: argparse.Namespace) -> int:
    site_repo = Path(args.site_repo).expanduser().resolve()
    builder = site_repo / "arrivals" / "build.py"
    if not builder.is_file():
        print(f"cold-arrival: builder not found at {builder}", file=sys.stderr)
        return 1
    cmd = [sys.executable, str(builder), "--dev-root", str(Path(args.dev_root).expanduser().resolve())]
    if args.github:
        cmd.append("--github")
    if args.check:
        cmd.append("--check")
    proc = subprocess.run(cmd, check=False)
    if proc.returncode != 0:
        return proc.returncode
    if args.check:
        return 0
    if args.push:
        status = subprocess.run(
            ["git", "-C", str(site_repo), "status", "--porcelain", "site/arrivals/"],
            capture_output=True,
            text=True,
            check=False,
        )
        if not status.stdout.strip():
            print("derekbreden.com/site/arrivals/ already up to date (nothing to push).")
            return 0
        subprocess.run(["git", "-C", str(site_repo), "pull", "--rebase", "--autostash"], check=True)
        subprocess.run(["git", "-C", str(site_repo), "add", "site/arrivals/"], check=True)
        subprocess.run(
            [
                "git",
                "-C",
                str(site_repo),
                "commit",
                "-m",
                "arrivals: publish confirmed active Cold Arrival bundles [skip ci]",
                "--",
                "site/arrivals/",
            ],
            check=True,
        )
        subprocess.run(["git", "-C", str(site_repo), "push", "origin", "main"], check=True)
        print("Pushed -> https://derekbreden.com/arrivals/")
    else:
        print(f"Local preview: {to_local_url(site_repo / 'site' / 'arrivals' / 'index.html')}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cold-arrival",
        description="Build, walk, evaluate, and canonicalize Cold Arrivals across web search, app stores, invites, email, and installers.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="List documented Cold Arrivals").set_defaults(func=cmd_list)

    p_show = sub.add_parser("show", help="Show one documented Cold Arrival")
    p_show.add_argument("slug")
    p_show.set_defaults(func=cmd_show)

    p_render = sub.add_parser("render", help="Render an offline spoiler-free clickable threshold HTML from JSON spec")
    p_render.add_argument("spec", help="Path to threshold spec JSON")
    p_render.add_argument("-o", "--output", required=True, help="Output HTML path")
    p_render.set_defaults(func=cmd_render)

    p_brief = sub.add_parser("brief", help="Generate a structurally bare blind-evaluator brief (zero story leakage)")
    p_brief.add_argument("slug", nargs="?", default=None)
    p_brief.add_argument("--channel", choices=sorted(CHANNELS))
    p_brief.add_argument("--trigger")
    p_brief.add_argument("--url")
    p_brief.add_argument("--device", choices=("phone", "desktop"), default=None)
    p_brief.add_argument("--prompt", action="store_true", help="Emit neutral evaluator prompt instead of JSON")
    p_brief.add_argument("--out", default=None)
    p_brief.set_defaults(func=cmd_brief)

    p_eval = sub.add_parser("eval", help="Run an isolated cold sequence evaluator via blind-run")
    p_eval.add_argument("slug")
    p_eval.add_argument("--runner", choices=("dry-run", "codex", "claude", "agy"), default="dry-run")
    p_eval.add_argument("--model", default=None)
    p_eval.add_argument("--effort", default="high")
    p_eval.set_defaults(func=cmd_eval)

    p_add = sub.add_parser("add", help="Scaffold a new canonical Cold Arrival record")
    p_add.add_argument("slug")
    p_add.add_argument("--channel", required=True, choices=sorted(CHANNELS))
    p_add.add_argument("--project", required=True)
    p_add.add_argument("--title", required=True)
    p_add.add_argument("--trigger", required=True)
    p_add.add_argument("--device", choices=("phone", "desktop"), default="phone")
    p_add.add_argument("--entry-path", default="")
    p_add.add_argument("--summary", default="")
    p_add.set_defaults(func=cmd_add)

    sub.add_parser("sync", help="Regenerate references/index.md and gallery.html").set_defaults(func=cmd_sync)

    p_gal = sub.add_parser("gallery", help="Sync and print live local-url for gallery.html")
    p_gal.add_argument("--open", action="store_true")
    p_gal.set_defaults(func=cmd_gallery)

    sub.add_parser("validate", help="Validate schema, verbatim quotes, spoiler hygiene, and synced files").set_defaults(
        func=cmd_validate
    )

    p_pub = sub.add_parser(
        "publish",
        help="Confirm active Cold Arrivals across repos and publish static bundles to derekbreden.com/arrivals/",
    )
    p_pub.add_argument(
        "--site-repo",
        default=str(Path.home() / "Developer" / "derekbreden.com"),
        help="Path to derekbreden.com checkout (default: ~/Developer/derekbreden.com)",
    )
    p_pub.add_argument(
        "--dev-root",
        default=str(Path.home() / "Developer"),
        help="Root directory of sibling checkouts (default: ~/Developer)",
    )
    p_pub.add_argument("--github", action="store_true", help="Discover active arrivals from public GitHub repos")
    p_pub.add_argument("--check", action="store_true", help="Exit 2 if published site/arrivals/ drifted from repos")
    p_pub.add_argument("--push", action="store_true", help="Commit and push updated site/arrivals/ to derekbreden.com main")
    p_pub.set_defaults(func=cmd_publish)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
