"""Asset file URI resolution, dialogue text styling, and vector SVG speech bubbles."""

from __future__ import annotations

import html as html_lib
import os
import re
from collections.abc import Sequence

DEFAULT_SPEAKER_BORDERS: dict[str, str] = {
    "pip": "#2F5D8C",
    "kit": "#B85233",
    "agent": "#2F5D8C",
    "human": "#B85233",
}

_HTML_ENTITY = r"&(?:#\d+|#x[0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);"


def uri(path_or_folder: str | os.PathLike[str], filename: str | None = None) -> str:
    """Resolve an existing local asset path to a file:// URI."""
    full = os.path.join(os.fspath(path_or_folder), filename) if filename is not None else os.fspath(path_or_folder)
    abs_path = os.path.abspath(full)
    if not os.path.exists(abs_path):
        raise FileNotFoundError(f"Missing asset: {abs_path}")
    return f"file://{abs_path}"


def style_text(
    text: str,
    *,
    highlight_words: Sequence[str] = (),
    highlight_class: str = "sbw-word",
    italic_markdown: bool = True,
) -> str:
    """Escape dialogue text, convert *italic* emphasis, and optionally spotlight keywords."""
    escaped = html_lib.escape(text)
    words = sorted({html_lib.escape(word) for word in highlight_words if word}, key=len, reverse=True)
    word_re = (
        re.compile(rf"(?P<entity>{_HTML_ENTITY})|\b(?P<word>{'|'.join(map(re.escape, words))})\b", re.IGNORECASE)
        if words
        else None
    )

    # Each stretch of text is matched once; entities and the tags written here are never rescanned.
    def highlight(fragment: str) -> str:
        if word_re is None:
            return fragment
        return word_re.sub(
            lambda m: m.group("entity") or f'<strong class="{highlight_class}">{m.group("word")}</strong>',
            fragment,
        )

    if not italic_markdown:
        return highlight(escaped)
    parts: list[str] = []
    pos = 0
    for match in re.finditer(r"\*([^*]+)\*", escaped):
        parts.append(highlight(escaped[pos : match.start()]))
        parts.append(f"<em>{highlight(match.group(1))}</em>")
        pos = match.end()
    parts.append(highlight(escaped[pos:]))
    return "".join(parts)


def _tail_svg(
    *,
    tail: str,
    fill_col: str,
    border_col: str,
    stroke_width: float,
    tail_style: str,
    tail_x_in: float | None,
    x_in: float,
) -> str:
    sw = f"{stroke_width:g}"
    if tail_x_in is not None:
        if tail_style == "compact":
            rel_in = tail_x_in - x_in - (13.0 / 96.0)
            return f"""
        <svg class="b-tail" style="left:{rel_in:.3f}in;" width="26" height="20" viewBox="0 0 26 20">
          <path d="M 4,0 L 13,18 L 22,0 Z" fill="{fill_col}"/>
          <path d="M 4,0 L 13,18 L 22,0" fill="none" stroke="{border_col}" stroke-width="{sw}" stroke-linejoin="round" stroke-linecap="round"/>
        </svg>"""
        rel_in = tail_x_in - x_in - 0.146
        return f"""
        <svg class="b-tail" style="left:{rel_in:.3f}in;" width="28" height="22" viewBox="0 0 28 22">
          <path d="M 5,0 L 14,20 L 23,0 Z" fill="{fill_col}"/>
          <path d="M 5,2 L 14,20 L 23,2" fill="none" stroke="{border_col}" stroke-width="{sw}" stroke-linejoin="round" stroke-linecap="round"/>
        </svg>"""

    if tail == "none" or not tail:
        return ""

    if tail_style == "tall":
        if tail == "down-left":
            return f"""
        <svg class="b-tail b-tail-dl" width="28" height="22" viewBox="0 0 28 22">
          <path d="M 6,0 L 2,20 L 22,0 Z" fill="{fill_col}"/>
          <path d="M 6,2 L 2,20 L 22,2" fill="none" stroke="{border_col}" stroke-width="{sw}" stroke-linejoin="round" stroke-linecap="round"/>
        </svg>"""
        if tail == "down-right":
            return f"""
        <svg class="b-tail b-tail-dr" width="28" height="22" viewBox="0 0 28 22">
          <path d="M 6,0 L 26,20 L 22,0 Z" fill="{fill_col}"/>
          <path d="M 6,2 L 26,20 L 22,2" fill="none" stroke="{border_col}" stroke-width="{sw}" stroke-linejoin="round" stroke-linecap="round"/>
        </svg>"""
        if tail == "down-center":
            return f"""
        <svg class="b-tail b-tail-dc" width="28" height="22" viewBox="0 0 28 22">
          <path d="M 5,0 L 14,20 L 23,0 Z" fill="{fill_col}"/>
          <path d="M 5,2 L 14,20 L 23,2" fill="none" stroke="{border_col}" stroke-width="{sw}" stroke-linejoin="round" stroke-linecap="round"/>
        </svg>"""

    if tail == "down-left":
        return f"""
        <svg class="b-tail b-tail-dl" width="26" height="20" viewBox="0 0 26 20">
          <path d="M 6,0 L 2,18 L 22,0 Z" fill="{fill_col}"/>
          <path d="M 6,0 L 2,18 L 22,0" fill="none" stroke="{border_col}" stroke-width="{sw}" stroke-linejoin="round" stroke-linecap="round"/>
        </svg>"""
    if tail == "down-right":
        return f"""
        <svg class="b-tail b-tail-dr" width="26" height="20" viewBox="0 0 26 20">
          <path d="M 4,0 L 24,18 L 20,0 Z" fill="{fill_col}"/>
          <path d="M 4,0 L 24,18 L 20,0" fill="none" stroke="{border_col}" stroke-width="{sw}" stroke-linejoin="round" stroke-linecap="round"/>
        </svg>"""
    if tail == "down-center":
        return f"""
        <svg class="b-tail b-tail-dc" width="26" height="20" viewBox="0 0 26 20">
          <path d="M 4,0 L 13,18 L 22,0 Z" fill="{fill_col}"/>
          <path d="M 4,0 L 13,18 L 22,0" fill="none" stroke="{border_col}" stroke-width="{sw}" stroke-linejoin="round" stroke-linecap="round"/>
        </svg>"""
    if tail == "right":
        return f"""
        <svg class="b-tail b-tail-r" width="22" height="22" viewBox="0 0 22 22">
          <path d="M 0,4 L 20,12 L 0,18 Z" fill="{fill_col}"/>
          <path d="M 0,4 L 20,12 L 0,18" fill="none" stroke="{border_col}" stroke-width="{sw}" stroke-linejoin="round" stroke-linecap="round"/>
        </svg>"""
    if tail == "left":
        return f"""
        <svg class="b-tail b-tail-l" width="22" height="22" viewBox="0 0 22 22">
          <path d="M 22,4 L 2,12 L 22,18 Z" fill="{fill_col}"/>
          <path d="M 22,4 L 2,12 L 22,18" fill="none" stroke="{border_col}" stroke-width="{sw}" stroke-linejoin="round" stroke-linecap="round"/>
        </svg>"""
    raise ValueError(f"Unsupported tail direction: {tail!r}")


