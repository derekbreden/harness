"""Derek's canonical Golden Critiques library and blind UI critic calibration bench.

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

IDIOMS_BASE_URL = "https://derekbreden.com/idioms/"
DEFAULT_IDIOMS_JSON = Path.home() / "Developer" / "derekbreden.com" / "site" / "idioms" / "glossary.json"
IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def default_module_root() -> Path:
    env = os.environ.get("GOLDEN_CRITIQUES_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    return Path(__file__).resolve().parent


def specimens_dir(root: Path) -> Path:
    return root / "specimens"


def index_path(root: Path) -> Path:
    return root / "references" / "index.md"


def gallery_path(root: Path) -> Path:
    return root / "gallery.html"


def load_idiom_catalog(idioms_json: Path | None) -> dict[str, dict[str, Any]]:
    if idioms_json is None or not idioms_json.is_file():
        return {}
    try:
        data = json.loads(idioms_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    entries = data.get("entries", [])
    return {
        e["slug"]: e
        for e in entries
        if isinstance(e, dict) and isinstance(e.get("slug"), str)
    }


def load_specimen(folder: Path) -> dict[str, Any]:
    meta_path = folder / "specimen.json"
    if not meta_path.is_file():
        raise ValueError(f"{folder.name}: missing specimen.json")
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{folder.name}: invalid JSON in specimen.json ({exc})") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{folder.name}: specimen.json must contain a JSON object")
    data = dict(data)
    data["_dir"] = folder
    data["_meta_path"] = meta_path
    screen_rel = data.get("screen", "")
    data["_screen_path"] = (folder / screen_rel) if isinstance(screen_rel, str) and screen_rel else None
    return data


def discover_specimens(root: Path) -> list[dict[str, Any]]:
    sdir = specimens_dir(root)
    if not sdir.is_dir():
        return []
    found: list[dict[str, Any]] = []
    for entry in sorted(sdir.iterdir()):
        if entry.is_dir() and not entry.name.startswith("."):
            found.append(load_specimen(entry))
    found.sort(key=lambda s: (str(s.get("date", "")), str(s.get("slug", ""))), reverse=True)
    return found


def find_specimen(root: Path, slug: str) -> dict[str, Any]:
    folder = specimens_dir(root) / slug
    if not folder.is_dir():
        available = [s["slug"] for s in discover_specimens(root)]
        raise KeyError(
            f"unknown specimen '{slug}'. Available: {', '.join(available) if available else '(none)'}"
        )
    return load_specimen(folder)


def combined_verbatim_text(spec: dict[str, Any]) -> str:
    parts = []
    for item in spec.get("verbatim_critique", []):
        if isinstance(item, dict) and isinstance(item.get("text"), str):
            parts.append(item["text"])
    return "\n\n".join(parts)


def idiom_url(slug: str) -> str:
    return f"{IDIOMS_BASE_URL}#{slug}"


def idiom_label(slug: str, catalog: dict[str, dict[str, Any]]) -> str:
    entry = catalog.get(slug)
    if entry and isinstance(entry.get("term"), str):
        return entry["term"]
    return slug.replace("-", " ").capitalize()


def validate_specimen(spec: dict[str, Any], catalog: dict[str, dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    folder: Path = spec["_dir"]
    prefix = f"{folder.name}"

    slug = spec.get("slug")
    if not isinstance(slug, str) or not SLUG_RE.match(slug):
        errors.append(f"{prefix}: 'slug' must be non-empty kebab-case")
    elif slug != folder.name:
        errors.append(f"{prefix}: 'slug' ({slug!r}) must match folder name ({folder.name!r})")

    for field in ("title", "date", "project", "platform", "context", "blind_prompt"):
        val = spec.get(field)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"{prefix}: missing or empty string field '{field}'")

    if spec.get("public_safe") is not True:
        errors.append(f"{prefix}: 'public_safe' must be explicitly true (harness is a public repo)")

    screen_path: Path | None = spec.get("_screen_path")
    if screen_path is None or not screen_path.is_file():
        errors.append(f"{prefix}: 'screen' file not found ({spec.get('screen')!r})")
    else:
        if screen_path.suffix.lower() not in IMAGE_EXTENSIONS:
            errors.append(f"{prefix}: unsupported screen extension '{screen_path.suffix}'")
        if screen_path.stat().st_size == 0:
            errors.append(f"{prefix}: screen file is empty")

    critiques = spec.get("verbatim_critique")
    if not isinstance(critiques, list) or not critiques:
        errors.append(f"{prefix}: 'verbatim_critique' must be a non-empty list")
    else:
        for idx, item in enumerate(critiques):
            if not isinstance(item, dict):
                errors.append(f"{prefix}: verbatim_critique[{idx}] must be an object")
                continue
            if not isinstance(item.get("speaker"), str) or not item["speaker"].strip():
                errors.append(f"{prefix}: verbatim_critique[{idx}].speaker is required")
            if not isinstance(item.get("text"), str) or not item["text"].strip():
                errors.append(f"{prefix}: verbatim_critique[{idx}].text is required")

    full_quote = combined_verbatim_text(spec)

    fclasses = spec.get("failure_classes")
    if not isinstance(fclasses, list):
        errors.append(f"{prefix}: 'failure_classes' must be a list")
    else:
        seen_ids: set[str] = set()
        for idx, fc in enumerate(fclasses):
            if not isinstance(fc, dict):
                errors.append(f"{prefix}: failure_classes[{idx}] must be an object")
                continue
            fc_id = fc.get("id")
            if not isinstance(fc_id, str) or not SLUG_RE.match(fc_id):
                errors.append(f"{prefix}: failure_classes[{idx}].id must be kebab-case")
            elif fc_id in seen_ids:
                errors.append(f"{prefix}: duplicate failure_classes id '{fc_id}'")
            else:
                seen_ids.add(fc_id)
            for req in ("name", "symptom", "bar", "excerpt"):
                if not isinstance(fc.get(req), str) or not fc[req].strip():
                    errors.append(f"{prefix}: failure_classes[{idx}].{req} is required")
            excerpt = fc.get("excerpt", "")
            if isinstance(excerpt, str) and excerpt.strip() and excerpt not in full_quote:
                errors.append(
                    f"{prefix}: failure_classes[{idx}].excerpt is not a verbatim substring of verbatim_critique"
                )
            fc_idioms = fc.get("idioms", [])
            if not isinstance(fc_idioms, list) or not all(isinstance(x, str) for x in fc_idioms):
                errors.append(f"{prefix}: failure_classes[{idx}].idioms must be a list of strings")
            elif catalog:
                for is_slug in fc_idioms:
                    if is_slug not in catalog:
                        errors.append(
                            f"{prefix}: failure_classes[{idx}] references unknown Design Idiom '{is_slug}'"
                        )

    truths = spec.get("design_truths", [])
    if not fclasses and not truths:
        errors.append(f"{prefix}: record a design truth or failure class")
    if not isinstance(truths, list):
        errors.append(f"{prefix}: 'design_truths' must be a list")
    else:
        for idx, dt_item in enumerate(truths):
            if not isinstance(dt_item, dict):
                errors.append(f"{prefix}: design_truths[{idx}] must be an object")
                continue
            for req in ("id", "principle", "why", "excerpt"):
                if not isinstance(dt_item.get(req), str) or not dt_item[req].strip():
                    errors.append(f"{prefix}: design_truths[{idx}].{req} is required")
            excerpt = dt_item.get("excerpt", "")
            if isinstance(excerpt, str) and excerpt.strip() and excerpt not in full_quote:
                errors.append(
                    f"{prefix}: design_truths[{idx}].excerpt is not a verbatim substring of verbatim_critique"
                )
            dt_idioms = dt_item.get("idioms", [])
            if catalog and isinstance(dt_idioms, list):
                for is_slug in dt_idioms:
                    if is_slug not in catalog:
                        errors.append(
                            f"{prefix}: design_truths[{idx}] references unknown Design Idiom '{is_slug}'"
                        )

    top_idioms = spec.get("idioms", [])
    if not isinstance(top_idioms, list) or not all(isinstance(x, str) for x in top_idioms):
        errors.append(f"{prefix}: 'idioms' must be a list of strings")
    elif catalog:
        for is_slug in top_idioms:
            if is_slug not in catalog:
                errors.append(f"{prefix}: 'idioms' references unknown Design Idiom '{is_slug}'")

    return errors


def render_index_markdown(specs: list[dict[str, Any]], catalog: dict[str, dict[str, Any]]) -> str:
    lines = [
        "<!-- Generated by `golden-critiques sync`. Edit specimens/ and re-run `golden-critiques sync`. -->",
        "",
        "# Golden Critiques Index",
        "",
        "Rendered screens paired with Derek's own words on what works, what falls short and why.",
        "Run `golden-critiques show <slug>` for full verbatim text, or inspect the screenshot path directly with `read_file`.",
        "Run `golden-critiques gallery --open` for the side-by-side visual gallery.",
        "",
    ]
    if not specs:
        lines.append("_No canonical specimens recorded yet._")
        lines.append("")
        return "\n".join(lines)

    lines.append("| Specimen | Project | Platform | Failure classes | Related Design Idioms |")
    lines.append("| --- | --- | --- | --- | --- |")
    for s in specs:
        idiom_links = ", ".join(
            f"[{idiom_label(slug, catalog)}]({idiom_url(slug)})"
            for slug in s.get("idioms", [])
        ) or "—"
        lines.append(
            f"| `{s['slug']}` — {s['title']} | `{s['project']}` | {s['platform']} "
            f"| {len(s.get('failure_classes', []))} | {idiom_links} |"
        )
    lines.append("")

    for s in specs:
        screen_rel = f"~/Developer/harness/craft/golden-critiques/specimens/{s['slug']}/{s['screen']}"
        lines.append(f"## `{s['slug']}` — {s['title']}")
        lines.append("")
        lines.append(f"- **Date / Project / Platform:** {s['date']} · `{s['project']}` · {s['platform']}")
        lines.append(f"- **Screenshot:** `{screen_rel}`")
        lines.append(f"- **Context:** {s['context']}")
        lines.append("")
        if s.get("failure_classes"):
            lines.append("**Failure classes (each bullet in Derek's feedback is one sample of a category):**")
        for fc in s.get("failure_classes", []):
            lines.append(f"- **{fc['name']}** — {fc['bar']}")
        truths = s.get("design_truths", [])
        if truths:
            lines.append("")
            lines.append("**Design truths:**")
            for dt_item in truths:
                lines.append(f"- **{dt_item['principle']}** {dt_item['why']}")
        lines.append("")
        lines.append(f"Inspect full verbatim quotes: `golden-critiques show {s['slug']}`  ")
        lines.append(f"Calibrate a blind critic: `golden-critiques calibrate {s['slug']} --runner claude`")
        lines.append("")

    return "\n".join(lines)


def image_src(img_path: Path, out_html: Path, embed: bool) -> str:
    if embed:
        mime, _ = mimetypes.guess_type(img_path.name)
        mime = mime or "image/jpeg"
        b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
        return f"data:{mime};base64,{b64}"
    rel = os.path.relpath(img_path.resolve(), out_html.resolve().parent)
    return Path(rel).as_posix()


GALLERY_CSS = """
:root {
  color-scheme: light dark;
  --bg: #faf9f5;
  --surface: #ffffff;
  --surface-subtle: #f2f0e8;
  --ink: #202825;
  --muted: #545f5c;
  --accent: #b84625;
  --teal: #126966;
  --line: #d1d3ca;
  --quote-bg: #f6f3e9;
  --serif: "Iowan Old Style", "Palatino Linotype", "Book Antiqua", Georgia, serif;
  --sans: system-ui, -apple-system, BlinkMacSystemFont, sans-serif;
  --mono: ui-monospace, "SF Mono", Menlo, monospace;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #161a19;
    --surface: #1e2422;
    --surface-subtle: #252c29;
    --ink: #f7f4ea;
    --muted: #b5c0bc;
    --accent: #ff9870;
    --teal: #62c4ba;
    --line: #36403c;
    --quote-bg: #1a211f;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0 auto;
  max-width: 1260px;
  padding: 0 clamp(16px, 4vw, 44px) 64px;
  background: var(--bg);
  color: var(--ink);
  font: 15.5px/1.55 var(--sans);
  -webkit-font-smoothing: antialiased;
}
header.mast {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px 24px;
  padding: 28px 0 20px;
  border-bottom: 1px solid var(--ink);
}
header.mast h1 {
  margin: 0;
  font: 500 clamp(26px, 3.4vw, 38px)/1.08 var(--serif);
  letter-spacing: -0.04em;
}
header.mast p {
  margin: 6px 0 0;
  color: var(--muted);
  max-width: 64ch;
}
.meta-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.pill {
  display: inline-flex;
  align-items: center;
  padding: 3px 10px;
  border-radius: 999px;
  font-size: 12.5px;
  font-weight: 600;
  background: var(--surface-subtle);
  color: var(--ink);
  border: 1px solid var(--line);
  text-decoration: none;
}
a.pill:hover {
  border-color: var(--accent);
  color: var(--accent);
}
.pill.teal {
  color: var(--teal);
  border-color: color-mix(in srgb, var(--teal) 45%, var(--line));
}
article.specimen {
  padding: 36px 0;
  border-bottom: 1px solid var(--line);
}
.spec-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: baseline;
  gap: 10px 20px;
  margin-bottom: 18px;
}
.spec-head h2 {
  margin: 0;
  font: 500 clamp(22px, 2.6vw, 30px)/1.12 var(--serif);
  letter-spacing: -0.03em;
}
.spec-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr);
  gap: clamp(20px, 3vw, 36px);
  align-items: start;
}
@media (max-width: 900px) {
  .spec-grid { grid-template-columns: 1fr; }
}
.screen-card {
  position: sticky;
  top: 20px;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 10px;
  overflow: hidden;
}
@media (max-width: 900px) {
  .screen-card { position: static; }
}
.screen-btn {
  display: block;
  width: 100%;
  padding: 0;
  border: 0;
  background: #0d1412;
  cursor: zoom-in;
}
.screen-btn img {
  display: block;
  width: 100%;
  height: auto;
}
.screen-caption {
  padding: 14px 16px;
  border-top: 1px solid var(--line);
  font-size: 13.5px;
  color: var(--muted);
}
.screen-caption strong {
  color: var(--ink);
}
.section-label {
  margin: 0 0 10px;
  font-size: 11.5px;
  font-weight: 700;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  color: var(--muted);
}
.quote-stack {
  display: grid;
  gap: 12px;
  margin-bottom: 24px;
}
blockquote.verbatim {
  margin: 0;
  padding: 16px 18px;
  background: var(--quote-bg);
  border-left: 3px solid var(--accent);
  border-radius: 0 8px 8px 0;
  white-space: pre-wrap;
  font: 400 14.5px/1.56 var(--sans);
  color: var(--ink);
}
blockquote.verbatim cite {
  display: block;
  margin-bottom: 6px;
  font-style: normal;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--accent);
}
.cards {
  display: grid;
  gap: 12px;
  margin-bottom: 22px;
}
.fc-card, .truth-card {
  padding: 14px 16px;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 8px;
}
.truth-card {
  border-left: 3px solid var(--teal);
}
.fc-card h3, .truth-card h3 {
  margin: 0 0 6px;
  font: 600 15.5px/1.3 var(--sans);
}
.fc-card p, .truth-card p {
  margin: 4px 0;
  font-size: 14px;
  color: var(--muted);
}
.fc-card p strong, .truth-card p strong {
  color: var(--ink);
}
.excerpt {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--line);
  font: italic 13.5px/1.45 var(--serif);
  color: var(--ink);
}
.idiom-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}
.cmd-bar {
  margin-top: 16px;
  padding: 10px 14px;
  background: var(--surface-subtle);
  border: 1px solid var(--line);
  border-radius: 7px;
  font: 12.5px/1.5 var(--mono);
  overflow-x: auto;
}
dialog#lightbox {
  max-width: 94vw;
  max-height: 92vh;
  padding: 0;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #0d1412;
}
dialog#lightbox::backdrop {
  background: rgba(0, 0, 0, 0.72);
}
dialog#lightbox img {
  display: block;
  max-width: 94vw;
  max-height: 90vh;
  width: auto;
  height: auto;
}
"""


def render_gallery_html(
    specs: list[dict[str, Any]],
    catalog: dict[str, dict[str, Any]],
    out_html: Path,
    embed: bool = False,
) -> str:
    articles_html: list[str] = []
    for s in specs:
        src = image_src(s["_screen_path"], out_html, embed=embed)
        quotes_html = []
        for idx, q in enumerate(s.get("verbatim_critique", []), start=1):
            label = q["speaker"] if len(s["verbatim_critique"]) == 1 else f"{q['speaker']} · Message {idx}"
            quotes_html.append(
                f'<blockquote class="verbatim"><cite>{html.escape(label)}</cite>'
                f"{html.escape(q['text'])}</blockquote>"
            )

        fc_html = []
        for fc in s.get("failure_classes", []):
            idioms_pills = "".join(
                f'<a class="pill teal" href="{html.escape(idiom_url(slug))}" target="_blank" rel="noopener">'
                f"{html.escape(idiom_label(slug, catalog))} ↗</a>"
                for slug in fc.get("idioms", [])
            )
            idiom_block = f'<div class="idiom-row">{idioms_pills}</div>' if idioms_pills else ""
            fc_html.append(
                f'<div class="fc-card">'
                f"<h3>{html.escape(fc['name'])}</h3>"
                f"<p><strong>Observed:</strong> {html.escape(fc['symptom'])}</p>"
                f"<p><strong>Bar:</strong> {html.escape(fc['bar'])}</p>"
                f'<div class="excerpt">“{html.escape(fc["excerpt"])}”</div>'
                f"{idiom_block}</div>"
            )

        failures_section = (
            f'<p class="section-label">Failure classes exposed</p><div class="cards">{"".join(fc_html)}</div>'
            if fc_html
            else ""
        )
        truth_html = []
        for dt_item in s.get("design_truths", []):
            idioms_pills = "".join(
                f'<a class="pill teal" href="{html.escape(idiom_url(slug))}" target="_blank" rel="noopener">'
                f"{html.escape(idiom_label(slug, catalog))} ↗</a>"
                for slug in dt_item.get("idioms", [])
            )
            idiom_block = f'<div class="idiom-row">{idioms_pills}</div>' if idioms_pills else ""
            truth_html.append(
                f'<div class="truth-card">'
                f"<h3>{html.escape(dt_item['principle'])}</h3>"
                f"<p>{html.escape(dt_item['why'])}</p>"
                f'<div class="excerpt">“{html.escape(dt_item["excerpt"])}”</div>'
                f"{idiom_block}</div>"
            )
        truths_section = (
            f'<p class="section-label">Product taste truths</p><div class="cards">{"".join(truth_html)}</div>'
            if truth_html
            else ""
        )

        top_idioms = "".join(
            f'<a class="pill teal" href="{html.escape(idiom_url(slug))}" target="_blank" rel="noopener">'
            f"{html.escape(idiom_label(slug, catalog))} ↗</a>"
            for slug in s.get("idioms", [])
        )

        articles_html.append(
            f'<article class="specimen" id="{html.escape(s["slug"])}">'
            f'<div class="spec-head">'
            f"<h2>{html.escape(s['title'])}</h2>"
            f'<div class="meta-pills">'
            f'<span class="pill">{html.escape(s["project"])}</span>'
            f'<span class="pill">{html.escape(s["platform"])}</span>'
            f'<span class="pill">{html.escape(s["date"])}</span>'
            f"</div></div>"
            f'<div class="spec-grid">'
            f'<div class="screen-card">'
            f'<button class="screen-btn" type="button" data-zoom="{html.escape(src)}" aria-label="Zoom screenshot">'
            f'<img src="{html.escape(src)}" alt="{html.escape(s["title"])}"></button>'
            f'<div class="screen-caption"><strong>Context:</strong> {html.escape(s["context"])}'
            f'<div class="idiom-row" style="margin-top:10px">{top_idioms}</div>'
            f'<div class="cmd-bar">golden-critiques calibrate {html.escape(s["slug"])} --runner claude</div>'
            f"</div></div>"
            f"<div>"
            f'<p class="section-label">Verbatim critique</p>'
            f'<div class="quote-stack">{"".join(quotes_html)}</div>'
            f"{failures_section}"
            f"{truths_section}"
            f"</div></div></article>"
        )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Golden Critiques · Canonical UI Taste Specimens</title>
<style>{GALLERY_CSS}</style>
</head>
<body>
<header class="mast">
  <div>
    <h1>Golden Critiques</h1>
    <p>Rendered screens paired with Derek’s own words on what works, what falls short and why.</p>
  </div>
  <div class="meta-pills">
    <span class="pill">{len(specs)} specimen{"s" if len(specs) != 1 else ""}</span>
    <a class="pill teal" href="{IDIOMS_BASE_URL}" target="_blank" rel="noopener">Design idioms ↗</a>
  </div>
</header>
<main>
{"".join(articles_html)}
</main>
<dialog id="lightbox"><img alt=""></dialog>
<script>
const dlg = document.getElementById("lightbox");
const dlgImg = dlg.querySelector("img");
document.querySelectorAll(".screen-btn").forEach((btn) => {{
  btn.addEventListener("click", () => {{
    dlgImg.src = btn.dataset.zoom;
    dlg.showModal();
  }});
}});
dlg.addEventListener("click", () => dlg.close());
</script>
</body>
</html>
"""


