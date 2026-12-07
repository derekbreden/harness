"""Shared Lulu Press layout, casewrap, plate prep, web asset, preflight, and diff library."""

from ._deps import missing_module_message

try:
    from .bubbles import speech_bubble, style_text, uri
    from .casewrap import casewrap_data_uri, compose_casewrap_image
    from .diff import DiffReport, PageDiff, diff_pdfs
    from .plates import (
        CREAM_HEX,
        CREAM_RGB,
        erase_box,
        extend_bleed_edges,
        extend_ground_line,
        find_ground_y,
        hex_to_rgb,
        normalize_paper,
        sample_ground_band,
    )
    from .preflight import PreflightReport, preflight_pdf
    from .specs import (
        LULU_85X85_CW_30,
        LULU_85X85_CW_32,
        LULU_85X85_CW_40,
        LULU_9X7_PB_32,
        SPECS,
        BookSpec,
        get_spec,
        list_specs,
        lulu_casewrap_spec,
        lulu_perfect_bound_spec,
    )
    from .weasy_book import (
        SPINE_SHADOW_COMPACT,
        SPINE_SHADOW_WIDE,
        SPREAD_CSS_BASE,
        build_casewrap_cover_html,
        build_lulu_interior_html,
        build_reader_html,
        compile_pdf,
        font_face_css,
        spread_css_base,
    )
    from .web_assets import (
        OgGlow,
        OgRule,
        OgTextItem,
        WebAssetConfig,
        build_book_web_assets,
        build_og_card,
        find_poppler_tool,
    )
except ModuleNotFoundError as exc:
    if (exc.name or "").split(".")[0] == __name__:
        raise
    raise SystemExit(missing_module_message(exc.name)) from None

__all__ = [
    "BookSpec",
    "CREAM_HEX",
    "CREAM_RGB",
    "DiffReport",
    "LULU_85X85_CW_30",
    "LULU_85X85_CW_32",
    "LULU_85X85_CW_40",
    "LULU_9X7_PB_32",
    "OgGlow",
    "OgRule",
    "OgTextItem",
    "PageDiff",
    "PreflightReport",
    "SPECS",
    "SPINE_SHADOW_COMPACT",
    "SPINE_SHADOW_WIDE",
    "SPREAD_CSS_BASE",
    "WebAssetConfig",
    "build_book_web_assets",
    "build_casewrap_cover_html",
    "build_lulu_interior_html",
    "build_og_card",
    "build_reader_html",
    "casewrap_data_uri",
    "compile_pdf",
    "compose_casewrap_image",
    "diff_pdfs",
    "erase_box",
    "extend_bleed_edges",
    "extend_ground_line",
    "find_ground_y",
    "find_poppler_tool",
    "font_face_css",
    "get_spec",
    "hex_to_rgb",
    "list_specs",
    "lulu_casewrap_spec",
    "lulu_perfect_bound_spec",
    "normalize_paper",
    "preflight_pdf",
    "sample_ground_band",
    "speech_bubble",
    "spread_css_base",
    "style_text",
    "uri",
]