def speech_bubble(
    text: str,
    speaker: str,
    x_in: float,
    y_in: float,
    max_w_in: float = 4.2,
    tail: str = "down-left",
    font_pt: float = 20.5,
    *,
    align: str = "left",
    night: bool = False,
    bold: bool = False,
    highlight_words: Sequence[str] = (),
    highlight_class: str = "sbw-word",
    border_color: str | None = None,
    fill_color: str | None = None,
    border_width_pt: float | None = None,
    radius_pt: float | None = None,
    stroke_width: float = 2.4,
    tail_x_in: float | None = None,
    tail_style: str = "compact",
    extra_class: str = "",
) -> str:
    """Render an HTML/SVG vector speech bubble positioned in canonical spread inches."""
    border_col = border_color or DEFAULT_SPEAKER_BORDERS.get(speaker, "#2F5D8C")
    fill_col = fill_color or ("#FAF6EE" if night else "#FDFBF7")

    classes = ["bubble", f"bubble-{speaker}"]
    if night:
        classes.append("bubble-night")
    if bold:
        classes.append("b-bold")
    if extra_class:
        classes.append(extra_class)
    cls = " ".join(classes)

    tail_svg = _tail_svg(
        tail=tail,
        fill_col=fill_col,
        border_col=border_col,
        stroke_width=stroke_width,
        tail_style=tail_style,
        tail_x_in=tail_x_in,
        x_in=x_in,
    )

    style_parts = [
        f"left:{x_in:.3f}in",
        f"top:{y_in:.3f}in",
        f"max-width:{max_w_in:.3f}in",
        f"background:{fill_col}",
        f"border-color:{border_col}",
        f"font-size:{font_pt:.1f}pt",
        f"text-align:{align}",
    ]
    if border_width_pt is not None:
        style_parts.append(f"border-width:{border_width_pt:g}pt")
    if radius_pt is not None:
        style_parts.append(f"border-radius:{radius_pt:g}pt")
    style_attr = "; ".join(style_parts) + ";"

    body_html = style_text(
        text,
        highlight_words=highlight_words,
        highlight_class=highlight_class,
    )
    return f"""
    <div class="{cls}" style="{style_attr}">
      <div class="b-text">{body_html}</div>
      {tail_svg}
    </div>"""