def find_codex_bin() -> str | None:
    candidates = [
        os.environ.get("CODEX_BIN"),
        "/Applications/Codex.app/Contents/Resources/codex-cli/bin/codex",
        "/opt/homebrew/bin/codex",
        "/usr/local/bin/codex",
        shutil.which("codex"),
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return c
    return None


def build_blind_prompt(spec: dict[str, Any], screen_filename: str, custom_prompt: str | None) -> str:
    body = custom_prompt.strip() if custom_prompt else spec["blind_prompt"].strip()
    return (
        f"{body}\n\n"
        f"Inspect the attached UI screenshot at `./{screen_filename}` directly before writing your critique.\n"
        f"Return a candid, structured Markdown critique:\n"
        f"1. Ranked findings (most serious product/UX failure first): for each finding, state what you observe "
        f"on screen, why it fails the real user, and the broader category of UX failure it represents.\n"
        f"2. Any positive design choices worth preserving (and why).\n"
        f"3. What root architectural or layout changes would solve these classes of issues together.\n"
    )


def prepare_blind_sandbox(
    spec: dict[str, Any],
    sandbox_dir: Path,
    custom_prompt: str | None = None,
) -> tuple[Path, str]:
    """Create a blind sandbox containing ONLY the neutral screenshot and blind prompt."""
    sandbox_dir.mkdir(parents=True, exist_ok=True)
    src_img: Path = spec["_screen_path"]
    neutral_name = f"screen{src_img.suffix.lower()}"
    dst_img = sandbox_dir / neutral_name
    shutil.copy2(src_img, dst_img)
    prompt = build_blind_prompt(spec, neutral_name, custom_prompt)
    (sandbox_dir / "blind-prompt.txt").write_text(prompt, encoding="utf-8")
    return dst_img, prompt


def run_blind_runner(runner: str, sandbox_dir: Path, prompt: str, model: str | None) -> tuple[int, str, str]:
    real_home = Path.home()
    base_path = ":".join(
        [
            str(real_home / ".local" / "bin"),
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "/usr/bin",
            "/bin",
        ]
    )

    if runner == "codex":
        codex_bin = find_codex_bin()
        if not codex_bin:
            raise RuntimeError("codex CLI not found (checked /Applications/Codex.app and PATH)")
        iso_home = sandbox_dir / ".iso-home"
        codex_home = sandbox_dir / ".codex-home"
        iso_home.mkdir(parents=True, exist_ok=True)
        codex_home.mkdir(parents=True, exist_ok=True)
        orig_codex = Path(os.environ.get("CODEX_HOME", str(real_home / ".codex")))
        for fname in ("auth.json", "auth.json.lock"):
            src = orig_codex / fname
            if src.exists():
                dst = codex_home / fname
                if dst.exists() or dst.is_symlink():
                    dst.unlink()
                dst.symlink_to(src)
        (codex_home / "config.toml").write_text(
            'web_search = "disabled"\n'
            'approval_policy = "never"\n'
            'sandbox_mode = "workspace-write"\n'
            'model_reasoning_effort = "high"\n'
            "\n[features]\n"
            "apps = false\n"
            "computer_use = false\n"
            "browser_use = false\n"
            "browser_use_external = false\n"
            "in_app_browser = false\n"
            "plugins = false\n"
            "image_generation = false\n"
            "memories = false\n",
            encoding="utf-8",
        )
        cmd = [codex_bin, "exec", "--ephemeral", "--skip-git-repo-check", "--json"]
        if model:
            cmd.extend(["-m", model])
        cmd.append("-")
        env = {
            "PATH": base_path,
            "HOME": str(iso_home),
            "TMPDIR": tempfile.gettempdir(),
            "CODEX_HOME": str(codex_home),
        }
        proc = subprocess.run(cmd, cwd=sandbox_dir, input=prompt, text=True, capture_output=True, env=env)
        chunks: list[str] = []
        for line in proc.stdout.splitlines():
            if not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if obj.get("type") == "item.completed" and obj.get("item", {}).get("type") == "agent_message":
                txt = obj["item"].get("text")
                if isinstance(txt, str) and txt.strip():
                    chunks.append(txt)
        return proc.returncode, "\n\n".join(chunks) or proc.stdout, proc.stderr

    if runner == "claude":
        iso_home = sandbox_dir / ".claude-home"
        iso_home.mkdir(parents=True, exist_ok=True)
        claude_args = [
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--no-session-persistence",
            "--setting-sources",
            "",
            "--strict-mcp-config",
            "--permission-mode",
            "bypassPermissions",
            "--add-dir",
            str(sandbox_dir),
        ]
        if model:
            claude_args.extend(["--model", model])
        use_lockbox = not os.environ.get("ANTHROPIC_API_KEY")
        if use_lockbox:
            cmd = ["lockbox", "run", "-e", "anthropic", "--", "env", f"HOME={iso_home}", "claude", *claude_args]
            env = {"PATH": base_path, "HOME": str(real_home), "TMPDIR": tempfile.gettempdir()}
        else:
            cmd = ["claude", *claude_args]
            env = {
                "PATH": base_path,
                "HOME": str(iso_home),
                "TMPDIR": tempfile.gettempdir(),
                "ANTHROPIC_API_KEY": os.environ["ANTHROPIC_API_KEY"],
            }
        proc = subprocess.run(cmd, cwd=sandbox_dir, input=prompt, text=True, capture_output=True, env=env)
        result_text = ""
        for line in proc.stdout.splitlines():
            if not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if obj.get("type") == "result" and isinstance(obj.get("result"), str):
                result_text = obj["result"]
        return proc.returncode, result_text or proc.stdout, proc.stderr

    if runner == "agy":
        iso_home = sandbox_dir / ".agy-home"
        (iso_home / "Library").mkdir(parents=True, exist_ok=True)
        (iso_home / ".gemini" / "config").mkdir(parents=True, exist_ok=True)
        keychains = real_home / "Library" / "Keychains"
        if keychains.exists():
            dst_kc = iso_home / "Library" / "Keychains"
            if not dst_kc.exists():
                dst_kc.symlink_to(keychains)
        (iso_home / ".gemini" / "config" / "config.json").write_text("{}\n", encoding="utf-8")
        cmd = [
            "agy",
            "-p",
            prompt,
            "--no-server",
            "--disable-slash-commands",
            "--dangerously-skip-permissions",
            "--output-format",
            "stream-json",
            "--print-timeout",
            "10m",
        ]
        if model:
            cmd.extend(["--model", model])
        env = {"PATH": base_path, "HOME": str(iso_home), "TMPDIR": tempfile.gettempdir()}
        proc = subprocess.run(cmd, cwd=sandbox_dir, input="", text=True, capture_output=True, env=env)
        result_text = ""
        for line in proc.stdout.splitlines():
            if not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if obj.get("event") == "result" and isinstance(obj.get("result", {}).get("response"), str):
                result_text = obj["result"]["response"]
        return proc.returncode, result_text or proc.stdout, proc.stderr

    raise ValueError(f"unsupported runner '{runner}'")


def render_calibration_rubric(spec: dict[str, Any], runner: str, blind_output: str) -> str:
    lines = [
        f"# Blind Critic Calibration — `{spec['slug']}` ({runner})",
        "",
        "Compare the blind critic's unguided findings below against Derek's canonical failure classes and product truths.",
        "Mark each class **HIT** (caught independently), **PARTIAL** (noticed surface symptom without root class), or **MISS**.",
        "",
        "## Canonical classes to check against",
        "",
    ]
    for idx, fc in enumerate(spec.get("failure_classes", []), start=1):
        lines.append(f"{idx}. **[ ] {fc['name']}** (`{fc['id']}`)")
        lines.append(f"   - *Bar:* {fc['bar']}")
        lines.append(f"   - *Derek's words:* “{fc['excerpt']}”")
    for dt_item in spec.get("design_truths", []):
        lines.append(f"- **[ ] Design truth — {dt_item['principle']}**")
        lines.append(f"  - *Derek's words:* “{dt_item['excerpt']}”")
    lines.extend(["", "## Blind critic output", "", blind_output.strip() or "_(dry-run — no critic executed yet)_", ""])
    return "\n".join(lines)


def render_calibration_html(
    spec: dict[str, Any],
    runner: str,
    blind_prompt: str,
    blind_output: str,
    out_html: Path,
) -> str:
    src = image_src(spec["_screen_path"], out_html, embed=True)
    classes_html = "".join(
        f'<div class="fc-card"><h3>{html.escape(fc["name"])}</h3>'
        f'<p><strong>Bar:</strong> {html.escape(fc["bar"])}</p>'
        f'<div class="excerpt">“{html.escape(fc["excerpt"])}”</div></div>'
        for fc in spec.get("failure_classes", [])
    )
    truths_html = "".join(
        f'<div class="truth-card"><h3>{html.escape(t["principle"])}</h3>'
        f'<p>{html.escape(t["why"])}</p>'
        f'<div class="excerpt">“{html.escape(t["excerpt"])}”</div></div>'
        for t in spec.get("design_truths", [])
    )
    blind_block = html.escape(blind_output.strip() or "(dry-run — blind packet staged; run with --runner claude|codex|agy to populate)")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Blind Calibration · {html.escape(spec["slug"])} ({html.escape(runner)})</title>
<style>{GALLERY_CSS}
pre.blind-out {{
  margin: 0;
  padding: 16px 18px;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 8px;
  white-space: pre-wrap;
  font: 14px/1.55 var(--sans);
}}
</style>
</head>
<body>
<header class="mast">
  <div>
    <h1>Blind Calibration · {html.escape(spec["title"])}</h1>
    <p>Runner: <strong>{html.escape(runner)}</strong> · Isolated blind sandbox received only the screenshot and neutral prompt.</p>
  </div>
</header>
<main>
  <article class="specimen" style="border:0">
    <div class="spec-grid">
      <div class="screen-card">
        <div class="screen-btn"><img src="{html.escape(src)}" alt="{html.escape(spec["title"])}"></div>
        <div class="screen-caption"><strong>Blind prompt given to critic:</strong><br>{html.escape(blind_prompt)}</div>
      </div>
      <div>
        <p class="section-label">Blind critic output ({html.escape(runner)})</p>
        <pre class="blind-out">{blind_block}</pre>
        <p class="section-label" style="margin-top:24px">What Derek noticed and why</p>
        <div class="cards">{classes_html}{truths_html}</div>
      </div>
    </div>
  </article>
</main>
</body>
</html>
"""


def try_local_url(path: Path, open_browser: bool = False) -> str | None:
    exe = shutil.which("local-url")
    if not exe:
        return None
    cmd = [exe]
    if open_browser:
        cmd.append("--open")
    cmd.append(str(path.resolve()))
    proc = subprocess.run(cmd, text=True, capture_output=True)
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip().splitlines()[-1]
    return None


def cmd_list(args: argparse.Namespace, root: Path, catalog: dict[str, dict[str, Any]]) -> int:
    specs = discover_specimens(root)
    if args.json:
        payload = [
            {
                "slug": s["slug"],
                "title": s["title"],
                "date": s["date"],
                "project": s["project"],
                "platform": s["platform"],
                "failure_classes": len(s.get("failure_classes", [])),
                "design_truths": len(s.get("design_truths", [])),
                "screen_path": str(s["_screen_path"]),
                "idioms": s.get("idioms", []),
            }
            for s in specs
        ]
        print(json.dumps(payload, indent=2))
        return 0
    if not specs:
        print(f"No golden critiques found under {specimens_dir(root)}")
        return 0
    for s in specs:
        print(
            f"{s['slug']:28s}  {s['date']}  {s['project']:18s}  "
            f"{len(s.get('failure_classes', []))} classes  {s['title']}"
        )
    return 0


def cmd_show(args: argparse.Namespace, root: Path, catalog: dict[str, dict[str, Any]]) -> int:
    try:
        spec = find_specimen(root, args.slug)
    except KeyError as exc:
        print(f"golden-critiques: {exc}", file=sys.stderr)
        return 1
    if args.json:
        clean = {k: v for k, v in spec.items() if not k.startswith("_")}
        clean["screen_path"] = str(spec["_screen_path"])
        print(json.dumps(clean, indent=2, ensure_ascii=False))
        return 0

    print(f"# {spec['title']} (`{spec['slug']}`)")
    print(f"Date: {spec['date']} | Project: {spec['project']} | Platform: {spec['platform']}")
    print(f"Screenshot: {spec['_screen_path']}")
    print(f"\nContext:\n{spec['context']}")
    print("\n--- Verbatim Critique ---")
    for idx, q in enumerate(spec.get("verbatim_critique", []), start=1):
        print(f"\n[{q['speaker']} #{idx}]\n{q['text']}")
    if spec.get("failure_classes"):
        print("\n--- Failure Classes ---")
    for idx, fc in enumerate(spec.get("failure_classes", []), start=1):
        print(f"\n{idx}. {fc['name']} ({fc['id']})")
        print(f"   Observed: {fc['symptom']}")
        print(f"   Bar:      {fc['bar']}")
        print(f"   Excerpt:  “{fc['excerpt']}”")
        if fc.get("idioms"):
            print("   Idioms:   " + ", ".join(f"{idiom_label(i, catalog)} ({idiom_url(i)})" for i in fc["idioms"]))
    if spec.get("design_truths"):
        print("\n--- Design Truths ---")
        for t in spec["design_truths"]:
            print(f"\n- {t['principle']}")
            print(f"  Why:     {t['why']}")
            print(f"  Excerpt: “{t['excerpt']}”")
            if t.get("idioms"):
                print("  Idioms:  " + ", ".join(f"{idiom_label(i, catalog)} ({idiom_url(i)})" for i in t["idioms"]))
    return 0


def cmd_sync(args: argparse.Namespace, root: Path, catalog: dict[str, dict[str, Any]]) -> int:
    specs = discover_specimens(root)
    idx_file = index_path(root)
    idx_file.parent.mkdir(parents=True, exist_ok=True)
    idx_file.write_text(render_index_markdown(specs, catalog), encoding="utf-8")

    gal_file = gallery_path(root)
    gal_file.write_text(render_gallery_html(specs, catalog, gal_file, embed=False), encoding="utf-8")
    print(f"synced {len(specs)} specimen(s) -> {idx_file} and {gal_file}")
    return 0


def cmd_gallery(args: argparse.Namespace, root: Path, catalog: dict[str, dict[str, Any]]) -> int:
    specs = discover_specimens(root)
    out = Path(args.out).expanduser().resolve() if args.out else gallery_path(root)
    out.parent.mkdir(parents=True, exist_ok=True)
    embed = args.embed or (out.parent != root.resolve())
    out.write_text(render_gallery_html(specs, catalog, out, embed=embed), encoding="utf-8")
    url = try_local_url(out, open_browser=args.open)
    print(url or str(out))
    return 0


def cmd_validate(args: argparse.Namespace, root: Path, catalog: dict[str, dict[str, Any]]) -> int:
    specs = discover_specimens(root)
    errors: list[str] = []
    if not specs:
        errors.append(f"no specimens found under {specimens_dir(root)}")
    for spec in specs:
        errors.extend(validate_specimen(spec, catalog))

    if not args.skip_index_check:
        expected_idx = render_index_markdown(specs, catalog)
        idx_file = index_path(root)
        if not idx_file.is_file() or idx_file.read_text(encoding="utf-8") != expected_idx:
            errors.append(f"{idx_file} is out of date; run `golden-critiques sync`")
        expected_gal = render_gallery_html(specs, catalog, gallery_path(root), embed=False)
        gal_file = gallery_path(root)
        if not gal_file.is_file() or gal_file.read_text(encoding="utf-8") != expected_gal:
            errors.append(f"{gal_file} is out of date; run `golden-critiques sync`")

    if errors:
        for err in errors:
            print(f"FAIL: {err}", file=sys.stderr)
        return 2
    idiom_note = f" (checked against {len(catalog)} Design Idioms)" if catalog else " (Design Idioms catalog not found; skipped idiom check)"
    print(f"OK: {len(specs)} specimen(s) valid{idiom_note}")
    return 0


def cmd_add(args: argparse.Namespace, root: Path, catalog: dict[str, dict[str, Any]]) -> int:
    if not SLUG_RE.match(args.slug):
        print(f"golden-critiques: slug must be kebab-case, got {args.slug!r}", file=sys.stderr)
        return 1
    img_src = Path(args.image).expanduser().resolve()
    if not img_src.is_file():
        print(f"golden-critiques: image not found: {img_src}", file=sys.stderr)
        return 1
    if img_src.suffix.lower() not in IMAGE_EXTENSIONS:
        print(f"golden-critiques: unsupported image extension '{img_src.suffix}'", file=sys.stderr)
        return 1

    quotes: list[dict[str, str]] = []
    for qfile in args.quote_file or []:
        text = Path(qfile).expanduser().read_text(encoding="utf-8").strip()
        if text:
            quotes.append({"speaker": "Derek", "text": text})
    for qtxt in args.quote or []:
        if qtxt.strip():
            quotes.append({"speaker": "Derek", "text": qtxt.strip()})
    if not quotes:
        print("golden-critiques: provide at least one --quote or --quote-file", file=sys.stderr)
        return 1

    dest_dir = specimens_dir(root) / args.slug
    if dest_dir.exists() and not args.force:
        print(f"golden-critiques: specimen already exists: {dest_dir} (pass --force to overwrite)", file=sys.stderr)
        return 1
    dest_dir.mkdir(parents=True, exist_ok=True)
    screen_name = f"screen{img_src.suffix.lower()}"
    shutil.copy2(img_src, dest_dir / screen_name)

    first_line = quotes[0]["text"].splitlines()[0].strip()
    today = args.date or dt.date.today().isoformat()
    payload = {
        "slug": args.slug,
        "title": args.title,
        "date": today,
        "project": args.project,
        "platform": args.platform,
        "screen": screen_name,
        "source_session": args.session or "",
        "public_safe": True,
        "context": args.context,
        "blind_prompt": (
            f"You are reviewing one rendered {args.platform} screen from {args.project}. "
            f"{args.context} Critique this screen candidly from the real user's perspective. "
            f"What would you keep or change, and why?"
        ),
        "verbatim_critique": quotes,
        "failure_classes": [
            {
                "id": "todo-failure-class",
                "name": "TODO: name the primary failure class",
                "symptom": "TODO: what appears on screen",
                "bar": "TODO: the root-cause standard",
                "excerpt": first_line,
                "idioms": [],
            }
        ],
        "design_truths": [],
        "idioms": list(args.idiom or []),
    }
    meta = dest_dir / "specimen.json"
    meta.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    cmd_sync(args, root, catalog)
    print(f"added specimen -> {meta}")
    return 0


def cmd_calibrate(args: argparse.Namespace, root: Path, catalog: dict[str, dict[str, Any]]) -> int:
    if args.all:
        targets = discover_specimens(root)
    else:
        try:
            targets = [find_specimen(root, args.slug)]
        except KeyError as exc:
            print(f"golden-critiques: {exc}", file=sys.stderr)
            return 1

    custom_prompt = None
    if args.custom_prompt_file:
        custom_prompt = Path(args.custom_prompt_file).expanduser().read_text(encoding="utf-8")

    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_root = (
        Path(args.out).expanduser().resolve()
        if args.out
        else (root / ".local" / "calibrations" / f"{stamp}-{args.runner}")
    )
    out_root.mkdir(parents=True, exist_ok=True)

    exit_code = 0
    for spec in targets:
        run_dir = out_root / spec["slug"]
        sandbox_dir = run_dir / "blind-sandbox"
        _, prompt = prepare_blind_sandbox(spec, sandbox_dir, custom_prompt=custom_prompt)
        blind_output = ""
        if args.runner != "dry-run":
            rc, blind_output, stderr = run_blind_runner(args.runner, sandbox_dir, prompt, args.model)
            (run_dir / "stderr.log").write_text(stderr, encoding="utf-8")
            if rc != 0:
                exit_code = 1
                print(f"golden-critiques: runner '{args.runner}' exited {rc} for {spec['slug']}", file=sys.stderr)
        (run_dir / "blind-critique.md").write_text(blind_output, encoding="utf-8")
        (run_dir / "rubric.md").write_text(
            render_calibration_rubric(spec, args.runner, blind_output),
            encoding="utf-8",
        )
        cal_html = run_dir / "calibration.html"
        cal_html.write_text(
            render_calibration_html(spec, args.runner, prompt, blind_output, cal_html),
            encoding="utf-8",
        )
        url = try_local_url(cal_html, open_browser=args.open)
        print(f"calibrated {spec['slug']} ({args.runner}) -> {url or cal_html}")
        print(f"  blind sandbox: {sandbox_dir}")
        print(f"  rubric:        {run_dir / 'rubric.md'}")
    return exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="golden-critiques",
        description="Derek's canonical Golden Critiques library and blind UI critic calibration bench.",
    )
    parser.add_argument("--root", type=Path, default=None, help="Override golden-critiques module root")
    parser.add_argument(
        "--idioms-json",
        type=Path,
        default=DEFAULT_IDIOMS_JSON,
        help="Path to Design Idioms glossary.json for slug verification",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="List canonical golden critique specimens")
    p_list.add_argument("--json", action="store_true")

    p_show = sub.add_parser("show", help="Print a full specimen including verbatim quotes")
    p_show.add_argument("slug")
    p_show.add_argument("--json", action="store_true")

    sub.add_parser("sync", help="Regenerate references/index.md and gallery.html from specimens/")

    p_gal = sub.add_parser("gallery", help="Build the visual HTML gallery and print its local-url")
    p_gal.add_argument("--out", default=None)
    p_gal.add_argument("--embed", action="store_true", help="Inline screenshots as data URIs")
    p_gal.add_argument("--open", action="store_true", help="Open in Chrome via local-url")

    p_val = sub.add_parser("validate", help="Verify schema, screenshots, verbatim excerpts, idioms, and synced outputs")
    p_val.add_argument("--skip-index-check", action="store_true")

    p_add = sub.add_parser("add", help="Scaffold a new canonical specimen and refresh the index")
    p_add.add_argument("slug")
    p_add.add_argument("--image", required=True)
    p_add.add_argument("--project", required=True)
    p_add.add_argument("--platform", required=True)
    p_add.add_argument("--title", required=True)
    p_add.add_argument("--context", required=True)
    p_add.add_argument("--quote", action="append", default=[])
    p_add.add_argument("--quote-file", action="append", default=[])
    p_add.add_argument("--idiom", action="append", default=[])
    p_add.add_argument("--date", default=None)
    p_add.add_argument("--session", default="")
    p_add.add_argument("--force", action="store_true")

    p_cal = sub.add_parser("calibrate", help="Stage or run an isolated blind UI critic on a specimen")
    p_cal.add_argument("slug", nargs="?", default=None)
    p_cal.add_argument("--all", action="store_true")
    p_cal.add_argument("--runner", choices=("dry-run", "codex", "claude", "agy"), default="dry-run")
    p_cal.add_argument("--model", default=None)
    p_cal.add_argument("--custom-prompt-file", default=None)
    p_cal.add_argument("--out", default=None)
    p_cal.add_argument("--open", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "calibrate" and not args.all and not args.slug:
        parser.error("calibrate requires either <slug> or --all")

    root = args.root.expanduser().resolve() if args.root else default_module_root()
    catalog = load_idiom_catalog(args.idioms_json)

    handlers = {
        "list": cmd_list,
        "show": cmd_show,
        "sync": cmd_sync,
        "gallery": cmd_gallery,
        "validate": cmd_validate,
        "add": cmd_add,
        "calibrate": cmd_calibrate,
    }
    return handlers[args.cmd](args, root, catalog)


if __name__ == "__main__":
    raise SystemExit(main())
