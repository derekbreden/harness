"""Single-source canonical spread to Reader, Lulu Interior, and Casewrap Cover PDF builders."""

from __future__ import annotations

import os
from collections.abc import Sequence

from ._deps import require
from .bubbles import uri
from .specs import BookSpec, LULU_85X85_CW_32

SPINE_SHADOW_COMPACT = """
  .spine-shadow {
    position: absolute;
    left: 8.43in;
    top: 0;
    width: 0.14in;
    height: 8.5in;
    background: linear-gradient(90deg, rgba(20,18,15,0) 0%, rgba(20,18,15,0.07) 48%, rgba(20,18,15,0.11) 50%, rgba(20,18,15,0.06) 54%, rgba(20,18,15,0) 100%);
    pointer-events: none;
    z-index: 30;
  }
"""

SPINE_SHADOW_WIDE = """
  .spine-shadow {
    position: absolute;
    left: 8.26in;
    top: 0;
    width: 0.48in;
    height: 8.5in;
    background: linear-gradient(to right,
      rgba(35,34,32,0) 0%,
      rgba(35,34,32,0.035) 38%,
      rgba(35,34,32,0.085) 50%,
      rgba(35,34,32,0.035) 62%,
      rgba(35,34,32,0) 100%);
    pointer-events: none;
    z-index: 90;
  }
"""


def spread_css_base(spec: BookSpec = LULU_85X85_CW_32, *, background: str = "#FAF6EE") -> str:
    """Generate canonical full-bleed canvas CSS rules matching a Lulu BookSpec."""
    return f"""
  * {{
    box-sizing: border-box;
    margin: 0;
    padding: 0;
  }}
  html, body {{
    background: {background};
    color: #141413;
  }}
  .single-canvas {{
    position: relative;
    width: {spec.interior_w_in:g}in;
    height: {spec.interior_h_in:g}in;
    overflow: hidden;
  }}
  .spread-canvas {{
    position: relative;
    width: {spec.spread_w_in:g}in;
    height: {spec.spread_h_in:g}in;
    overflow: hidden;
  }}
  .bg-full {{
    position: absolute;
    left: 0;
    top: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }}
  .bg-img {{
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    display: block;
  }}
  .half-pane {{
    position: absolute;
    top: 0;
    width: {spec.spine_x_in:g}in;
    height: {spec.spread_h_in:g}in;
    overflow: hidden;
  }}
  .half-left {{
    position: absolute;
    left: 0;
    top: 0;
    width: {spec.spine_x_in:g}in;
    height: {spec.spread_h_in:g}in;
    overflow: hidden;
  }}
  .half-right {{
    position: absolute;
    left: {spec.spine_x_in:g}in;
    top: 0;
    width: {spec.spine_x_in:g}in;
    height: {spec.spread_h_in:g}in;
    overflow: hidden;
  }}
"""


SPREAD_CSS_BASE = spread_css_base(LULU_85X85_CW_32)


def font_face_css(
    family: str,
    font_path: str | os.PathLike[str],
    *,
    weight: str = "400",
    style: str = "normal",
    fmt: str = "truetype",
) -> str:
    """Emit an @font-face CSS block pointing to a verified local font file."""
    return f"""
  @font-face {{
    font-family: '{family}';
    src: url('{uri(font_path)}') format('{fmt}');
    font-weight: {weight};
    font-style: {style};
  }}"""


def _extract_spread_html(spreads: Sequence[str | tuple[str, str]]) -> list[str]:
    out: list[str] = []
    for item in spreads:
        if isinstance(item, tuple):
            out.append(item[1])
        else:
            out.append(item)
    return out


