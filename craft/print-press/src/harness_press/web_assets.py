"""Poppler-to-WebP reader asset pipeline and 1200x630 Open Graph card builder."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

RGB = tuple[int, int, int]
RGBA = tuple[int, int, int, int]


def find_poppler_tool(name: str) -> str:
    """Locate a Poppler binary, preferring Homebrew before PATH."""
    for candidate in (f"/opt/homebrew/bin/{name}", shutil.which(name)):
        if candidate and os.path.exists(candidate):
            return candidate
    raise FileNotFoundError(f"{name} not found (install poppler)")


def _natural_key(name: str) -> list[int | str]:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name)]


def _swap_dir_cleanly(staged_dir: str, target_dir: str) -> None:
    """Atomically swap a newly built directory into place so stale files never linger."""
    parent = os.path.dirname(os.path.abspath(target_dir))
    os.makedirs(parent, exist_ok=True)
    backup_dir: str | None = None
    if os.path.exists(target_dir):
        backup_dir = tempfile.mkdtemp(prefix=".swap_old_", dir=parent)
        os.rmdir(backup_dir)
        os.rename(target_dir, backup_dir)
    try:
        os.rename(staged_dir, target_dir)
    except BaseException:
        if backup_dir and os.path.exists(backup_dir) and not os.path.exists(target_dir):
            os.rename(backup_dir, target_dir)
        raise
    if backup_dir and os.path.exists(backup_dir):
        shutil.rmtree(backup_dir)


@dataclass(frozen=True)
class WebAssetConfig:
    """Resolution, sizing, and WebP compression settings for web reader builds."""

    reader_dpi: int = 150
    lulu_dpi: int = 150
    panoramic_width: int = 1840
    single_spread_width: int = 980
    panoramic_ratio_threshold: float = 1.4
    spread_quality: int = 85
    thumb_height: int = 120
    thumb_quality: int = 80
    page_size: tuple[int, int] = (1040, 1040)
    page_quality: int = 85
    webp_method: int = 6
    trim_w_in: float = 8.5
    trim_h_in: float = 8.5
    bleed_in: float = 0.125


def build_book_web_assets(
    reader_pdf: str | os.PathLike[str],
    lulu_pdf: str | os.PathLike[str],
    out_base: str | os.PathLike[str],
    *,
    expected_spreads: int | None = None,
    expected_interior: int | None = None,
    config: WebAssetConfig = WebAssetConfig(),
    pdftoppm: str | None = None,
) -> dict[str, Any]:
    """Render spreads, thumbnails, and bleed-trimmed solo WebP pages with clean directory staging."""
    tool = pdftoppm or find_poppler_tool("pdftoppm")
    out_root = os.path.abspath(os.fspath(out_base))
    os.makedirs(out_root, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="press_web_") as tmpdir:
        spread_prefix = os.path.join(tmpdir, "spread")
        subprocess.run(
            [tool, "-png", "-r", str(config.reader_dpi), os.fspath(reader_pdf), spread_prefix],
            check=True,
        )
        rendered_spreads = sorted(
            (f for f in os.listdir(tmpdir) if f.startswith("spread-") and f.endswith(".png")),
            key=_natural_key,
        )
        if expected_spreads is not None and len(rendered_spreads) != expected_spreads:
            raise RuntimeError(
                f"Expected {expected_spreads} reader spread pages, got {len(rendered_spreads)}"
            )
        if not rendered_spreads:
            raise RuntimeError(f"No pages rendered from {reader_pdf}")

        lulu_prefix = os.path.join(tmpdir, "lulu")
        subprocess.run(
            [tool, "-png", "-r", str(config.lulu_dpi), os.fspath(lulu_pdf), lulu_prefix],
            check=True,
        )
        rendered_lulu = sorted(
            (f for f in os.listdir(tmpdir) if f.startswith("lulu-") and f.endswith(".png")),
            key=_natural_key,
        )
        if expected_interior is not None and len(rendered_lulu) != expected_interior:
            raise RuntimeError(
                f"Expected {expected_interior} Lulu interior pages, got {len(rendered_lulu)}"
            )

        staged_spreads = tempfile.mkdtemp(prefix=".stage_spreads_", dir=out_root)
        staged_thumbs = tempfile.mkdtemp(prefix=".stage_thumbs_", dir=out_root)
        staged_pages = tempfile.mkdtemp(prefix=".stage_pages_", dir=out_root)
        try:
            # mkdtemp creates 0700 folders; these are renamed into the published tree as they are.
            for staged in (staged_spreads, staged_thumbs, staged_pages):
                os.chmod(staged, 0o755)
            for idx, fname in enumerate(rendered_spreads):
                im = Image.open(os.path.join(tmpdir, fname)).convert("RGB")
                w, h = im.size
                is_panoramic = w > h * config.panoramic_ratio_threshold
                target_w = config.panoramic_width if is_panoramic else config.single_spread_width
                target_h = int(round(h * (target_w / w)))
                resized = im.resize((target_w, target_h), Image.Resampling.LANCZOS)
                resized.save(
                    os.path.join(staged_spreads, f"s{idx:02d}.webp"),
                    "WEBP",
                    quality=config.spread_quality,
                    method=config.webp_method,
                )

                thumb_w = int(round(w * (config.thumb_height / h)))
                thumb = im.resize((thumb_w, config.thumb_height), Image.Resampling.LANCZOS)
                thumb.save(
                    os.path.join(staged_thumbs, f"t{idx:02d}.webp"),
                    "WEBP",
                    quality=config.thumb_quality,
                    method=config.webp_method,
                )

            cover_front = Image.open(os.path.join(tmpdir, rendered_spreads[0])).convert("RGB")
            cover_front.resize(config.page_size, Image.Resampling.LANCZOS).save(
                os.path.join(staged_pages, "p00.webp"),
                "WEBP",
                quality=config.page_quality,
                method=config.webp_method,
            )

            cover_back = Image.open(os.path.join(tmpdir, rendered_spreads[-1])).convert("RGB")
            cover_back.resize(config.page_size, Image.Resampling.LANCZOS).save(
                os.path.join(staged_pages, f"p{len(rendered_lulu) + 1:02d}.webp"),
                "WEBP",
                quality=config.page_quality,
                method=config.webp_method,
            )

            full_w_in = config.trim_w_in + 2.0 * config.bleed_in
            full_h_in = config.trim_h_in + 2.0 * config.bleed_in
            for page_num, fname in enumerate(rendered_lulu, start=1):
                im = Image.open(os.path.join(tmpdir, fname)).convert("RGB")
                w, h = im.size
                bleed_x = int(round(w * (config.bleed_in / full_w_in)))
                bleed_y = int(round(h * (config.bleed_in / full_h_in)))
                trimmed = im.crop((bleed_x, bleed_y, w - bleed_x, h - bleed_y))
                resized = trimmed.resize(config.page_size, Image.Resampling.LANCZOS)
                resized.save(
                    os.path.join(staged_pages, f"p{page_num:02d}.webp"),
                    "WEBP",
                    quality=config.page_quality,
                    method=config.webp_method,
                )

            _swap_dir_cleanly(staged_spreads, os.path.join(out_root, "spreads"))
            _swap_dir_cleanly(staged_thumbs, os.path.join(out_root, "thumbs"))
            _swap_dir_cleanly(staged_pages, os.path.join(out_root, "pages"))
        except BaseException:
            for d in (staged_spreads, staged_thumbs, staged_pages):
                if os.path.exists(d):
                    shutil.rmtree(d, ignore_errors=True)
            raise

    return {
        "out_base": out_root,
        "spreads": len(rendered_spreads),
        "thumbs": len(rendered_spreads),
        "pages": len(rendered_lulu) + 2,
    }


@dataclass(frozen=True)
class OgTextItem:
    """Single text line drawn onto an Open Graph share card."""

    xy: tuple[int, int]
    text: str
    font_path: str
    font_size: int
    fill: RGB


@dataclass(frozen=True)
class OgGlow:
    """Soft ambient RGBA ellipse blurred behind the card layout."""

    bbox: tuple[int, int, int, int]
    fill: RGBA


@dataclass(frozen=True)
class OgRule:
    """Horizontal accent rule line on an Open Graph share card."""

    start: tuple[int, int]
    end: tuple[int, int]
    fill: RGB
    width: int = 3


def build_og_card(
    cover_image: str | os.PathLike[str] | Image.Image,
    out_path: str | os.PathLike[str],
    *,
    gradient_top: RGB,
    gradient_bottom: RGB,
    text_items: Sequence[OgTextItem],
    glows: Sequence[OgGlow] = (),
    glow_blur: float = 45.0,
    book_size: int = 470,
    book_xy: tuple[int, int] = (665, 80),
    shadow_offset: tuple[int, int] = (10, 16),
    shadow_radius: int = 12,
    shadow_blur: float = 22.0,
    shadow_color: RGBA = (10, 15, 28, 130),
    border_color: RGB | None = (68, 84, 114),
    border_width: int = 1,
    rule: OgRule | None = None,
    size: tuple[int, int] = (1200, 630),
    jpeg_quality: int = 90,
) -> str:
    """Render a 1200x630 Open Graph social share JPEG with framed cover art and typography."""
    w, h = size
    bg = Image.new("RGB", (w, h), gradient_top)
    draw = ImageDraw.Draw(bg)

    for y in range(h):
        t = y / max(1, h - 1)
        r = int(gradient_top[0] + t * (gradient_bottom[0] - gradient_top[0]))
        g = int(gradient_top[1] + t * (gradient_bottom[1] - gradient_top[1]))
        b = int(gradient_top[2] + t * (gradient_bottom[2] - gradient_top[2]))
        draw.line([(0, y), (w, y)], fill=(r, g, b))

    if glows:
        glow_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        gdraw = ImageDraw.Draw(glow_layer)
        for g_item in glows:
            gdraw.ellipse(g_item.bbox, fill=g_item.fill)
        glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(glow_blur))
        bg = Image.alpha_composite(bg.convert("RGBA"), glow_layer).convert("RGB")

    cover = (
        cover_image.convert("RGB")
        if isinstance(cover_image, Image.Image)
        else Image.open(cover_image).convert("RGB")
    )
    cover_res = cover.resize((book_size, book_size), Image.Resampling.LANCZOS)

    bx, by = book_xy
    sx, sy = shadow_offset
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow)
    sdraw.rounded_rectangle(
        (bx + sx, by + sy, bx + book_size + sx, by + book_size + sy),
        radius=shadow_radius,
        fill=shadow_color,
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(shadow_blur))
    bg = Image.alpha_composite(bg.convert("RGBA"), shadow).convert("RGB")
    bg.paste(cover_res, (bx, by))

    draw = ImageDraw.Draw(bg)
    if border_color is not None and border_width > 0:
        draw.rectangle(
            (bx, by, bx + book_size - 1, by + book_size - 1),
            outline=border_color,
            width=border_width,
        )

    if rule is not None:
        draw.line([rule.start, rule.end], fill=rule.fill, width=rule.width)

    font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}
    for item in text_items:
        key = (item.font_path, item.font_size)
        if key not in font_cache:
            font_cache[key] = ImageFont.truetype(item.font_path, item.font_size)
        draw.text(item.xy, item.text, font=font_cache[key], fill=item.fill)

    target = os.path.abspath(os.fspath(out_path))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    bg.save(target, "JPEG", quality=jpeg_quality, optimize=True)
    return target