def build_reader_html(
    front_cover_html: str,
    first_page_html: str,
    spreads: Sequence[str | tuple[str, str]],
    last_page_html: str,
    back_cover_html: str,
    *,
    title: str,
    shared_css: str,
    spec: BookSpec = LULU_85X85_CW_32,
    spine_shadow_css: str | None = None,
    extra_css: str = "",
) -> str:
    """Assemble trimmed screen Reader Spreads HTML (single covers/ends + panoramic spreads)."""
    spread_inners = _extract_spread_html(spreads)
    tw, th, bleed = spec.trim_w_in, spec.trim_h_in, spec.bleed_in
    sw_trim = 2.0 * tw

    def wrap_single(inner: str) -> str:
        return f"""
        <section class="r-single-page">
          <div class="trim-shift-single">{inner}</div>
        </section>"""

    def wrap_spread(inner: str) -> str:
        return f"""
        <section class="r-spread-page">
          <div class="trim-shift-spread">{inner}</div>
          <div class="spine-shadow"></div>
        </section>"""

    pages_html = [wrap_single(front_cover_html), wrap_single(first_page_html)]
    for inner in spread_inners:
        pages_html.append(wrap_spread(inner))
    pages_html.append(wrap_single(last_page_html))
    pages_html.append(wrap_single(back_cover_html))

    shadow_css = spine_shadow_css if spine_shadow_css is not None else SPINE_SHADOW_COMPACT

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>{title}</title>
<style>
{shared_css}
  @page single {{ size: {tw:g}in {th:g}in; margin: 0; }}
  @page spread {{ size: {sw_trim:g}in {th:g}in; margin: 0; }}

  .r-single-page {{
    page: single;
    position: relative;
    width: {tw:g}in;
    height: {th:g}in;
    overflow: hidden;
    page-break-after: always;
  }}
  .r-spread-page {{
    page: spread;
    position: relative;
    width: {sw_trim:g}in;
    height: {th:g}in;
    overflow: hidden;
    page-break-after: always;
  }}
  .r-single-page:last-child, .r-spread-page:last-child {{
    page-break-after: auto;
  }}
  .trim-shift-single {{
    position: absolute;
    left: -{bleed:g}in;
    top: -{bleed:g}in;
    width: {spec.interior_w_in:g}in;
    height: {spec.interior_h_in:g}in;
  }}
  .trim-shift-spread {{
    position: absolute;
    left: -{bleed:g}in;
    top: -{bleed:g}in;
    width: {spec.spread_w_in:g}in;
    height: {spec.spread_h_in:g}in;
  }}
{shadow_css}
{extra_css}
</style>
</head>
<body>
{"".join(pages_html)}
</body>
</html>"""


def build_lulu_interior_html(
    first_page_html: str,
    spreads: Sequence[str | tuple[str, str]],
    last_page_html: str,
    *,
    title: str,
    shared_css: str,
    spec: BookSpec = LULU_85X85_CW_32,
    expected_pages: int | None = None,
    extra_css: str = "",
) -> str:
    """Assemble full-bleed single-page Lulu Press interior HTML from canonical spreads."""
    spread_inners = _extract_spread_html(spreads)
    pages = [f'<section class="lulu-page">{first_page_html}</section>']
    for inner in spread_inners:
        pages.append(f'<section class="lulu-page"><div class="clip-left">{inner}</div></section>')
        pages.append(f'<section class="lulu-page"><div class="clip-right">{inner}</div></section>')
    pages.append(f'<section class="lulu-page">{last_page_html}</section>')

    target_pages = expected_pages if expected_pages is not None else spec.pages
    if len(pages) != target_pages:
        raise ValueError(f"Expected {target_pages} Lulu interior pages, got {len(pages)}")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>{title}</title>
<style>
{shared_css}
  @page {{ size: {spec.interior_w_in:g}in {spec.interior_h_in:g}in; margin: 0; }}
  .lulu-page {{
    position: relative;
    width: {spec.interior_w_in:g}in;
    height: {spec.interior_h_in:g}in;
    overflow: hidden;
    page-break-after: always;
  }}
  .lulu-page:last-child {{
    page-break-after: auto;
  }}
  .clip-left {{
    position: absolute;
    left: 0;
    top: 0;
    width: {spec.spread_w_in:g}in;
    height: {spec.spread_h_in:g}in;
  }}
  .clip-right {{
    position: absolute;
    left: -{spec.trim_w_in:g}in;
    top: 0;
    width: {spec.spread_w_in:g}in;
    height: {spec.spread_h_in:g}in;
  }}
{extra_css}
</style>
</head>
<body>
{"".join(pages)}
</body>
</html>"""


def build_casewrap_cover_html(
    back_html: str,
    front_html: str,
    *,
    title: str,
    shared_css: str,
    spec: BookSpec = LULU_85X85_CW_32,
    wrap_uri: str | None = None,
    background: str = "#FAF6EE",
    extra_css: str = "",
) -> str:
    """Assemble 1-page Lulu Press Hardcover Casewrap cover HTML with optional raster wrap."""
    bg_img_html = f'<img class="cw-bg" src="{wrap_uri}"/>' if wrap_uri else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>{title}</title>
<style>
{shared_css}
  @page {{ size: {spec.cover_w_in:g}in {spec.cover_h_in:g}in; margin: 0; }}
  .lulu-casewrap {{
    position: relative;
    width: {spec.cover_w_in:g}in;
    height: {spec.cover_h_in:g}in;
    overflow: hidden;
    background: {background};
  }}
  .cw-bg {{
    position: absolute;
    inset: 0;
    width: {spec.cover_w_in:g}in;
    height: {spec.cover_h_in:g}in;
    display: block;
  }}
  .cw-back {{
    position: absolute;
    left: {spec.cover_panel_x_back_in:g}in;
    top: {spec.cover_panel_y_in:g}in;
    width: {spec.interior_w_in:g}in;
    height: {spec.interior_h_in:g}in;
  }}
  .cw-front {{
    position: absolute;
    left: {spec.cover_panel_x_front_in:g}in;
    top: {spec.cover_panel_y_in:g}in;
    width: {spec.interior_w_in:g}in;
    height: {spec.interior_h_in:g}in;
  }}
{extra_css}
</style>
</head>
<body>
  <section class="lulu-casewrap">
    {bg_img_html}
    <div class="cw-back">{back_html}</div>
    <div class="cw-front">{front_html}</div>
  </section>
</body>
</html>"""


def compile_pdf(
    html_str: str,
    out_path: str | os.PathLike[str],
    *,
    base_url: str | os.PathLike[str] | None = None,
) -> int:
    """Render an HTML document to a print-ready PDF via WeasyPrint and return byte size."""
    HTML = require("weasyprint").HTML

    target = os.fspath(out_path)
    parent = os.path.dirname(os.path.abspath(target))
    os.makedirs(parent, exist_ok=True)
    HTML(string=html_str, base_url=os.fspath(base_url) if base_url is not None else None).write_pdf(target)
    return os.path.getsize(target)
