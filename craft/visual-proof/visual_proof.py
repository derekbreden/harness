#!/usr/bin/env python3
"""Universal visual verification bench emitting labeled PNG proof sheets and JSON metrics."""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageCms, ImageDraw, ImageFilter, ImageFont
from scipy.ndimage import uniform_filter

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".gif"}
ICON_LADDER_SIZES = (180, 64, 48, 32, 16)

BG_DARK = (24, 26, 31)
CARD_BG = (34, 38, 46)
HEADER_BG = (15, 20, 28)
BORDER_SUBTLE = (62, 68, 82)
TEXT_LIGHT = (241, 245, 249)
TEXT_MUTED = (156, 163, 175)
ACCENT_RED = (239, 68, 68)
ACCENT_AMBER = (245, 158, 11)
ACCENT_MAGENTA = (232, 62, 140)
ACCENT_CYAN = (34, 211, 238)
ACCENT_GREEN = (34, 197, 94)

CROP_COLORS = [
    (34, 211, 238),
    (245, 158, 11),
    (232, 62, 140),
    (34, 197, 94),
    (168, 85, 247),
    (239, 68, 68),
    (59, 130, 246),
    (234, 179, 8),
    (20, 184, 166),
]

FONT_CANDIDATES = (
    "/System/Library/Fonts/Menlo.ttc",
    "/System/Library/Fonts/HelveticaNeue.ttc",
    "/System/Library/Fonts/SFNS.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
)
SRGB_ICC = "/System/Library/ColorSync/Profiles/sRGB Profile.icc"
EXIT_GATE_FAILED = 2


class ProofError(Exception):
    """Raised on invalid CLI arguments, unreadable inputs, or external tool errors."""


def load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in FONT_CANDIDATES:
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size=size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def natural_key(text: str) -> list[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


def run_cmd(cmd: list[str], tool_name: str) -> str:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise ProofError(f"required command not found: {tool_name}") from exc
    if proc.returncode != 0:
        raise ProofError(f"{tool_name} failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc.stdout


def text_size(draw: ImageDraw.ImageDraw, text: str, font: Any) -> tuple[int, int]:
    box = draw.textbbox((0, 0), text, font=font)
    return box[2] - box[0], box[3] - box[1]


def fit_text(draw: ImageDraw.ImageDraw, text: str, font: Any, max_w: int) -> str:
    if max_w <= 16:
        return ""
    if text_size(draw, text, font)[0] <= max_w:
        return text
    ellipsis = "..."
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if text_size(draw, text[:mid] + ellipsis, font)[0] <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + ellipsis


def draw_tag(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    text: str,
    font: Any,
    bg: tuple[int, ...],
    fg: tuple[int, ...] = (255, 255, 255),
    pad_x: int = 6,
    pad_y: int = 3,
) -> tuple[int, int, int, int]:
    tw, th = text_size(draw, text, font)
    x, y = xy
    box = (x, y, x + tw + 2 * pad_x, y + th + 2 * pad_y)
    draw.rectangle(box, fill=bg)
    draw.text((x + pad_x, y + pad_y - 1), text, fill=fg, font=font)
    return box


def draw_dashed_line(
    draw: ImageDraw.ImageDraw,
    p0: tuple[float, float],
    p1: tuple[float, float],
    color: tuple[int, ...],
    width: int = 2,
    dash: int = 10,
    gap: int = 6,
) -> None:
    x0, y0 = p0
    x1, y1 = p1
    dist = math.hypot(x1 - x0, y1 - y0)
    if dist < 1:
        return
    dx, dy = (x1 - x0) / dist, (y1 - y0) / dist
    pos = 0.0
    step = dash + gap
    while pos < dist:
        end = min(pos + dash, dist)
        draw.line(
            [(x0 + dx * pos, y0 + dy * pos), (x0 + dx * end, y0 + dy * end)],
            fill=color,
            width=width,
        )
        pos += step


def draw_dashed_rect(
    draw: ImageDraw.ImageDraw,
    box: tuple[float, float, float, float],
    color: tuple[int, ...],
    width: int = 2,
    dash: int = 10,
    gap: int = 6,
) -> None:
    x0, y0, x1, y1 = box
    draw_dashed_line(draw, (x0, y0), (x1, y0), color, width, dash, gap)
    draw_dashed_line(draw, (x1, y0), (x1, y1), color, width, dash, gap)
    draw_dashed_line(draw, (x1, y1), (x0, y1), color, width, dash, gap)
    draw_dashed_line(draw, (x0, y1), (x0, y0), color, width, dash, gap)


def rec709_luma(img: Image.Image) -> np.ndarray:
    arr = np.asarray(img.convert("RGB"), dtype=np.float32)
    return 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]


def resize_contain(img: Image.Image, max_w: int, max_h: int) -> Image.Image:
    w, h = img.size
    scale = min(max_w / max(w, 1), max_h / max(h, 1))
    nw = max(1, int(round(w * scale)))
    nh = max(1, int(round(h * scale)))
    if (nw, nh) == (w, h):
        return img.copy()
    return img.resize((nw, nh), Image.Resampling.LANCZOS)


def parse_page_spec(spec: str | None, total_pages: int) -> list[int]:
    if not spec:
        return list(range(1, total_pages + 1))
    pages: set[int] = set()
    for part in spec.split(","):
        tok = part.strip()
        if not tok:
            continue
        if "-" in tok:
            a_str, b_str = tok.split("-", 1)
            a, b = int(a_str), int(b_str)
            if a <= 0 or b < a or b > total_pages:
                raise ProofError(f"page range {tok!r} out of bounds 1..{total_pages}")
            pages.update(range(a, b + 1))
        else:
            p = int(tok)
            if p <= 0 or p > total_pages:
                raise ProofError(f"page {p} out of bounds 1..{total_pages}")
            pages.add(p)
    if not pages:
        raise ProofError("empty page selection")
    return sorted(pages)


def pdf_page_count(pdf_path: Path) -> int:
    info = run_cmd(["pdfinfo", str(pdf_path)], "pdfinfo")
    match = re.search(r"^Pages:\s+(\d+)", info, re.MULTILINE)
    if not match:
        raise ProofError(f"pdfinfo could not read page count for {pdf_path}")
    return int(match.group(1))


def render_pdf_page_rgb(pdf_path: Path, page: int, dpi: int, tmp_dir: Path) -> Image.Image:
    prefix = tmp_dir / f"p{page:04d}"
    run_cmd(
        [
            "pdftoppm",
            "-f",
            str(page),
            "-l",
            str(page),
            "-cropbox",
            "-r",
            str(dpi),
            "-png",
            "-singlefile",
            str(pdf_path),
            str(prefix),
        ],
        "pdftoppm",
    )
    with Image.open(f"{prefix}.png") as im:
        return im.convert("RGB")


def render_pdf_page_cmyk(pdf_path: Path, page: int, dpi: int, tmp_dir: Path) -> np.ndarray:
    prefix = tmp_dir / f"cmyk_p{page:04d}"
    run_cmd(
        [
            "pdftoppm",
            "-f",
            str(page),
            "-l",
            str(page),
            "-cropbox",
            "-r",
            str(dpi),
            "-jpegcmyk",
            "-singlefile",
            str(pdf_path),
            str(prefix),
        ],
        "pdftoppm",
    )
    with Image.open(f"{prefix}.jpg") as im:
        if im.mode != "CMYK":
            im = im.convert("CMYK")
        return np.asarray(im, dtype=np.float32)


def load_image_items(
    paths: list[Path],
    dpi: int = 150,
    page: int | None = None,
) -> list[tuple[str, str, Image.Image]]:
    items: list[tuple[str, str, Image.Image]] = []
    with tempfile.TemporaryDirectory(prefix="visual_proof_pdf_") as td:
        tmp = Path(td)
        for raw in paths:
            p = raw.expanduser()
            if not p.exists():
                raise ProofError(f"input does not exist: {raw}")
            if p.is_dir():
                found = sorted(
                    [f for f in p.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_EXTS],
                    key=lambda x: natural_key(x.name),
                )
                for f in found:
                    with Image.open(f) as im:
                        items.append((f.name, str(f.resolve()), im.convert("RGB")))
            elif p.suffix.lower() == ".pdf":
                count = pdf_page_count(p)
                pages = [page] if page is not None else list(range(1, count + 1))
                for pg in pages:
                    if pg < 1 or pg > count:
                        raise ProofError(f"page {pg} out of bounds for {p} ({count} pages)")
                    img = render_pdf_page_rgb(p, pg, dpi, tmp)
                    items.append((f"{p.name} p{pg}", str(p.resolve()), img))
            elif p.suffix.lower() in IMAGE_EXTS:
                with Image.open(p) as im:
                    items.append((p.name, str(p.resolve()), im.convert("RGB")))
            else:
                raise ProofError(f"unsupported input file type: {p}")
    if not items:
        raise ProofError("no supported images or PDF pages found in inputs")
    return items


def compose_labeled_grid(
    tiles: list[tuple[Image.Image, str, str]],
    cols: int,
    cell_w: int,
    cell_h: int | None = None,
    title: str | None = None,
    pad: int = 14,
    label_h: int = 38,
    exact_size: bool = False,
) -> Image.Image:
    count = len(tiles)
    cols = max(1, min(cols, count))
    rows = math.ceil(count / cols)

    if exact_size:
        fitted = [t[0].convert("RGB") for t in tiles]
        box_w = max(im.width for im in fitted)
        box_h = max(im.height for im in fitted)
    else:
        max_h_cap = cell_h if cell_h is not None else int(cell_w * 1.45)
        fitted = [resize_contain(t[0].convert("RGB"), cell_w, max_h_cap) for t in tiles]
        box_w = cell_w
        box_h = max(im.height for im in fitted)

    title_h = 44 if title else 0
    card_w = box_w + 16
    card_h = box_h + label_h + 16
    canvas_w = pad + cols * (card_w + pad)
    canvas_h = title_h + pad + rows * (card_h + pad)

    canvas = Image.new("RGB", (canvas_w, canvas_h), BG_DARK)
    draw = ImageDraw.Draw(canvas)
    label_font = load_font(12)
    sub_font = load_font(11)

    if title:
        title_font = load_font(12)
        for sz in (17, 14, 12):
            cand = load_font(sz)
            if text_size(draw, title, cand)[0] <= canvas_w - 2 * pad:
                title_font = cand
                break
        _, th = text_size(draw, title, title_font)
        draw.rectangle((0, 0, canvas_w, title_h), fill=HEADER_BG)
        draw.text((pad, max(6, (title_h - th) // 2)), fit_text(draw, title, title_font, canvas_w - 2 * pad), fill=TEXT_LIGHT, font=title_font)

    for idx, (img, primary, secondary) in enumerate(zip(fitted, [t[1] for t in tiles], [t[2] for t in tiles])):
        r, c = divmod(idx, cols)
        x = pad + c * (card_w + pad)
        y = title_h + pad + r * (card_h + pad)
        draw.rectangle((x, y, x + card_w, y + card_h), fill=CARD_BG, outline=BORDER_SUBTLE, width=1)
        ix = x + 8 + (box_w - img.width) // 2
        iy = y + 8 + (box_h - img.height) // 2
        canvas.paste(img, (ix, iy))
        ty = y + 8 + box_h + 4
        draw.text((x + 8, ty), fit_text(draw, primary, label_font, card_w - 16), fill=TEXT_LIGHT, font=label_font)
        if secondary:
            draw.text((x + 8, ty + 16), fit_text(draw, secondary, sub_font, card_w - 16), fill=TEXT_MUTED, font=sub_font)
    return canvas


def overlay_yt_thumb(img: Image.Image) -> Image.Image:
    base = img.convert("RGBA")
    ov = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(ov)
    w, h = base.size
    x0, y0 = int(round(w * 0.77)), int(round(h * 0.79))
    x1, y1 = int(round(w * 0.975)), int(round(h * 0.96))
    draw.rectangle((x0, y0, x1, y1), fill=(239, 68, 68, 120), outline=(255, 255, 255, 235), width=max(1, w // 220))
    if w >= 220:
        f = load_font(max(10, min(16, w // 32)))
        tw, th = text_size(draw, "00:00 PILL", f)
        tx = x0 + max(2, (x1 - x0 - tw) // 2)
        ty = y0 + max(1, (y1 - y0 - th) // 2)
        draw.text((tx, ty), "00:00 PILL", fill=(255, 255, 255, 245), font=f)
    return Image.alpha_composite(base, ov).convert("RGB")


def overlay_yt_banner(img: Image.Image) -> Image.Image:
    base = img.convert("RGBA")
    ov = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(ov)
    w, h = base.size
    # Canonical 2560x1440 YouTube channel art bands
    band_top = int(round(h * (1440 - 423) / (2 * 1440)))
    band_bot = int(round(h * (1440 + 423) / (2 * 1440)))
    safe_left = int(round(w * (2560 - 1546) / (2 * 2560)))
    safe_right = int(round(w * (2560 + 1546) / (2 * 2560)))
    lw = max(2, w // 320)
    f = load_font(max(10, min(15, w // 42)))

    # Tint non-desktop TV regions subtly
    draw.rectangle((0, 0, w, band_top), fill=(34, 211, 238, 35))
    draw.rectangle((0, band_bot, w, h), fill=(34, 211, 238, 35))
    # Tint desktop-only wings
    draw.rectangle((0, band_top, safe_left, band_bot), fill=(245, 158, 11, 45))
    draw.rectangle((safe_right, band_top, w, band_bot), fill=(245, 158, 11, 45))
    # Borders
    draw.rectangle((1, 1, w - 2, h - 2), outline=(34, 211, 238, 220), width=lw)
    draw_dashed_rect(draw, (1, band_top, w - 2, band_bot), (245, 158, 11, 240), width=lw)
    draw.rectangle((safe_left, band_top, safe_right, band_bot), outline=(34, 197, 94, 245), width=lw + 1)

    draw_tag(draw, (8, 8), "TV 2560x1440", f, (14, 116, 144, 220))
    draw_tag(draw, (8, max(28, band_top + 6)), "DESKTOP 2560x423", f, (180, 83, 9, 220))
    draw_tag(draw, (safe_left + 6, band_top + 6), "SAFE 1546x423", f, (21, 128, 61, 230))
    return Image.alpha_composite(base, ov).convert("RGB")


def center_square(img: Image.Image) -> Image.Image:
    w, h = img.size
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    return img.crop((left, top, left + side, top + side))


def render_circle_mask_sheet(items: list[tuple[str, str, Image.Image]], diameter: int = 200) -> Image.Image:
    pad = 16
    row_h = diameter + 44
    title_h = 44
    col_w = diameter * 2 + 48
    cols = min(len(items), 2)
    rows = math.ceil(len(items) / cols)
    canvas = Image.new("RGB", (pad + cols * (col_w + pad), title_h + pad + rows * (row_h + pad)), BG_DARK)
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, 0, canvas.width, title_h), fill=HEADER_BG)
    draw.text((pad, 12), f"Circle Mask Preview ({diameter}px on Light & Dark)", fill=TEXT_LIGHT, font=load_font(16))

    # Supersampled antialiased circular alpha mask
    hi = diameter * 4
    mask_hi = Image.new("L", (hi, hi), 0)
    ImageDraw.Draw(mask_hi).ellipse((0, 0, hi - 1, hi - 1), fill=255)
    mask = mask_hi.resize((diameter, diameter), Image.Resampling.LANCZOS)
    lbl_font = load_font(12)

    for idx, (name, _, img) in enumerate(items):
        r, c = divmod(idx, cols)
        x = pad + c * (col_w + pad)
        y = title_h + pad + r * (row_h + pad)
        sq = center_square(img).resize((diameter, diameter), Image.Resampling.LANCZOS)
        # Light and dark half-cards
        half_w = col_w // 2
        draw.rectangle((x, y, x + half_w, y + diameter + 20), fill=(248, 250, 252))
        draw.rectangle((x + half_w, y, x + col_w, y + diameter + 20), fill=(15, 17, 22))
        draw.rectangle((x, y, x + col_w, y + row_h), outline=BORDER_SUBTLE, width=1)
        lx = x + (half_w - diameter) // 2
        dx = x + half_w + (half_w - diameter) // 2
        cy = y + 10
        canvas.paste(sq, (lx, cy), mask)
        canvas.paste(sq, (dx, cy), mask)
        draw.ellipse((lx, cy, lx + diameter - 1, cy + diameter - 1), outline=(203, 213, 225), width=1)
        draw.ellipse((dx, cy, dx + diameter - 1, cy + diameter - 1), outline=(71, 85, 105), width=1)
        draw.rectangle((x + 1, y + diameter + 20, x + col_w - 1, y + row_h - 1), fill=CARD_BG)
        draw.text((x + 10, y + diameter + 25), fit_text(draw, name, lbl_font, col_w - 20), fill=TEXT_LIGHT, font=lbl_font)
    return canvas


def render_icon_ladder_sheet(items: list[tuple[str, str, Image.Image]]) -> Image.Image:
    pad = 16
    gap = 20
    title_h = 44
    strip_w = sum(ICON_LADDER_SIZES) + gap * (len(ICON_LADDER_SIZES) + 1)
    pair_w = strip_w * 2 + 24
    row_h = max(ICON_LADDER_SIZES) + 56
    canvas_w = pair_w + 2 * pad
    canvas_h = title_h + pad + len(items) * (row_h + pad)

    canvas = Image.new("RGB", (canvas_w, canvas_h), BG_DARK)
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, 0, canvas_w, title_h), fill=HEADER_BG)
    sizes_str = "/".join(str(s) for s in ICON_LADDER_SIZES)
    draw.text((pad, 12), f"Icon Legibility Ladder ({sizes_str} px on Light & Dark)", fill=TEXT_LIGHT, font=load_font(16))

    lbl_font = load_font(12)
    sz_font = load_font(11)
    for idx, (name, _, img) in enumerate(items):
        sq = center_square(img)
        y = title_h + pad + idx * (row_h + pad)
        draw.rectangle((pad, y, canvas_w - pad, y + row_h), fill=CARD_BG, outline=BORDER_SUBTLE, width=1)
        draw.text((pad + 10, y + 6), fit_text(draw, name, lbl_font, canvas_w - 2 * pad - 20), fill=TEXT_LIGHT, font=lbl_font)

        strip_y = y + 26
        strip_h = row_h - 32
        for side_idx, (bg_col, txt_col) in enumerate([((248, 250, 252), (30, 41, 59)), ((15, 17, 22), (203, 213, 225))]):
            sx0 = pad + 8 + side_idx * (strip_w + 8)
            draw.rectangle((sx0, strip_y, sx0 + strip_w, strip_y + strip_h), fill=bg_col)
            cx = sx0 + gap
            for sz in ICON_LADDER_SIZES:
                icon = sq.resize((sz, sz), Image.Resampling.LANCZOS)
                iy = strip_y + (max(ICON_LADDER_SIZES) - sz) // 2 + 6
                canvas.paste(icon, (cx, iy))
                tag = f"{sz}px"
                tw, _ = text_size(draw, tag, sz_font)
                draw.text((cx + max(0, (sz - tw) // 2), strip_y + max(ICON_LADDER_SIZES) + 10), tag, fill=txt_col, font=sz_font)
                cx += sz + gap
    return canvas


def heat_diff_image(
    before: Image.Image,
    after: Image.Image,
    amplify: float = 5.0,
    threshold: int = 0,
) -> tuple[Image.Image, dict[str, Any]]:
    b_rgb = before.convert("RGB")
    a_rgb = after.convert("RGB")
    size_mismatch = b_rgb.size != a_rgb.size
    w = max(b_rgb.width, a_rgb.width)
    h = max(b_rgb.height, a_rgb.height)
    if size_mismatch:
        b_pad = Image.new("RGB", (w, h), (0, 0, 0))
        a_pad = Image.new("RGB", (w, h), (0, 0, 0))
        b_pad.paste(b_rgb, (0, 0))
        a_pad.paste(a_rgb, (0, 0))
        b_rgb, a_rgb = b_pad, a_pad

    b_arr = np.asarray(b_rgb, dtype=np.float32)
    a_arr = np.asarray(a_rgb, dtype=np.float32)
    abs_diff = np.abs(a_arr - b_arr)
    max_ch_diff = abs_diff.max(axis=2)

    changed_mask = max_ch_diff > float(threshold)
    changed_pct = float(changed_mask.mean() * 100.0)
    max_delta = float(abs_diff.max())
    mean_abs_delta = float(abs_diff.mean())

    # Dimmed Rec.709 grayscale context for unchanged regions
    gray = 0.2126 * a_arr[:, :, 0] + 0.7152 * a_arr[:, :, 1] + 0.0722 * a_arr[:, :, 2]
    base = np.stack([gray * 0.22, gray * 0.23, gray * 0.26], axis=2)

    # 4-stop thermal palette on amplified diff magnitude
    t = np.clip((max_ch_diff * amplify) / 255.0, 0.0, 1.0)
    heat = np.zeros_like(base)
    seg1 = t <= 0.33
    seg2 = (t > 0.33) & (t <= 0.66)
    seg3 = t > 0.66

    u1 = t[seg1] / 0.33
    heat[seg1, 0] = 20 * (1 - u1) + 0 * u1
    heat[seg1, 1] = 60 * (1 - u1) + 220 * u1
    heat[seg1, 2] = 220 * (1 - u1) + 255 * u1

    u2 = (t[seg2] - 0.33) / 0.33
    heat[seg2, 0] = 0 * (1 - u2) + 255 * u2
    heat[seg2, 1] = 220 * (1 - u2) + 235 * u2
    heat[seg2, 2] = 255 * (1 - u2) + 40 * u2

    u3 = (t[seg3] - 0.66) / 0.34
    heat[seg3, 0] = 255.0
    heat[seg3, 1] = 235 * (1 - u3) + 25 * u3
    heat[seg3, 2] = 40 * (1 - u3) + 90 * u3

    out = np.where(changed_mask[:, :, None], heat, base)
    diff_img = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), mode="RGB")

    metrics = {
        "width": w,
        "height": h,
        "size_mismatch": size_mismatch,
        "before_size": list(before.size),
        "after_size": list(after.size),
        "changed_pct": round(changed_pct, 4),
        "max_delta": round(max_delta, 4),
        "mean_abs_delta": round(mean_abs_delta, 4),
        "threshold": threshold,
        "amplify": amplify,
    }
    return diff_img, metrics


def render_diff_row(
    before: Image.Image,
    after: Image.Image,
    diff_img: Image.Image,
    metrics: dict[str, Any],
    row_title: str,
    panel_w: int = 420,
    stripe_color: tuple[int, int, int] | None = None,
) -> Image.Image:
    pad = 12
    header_h = 34
    sub_h = 22
    panels = [resize_contain(im, panel_w, int(panel_w * 1.4)) for im in (before, after, diff_img)]
    pw = max(p.width for p in panels)
    ph = max(p.height for p in panels)
    row_w = pad + 3 * (pw + pad)
    row_h = header_h + sub_h + ph + pad * 2

    canvas = Image.new("RGB", (row_w, row_h), CARD_BG)
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, 0, row_w, header_h), fill=HEADER_BG)

    status_color = (
        stripe_color
        if stripe_color is not None
        else (ACCENT_GREEN if metrics["changed_pct"] == 0 else ACCENT_AMBER if metrics["changed_pct"] < 5 else ACCENT_RED)
    )
    stat_line = (
        f"{row_title}  |  changed: {metrics['changed_pct']:.2f}%  "
        f"max_delta: {metrics['max_delta']:.1f}  mean_abs: {metrics['mean_abs_delta']:.2f}"
    )
    if metrics["size_mismatch"]:
        stat_line += f"  [SIZE MISMATCH {metrics['before_size']} vs {metrics['after_size']}]"
    draw.rectangle((0, 0, 5, header_h), fill=status_color)
    draw.text((14, 9), fit_text(draw, stat_line, load_font(12), row_w - 24), fill=TEXT_LIGHT, font=load_font(12))

    amp_lbl = f"{metrics['amplify']:g}x Amplified Heat-Diff"
    headers = ("Before", "After", amp_lbl)
    sub_font = load_font(11)
    for idx, (im, lbl) in enumerate(zip(panels, headers)):
        x = pad + idx * (pw + pad)
        y = header_h + 6
        draw.text((x, y), lbl, fill=TEXT_MUTED, font=sub_font)
        ix = x + (pw - im.width) // 2
        iy = y + sub_h + (ph - im.height) // 2
        draw.rectangle((x - 1, y + sub_h - 1, x + pw, y + sub_h + ph), outline=BORDER_SUBTLE, width=1)
        canvas.paste(im, (ix, iy))
    return canvas


def write_json_if(path: Path | None, payload: dict[str, Any]) -> None:
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Subcommand 1: sheet
# ---------------------------------------------------------------------------
def cmd_sheet(args: argparse.Namespace) -> int:
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    items = load_image_items([Path(p) for p in args.paths], dpi=args.dpi)
    cols = args.cols or min(len(items), 4)

    contact_tiles: list[tuple[Image.Image, str, str]] = []
    squint_tiles: list[tuple[Image.Image, str, str]] = []
    thumb_tiles: list[tuple[Image.Image, str, str]] = []
    item_metrics: list[dict[str, Any]] = []
    failed_gates: list[str] = []

    for label, src, img in items:
        w, h = img.size
        luma = rec709_luma(img)
        luma_u8 = np.clip(np.rint(luma), 0, 255).astype(np.uint8)
        gray_img = Image.fromarray(luma_u8, mode="L")
        blur_r = max(1.0, args.blur_radius * min(w, h) / 480.0) if min(w, h) < 240 else args.blur_radius
        squint_img = gray_img.filter(ImageFilter.GaussianBlur(radius=blur_r)).convert("RGB")
        sq_arr = np.asarray(squint_img.convert("L"), dtype=np.float32)

        luma_mean = float(luma.mean())
        luma_std = float(luma.std())
        p05 = float(np.percentile(sq_arr, 5))
        p95 = float(np.percentile(sq_arr, 95))
        spread = p95 - p05

        disp = img
        if args.yt_thumb:
            disp = overlay_yt_thumb(disp)
        if args.yt_banner:
            disp = overlay_yt_banner(disp)

        contact_tiles.append((disp, label, f"{w}x{h} ({w / max(h, 1):.2f}:1)"))
        squint_tiles.append((squint_img, label, f"Y mean={luma_mean:.1f}  spread={spread:.1f}"))

        th = max(1, int(round(h * (150.0 / max(w, 1)))))
        thumb = img.resize((150, th), Image.Resampling.LANCZOS)
        if args.yt_thumb:
            thumb = overlay_yt_thumb(thumb)
        thumb_tiles.append((thumb, label, f"150x{th}"))

        item_metrics.append(
            {
                "label": label,
                "source": src,
                "width": w,
                "height": h,
                "aspect": round(w / max(h, 1), 4),
                "luma_mean": round(luma_mean, 2),
                "luma_std": round(luma_std, 2),
                "squint_p05": round(p05, 2),
                "squint_p95": round(p95, 2),
                "value_spread": round(spread, 2),
            }
        )
        if args.fail_low_contrast is not None and spread < args.fail_low_contrast:
            failed_gates.append(f"low-contrast:{label} (spread {spread:.1f} < {args.fail_low_contrast})")

    outputs: dict[str, str] = {}
    contact_path = out_dir / "contact.png"
    compose_labeled_grid(
        contact_tiles,
        cols=cols,
        cell_w=args.cell_width,
        title=f"Contact Sheet ({len(items)} items)",
    ).save(contact_path)
    outputs["contact"] = str(contact_path.resolve())

    squint_path = out_dir / "squint.png"
    compose_labeled_grid(
        squint_tiles,
        cols=cols,
        cell_w=args.cell_width,
        title=f"Rec.709 Squint Value Test (blur r={args.blur_radius:g})",
    ).save(squint_path)
    outputs["squint"] = str(squint_path.resolve())

    thumb_path = out_dir / "thumb150.png"
    compose_labeled_grid(
        thumb_tiles,
        cols=min(len(items), 6),
        cell_w=150,
        title="150px Silhouette (1:1 @ 150px)",
        exact_size=True,
    ).save(thumb_path)
    outputs["thumb150"] = str(thumb_path.resolve())

    if args.circle_mask:
        circle_path = out_dir / "circle_mask.png"
        render_circle_mask_sheet(items).save(circle_path)
        outputs["circle_mask"] = str(circle_path.resolve())

    if args.icon_ladder:
        icon_path = out_dir / "icon_ladder.png"
        render_icon_ladder_sheet(items).save(icon_path)
        outputs["icon_ladder"] = str(icon_path.resolve())

    payload = {
        "subcommand": "sheet",
        "count": len(items),
        "overlays": {
            "yt_thumb": args.yt_thumb,
            "yt_banner": args.yt_banner,
            "circle_mask": args.circle_mask,
            "icon_ladder": args.icon_ladder,
        },
        "items": item_metrics,
        "outputs": outputs,
        "failed_gates": failed_gates,
    }
    json_path = Path(args.json) if args.json else out_dir / "sheet.json"
    write_json_if(json_path, payload)
    print(json.dumps(payload, indent=2))
    return EXIT_GATE_FAILED if failed_gates else 0


# ---------------------------------------------------------------------------
# Subcommand 2: crops
# ---------------------------------------------------------------------------
def parse_grid_spec(spec: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d+)[xX](\d+)", spec.strip())
    if not match:
        raise ProofError(f"invalid --grid format {spec!r}; use CxR like 3x3")
    c, r = int(match.group(1)), int(match.group(2))
    if c <= 0 or r <= 0:
        raise ProofError("--grid dimensions must be positive")
    return c, r


def parse_roi_spec(spec: str, idx: int) -> tuple[str, int, int, int, int]:
    if ":" in spec:
        label, coords_str = spec.split(":", 1)
    else:
        label, coords_str = f"roi-{idx}", spec
    parts = [p.strip() for p in coords_str.split(",")]
    if len(parts) != 4:
        raise ProofError(f"invalid --roi {spec!r}; use x,y,w,h or label:x,y,w,h")
    try:
        x, y, w, h = (int(round(float(p))) for p in parts)
    except ValueError as exc:
        raise ProofError(f"invalid numeric --roi {spec!r}") from exc
    if w <= 0 or h <= 0:
        raise ProofError(f"--roi width and height must be positive: {spec!r}")
    return label.strip() or f"roi-{idx}", x, y, w, h


def clamp_box(x: int, y: int, w: int, h: int, img_w: int, img_h: int) -> tuple[int, int, int, int]:
    cw = min(max(1, w), img_w)
    ch = min(max(1, h), img_h)
    cx = max(0, min(x, img_w - cw))
    cy = max(0, min(y, img_h - ch))
    return cx, cy, cw, ch


def cmd_crops(args: argparse.Namespace) -> int:
    items = load_image_items([Path(args.image)], dpi=args.dpi, page=args.page)
    src_label, src_path, img = items[0]
    img_w, img_h = img.size

    selected: list[tuple[str, int, int, int, int, bool]] = []
    use_default_grid = not args.grid and not args.roi and not args.gutter

    if args.grid or use_default_grid:
        gc, gr = parse_grid_spec(args.grid or "3x3")
        cw = min(args.crop_size, img_w)
        ch = min(args.crop_size, img_h)
        xs = [0] if gc == 1 else [int(round(i * (img_w - cw) / (gc - 1))) for i in range(gc)]
        ys = [0] if gr == 1 else [int(round(j * (img_h - ch) / (gr - 1))) for j in range(gr)]
        for r_idx, y in enumerate(ys):
            for c_idx, x in enumerate(xs):
                selected.append((f"r{r_idx + 1}c{c_idx + 1}", x, y, cw, ch, False))

    if args.roi:
        for i, raw in enumerate(args.roi, start=1):
            lbl, x, y, w, h = parse_roi_spec(raw, i)
            cx, cy, cw, ch = clamp_box(x, y, w, h, img_w, img_h)
            selected.append((lbl, cx, cy, cw, ch, False))

    if args.gutter:
        gw = min(args.crop_size, img_w)
        gh = min(args.crop_size, img_h)
        gx = max(0, (img_w - gw) // 2)
        y_positions = [
            ("gutter-top", 0),
            ("gutter-mid", max(0, (img_h - gh) // 2)),
            ("gutter-bot", max(0, img_h - gh)),
        ]
        for lbl, gy in y_positions:
            selected.append((lbl, gx, gy, gw, gh, True))
        # Inner left/right margin strips at mid-height
        mid_y = max(0, (img_h - gh) // 2)
        selected.append(("edge-left", 0, mid_y, gw, gh, False))
        selected.append(("edge-right", max(0, img_w - gw), mid_y, gw, gh, False))

    crop_tiles: list[tuple[Image.Image, str, str]] = []
    crop_metrics: list[dict[str, Any]] = []
    failed_gates: list[str] = []

    for idx, (lbl, x, y, w, h, is_gutter) in enumerate(selected, start=1):
        patch = img.crop((x, y, x + w, y + h))
        luma = rec709_luma(patch)
        std = float(luma.std())
        if is_gutter:
            draw_g = ImageDraw.Draw(patch)
            seam_x = img_w / 2.0 - x
            if 0 <= seam_x < w:
                draw_dashed_line(draw_g, (seam_x, 0), (seam_x, h - 1), ACCENT_MAGENTA, width=2, dash=8, gap=5)
        crop_tiles.append((patch, f"[#{idx}] {lbl}", f"{x},{y} {w}x{h} 1:1 std={std:.1f}"))
        crop_metrics.append(
            {
                "index": idx,
                "label": lbl,
                "box": [x, y, w, h],
                "native_size": [patch.width, patch.height],
                "luma_mean": round(float(luma.mean()), 2),
                "luma_std": round(std, 2),
            }
        )
        if args.fail_blank and std < 1.0:
            failed_gates.append(f"blank-crop:{lbl} (std={std:.2f})")

    cols = args.cols or (parse_grid_spec(args.grid)[0] if args.grid and not args.roi and not args.gutter else min(len(crop_tiles), 3))
    grid_img = compose_labeled_grid(
        crop_tiles,
        cols=cols,
        cell_w=max(t[0].width for t in crop_tiles),
        title=f"1:1 Native-Pixel Loupe Sheet — {src_label} ({img_w}x{img_h})",
        exact_size=True,
    )

    if not args.no_overview:
        ov_max_w = min(grid_img.width - 32, 720)
        ov_img = resize_contain(img, ov_max_w, 260)
        sx = ov_img.width / max(img_w, 1)
        sy = ov_img.height / max(img_h, 1)
        od = ImageDraw.Draw(ov_img)
        tf = load_font(11)
        for idx, (lbl, x, y, w, h, _) in enumerate(selected, start=1):
            col = CROP_COLORS[(idx - 1) % len(CROP_COLORS)]
            rx0, ry0 = int(round(x * sx)), int(round(y * sy))
            rx1, ry1 = int(round((x + w) * sx)), int(round((y + h) * sy))
            od.rectangle((rx0, ry0, max(rx0 + 1, rx1), max(ry0 + 1, ry1)), outline=col, width=2)
            draw_tag(od, (rx0, max(0, ry0)), f"#{idx}", tf, col, fg=(10, 12, 16), pad_x=3, pad_y=1)
        banner_h = ov_img.height + 24
        combined = Image.new("RGB", (grid_img.width, grid_img.height + banner_h), BG_DARK)
        combined.paste(grid_img.crop((0, 0, grid_img.width, 44)), (0, 0))
        ov_x = (grid_img.width - ov_img.width) // 2
        combined.paste(ov_img, (ov_x, 44 + 12))
        ImageDraw.Draw(combined).rectangle((ov_x - 1, 55, ov_x + ov_img.width, 56 + ov_img.height), outline=BORDER_SUBTLE, width=1)
        combined.paste(grid_img.crop((0, 44, grid_img.width, grid_img.height)), (0, 44 + banner_h))
        final_img = combined
    else:
        final_img = grid_img

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    final_img.save(out_path)

    payload = {
        "subcommand": "crops",
        "source": src_path,
        "source_size": [img_w, img_h],
        "crop_count": len(crop_metrics),
        "crops": crop_metrics,
        "output": str(out_path.resolve()),
        "failed_gates": failed_gates,
    }
    write_json_if(Path(args.json) if args.json else None, payload)
    print(json.dumps(payload, indent=2))
    return EXIT_GATE_FAILED if failed_gates else 0


# ---------------------------------------------------------------------------
# Subcommand 3: diff
# ---------------------------------------------------------------------------
def cmd_diff(args: argparse.Namespace) -> int:
    before_p = Path(args.before).expanduser()
    after_p = Path(args.after).expanduser()
    out_p = Path(args.output).expanduser()
    if not before_p.exists():
        raise ProofError(f"before path does not exist: {before_p}")
    if not after_p.exists():
        raise ProofError(f"after path does not exist: {after_p}")

    failed_gates: list[str] = []

    if before_p.is_dir() and after_p.is_dir():
        b_files = {
            f.name: f
            for f in before_p.iterdir()
            if f.is_file() and f.suffix.lower() in IMAGE_EXTS
        }
        a_files = {
            f.name: f
            for f in after_p.iterdir()
            if f.is_file() and f.suffix.lower() in IMAGE_EXTS
        }
        common = sorted(set(b_files) & set(a_files), key=natural_key)
        only_before = sorted(set(b_files) - set(a_files), key=natural_key)
        only_after = sorted(set(a_files) - set(b_files), key=natural_key)
        if not common:
            raise ProofError(f"no matching image filenames between {before_p} and {after_p}")

        rows: list[Image.Image] = []
        pairs: list[dict[str, Any]] = []
        dir_output = out_p.suffix.lower() not in IMAGE_EXTS
        if dir_output:
            out_p.mkdir(parents=True, exist_ok=True)
        else:
            out_p.parent.mkdir(parents=True, exist_ok=True)

        for name in common:
            with Image.open(b_files[name]) as bi, Image.open(a_files[name]) as ai:
                b_im, a_im = bi.convert("RGB"), ai.convert("RGB")
            diff_im, metrics = heat_diff_image(b_im, a_im, amplify=args.amplify, threshold=args.threshold)
            row = render_diff_row(b_im, a_im, diff_im, metrics, name)
            rows.append(row)
            pair_entry = {"name": name, "before": str(b_files[name].resolve()), "after": str(a_files[name].resolve()), **metrics}
            if dir_output:
                per_pair = out_p / f"diff_{Path(name).stem}.png"
                row.save(per_pair)
                pair_entry["output"] = str(per_pair.resolve())
            pairs.append(pair_entry)

        pad = 12
        title_h = 44
        sheet_w = max(r.width for r in rows) + 2 * pad
        sheet_h = title_h + pad + sum(r.height + pad for r in rows)
        sheet = Image.new("RGB", (sheet_w, sheet_h), BG_DARK)
        draw = ImageDraw.Draw(sheet)
        draw.rectangle((0, 0, sheet_w, title_h), fill=HEADER_BG)
        avg_changed = float(np.mean([p["changed_pct"] for p in pairs]))
        max_delta = float(max(p["max_delta"] for p in pairs))
        mean_abs = float(np.mean([p["mean_abs_delta"] for p in pairs]))
        hdr = f"Directory Diff ({len(pairs)} matched)  |  avg changed: {avg_changed:.2f}%  max_delta: {max_delta:.1f}"
        if only_before or only_after:
            hdr += f"  |  unmatched: -{len(only_before)}/+{len(only_after)}"
        draw.text((pad, 12), fit_text(draw, hdr, load_font(15), sheet_w - 2 * pad), fill=TEXT_LIGHT, font=load_font(15))
        cy = title_h + pad
        for r in rows:
            sheet.paste(r, (pad, cy))
            cy += r.height + pad

        summary_png = (out_p / "diff_summary.png") if dir_output else out_p
        sheet.save(summary_png)

        if args.fail_max_changed_pct is not None and any(p["changed_pct"] > args.fail_max_changed_pct for p in pairs):
            failed_gates.append(f"max-changed-pct>{args.fail_max_changed_pct}")
        if args.fail_max_delta is not None and max_delta > args.fail_max_delta:
            failed_gates.append(f"max-delta:{max_delta}>{args.fail_max_delta}")
        if args.fail_if_identical and all(p["changed_pct"] == 0.0 for p in pairs):
            failed_gates.append("identical-inputs")

        payload = {
            "subcommand": "diff",
            "mode": "directory",
            "before": str(before_p.resolve()),
            "after": str(after_p.resolve()),
            "matched_count": len(pairs),
            "only_in_before": only_before,
            "only_in_after": only_after,
            "changed_pct": round(avg_changed, 4),
            "max_delta": round(max_delta, 4),
            "mean_abs_delta": round(mean_abs, 4),
            "pairs": pairs,
            "output": str(summary_png.resolve()),
            "failed_gates": failed_gates,
        }
        json_path = Path(args.json) if args.json else (out_p / "diff.json" if dir_output else None)
        write_json_if(json_path, payload)
        print(json.dumps(payload, indent=2))
        return EXIT_GATE_FAILED if failed_gates else 0

    if before_p.is_dir() != after_p.is_dir():
        raise ProofError("before and after must both be files or both be directories")

    b_item = load_image_items([before_p], dpi=args.dpi, page=args.page)[0]
    a_item = load_image_items([after_p], dpi=args.dpi, page=args.page)[0]
    diff_im, metrics = heat_diff_image(b_item[2], a_item[2], amplify=args.amplify, threshold=args.threshold)
    row = render_diff_row(b_item[2], a_item[2], diff_im, metrics, f"{b_item[0]} -> {a_item[0]}")
    out_p.parent.mkdir(parents=True, exist_ok=True)
    row.save(out_p)

    if args.fail_max_changed_pct is not None and metrics["changed_pct"] > args.fail_max_changed_pct:
        failed_gates.append(f"max-changed-pct:{metrics['changed_pct']}>{args.fail_max_changed_pct}")
    if args.fail_max_delta is not None and metrics["max_delta"] > args.fail_max_delta:
        failed_gates.append(f"max-delta:{metrics['max_delta']}>{args.fail_max_delta}")
    if args.fail_if_identical and metrics["changed_pct"] == 0.0:
        failed_gates.append("identical-inputs")

    payload = {
        "subcommand": "diff",
        "mode": "pair",
        "before": b_item[1],
        "after": a_item[1],
        **metrics,
        "output": str(out_p.resolve()),
        "failed_gates": failed_gates,
    }
    write_json_if(Path(args.json) if args.json else None, payload)
    print(json.dumps(payload, indent=2))
    return EXIT_GATE_FAILED if failed_gates else 0


# ---------------------------------------------------------------------------
# Subcommand 4: sequence
# ---------------------------------------------------------------------------
def draw_sequence_sparkline(
    transitions: list[dict[str, Any]],
    thresh_mean: float,
    thresh_patch: float,
    width: int,
    height: int = 160,
) -> Image.Image:
    chart = Image.new("RGB", (width, height), CARD_BG)
    draw = ImageDraw.Draw(chart)
    pad_l, pad_r, pad_t, pad_b = 54, 18, 26, 24
    pw = max(10, width - pad_l - pad_r)
    ph = max(10, height - pad_t - pad_b)
    f = load_font(11)

    draw.text((pad_l, 6), "Temporal Delta Profile  (cyan = mean_gray, amber = max_patch, red = outlier)", fill=TEXT_LIGHT, font=f)
    draw.rectangle((pad_l, pad_t, pad_l + pw, pad_t + ph), fill=(18, 21, 27), outline=BORDER_SUBTLE, width=1)

    means = [t["mean_gray_delta"] for t in transitions]
    patches = [t["max_patch_delta"] for t in transitions]
    ymax = max(max(patches, default=1.0), thresh_patch * 1.15, 5.0)

    def map_pt(idx: int, val: float) -> tuple[float, float]:
        x = pad_l + (pw * idx / max(len(transitions) - 1, 1))
        y = pad_t + ph - (ph * min(val, ymax) / ymax)
        return x, y

    # Y axis labels
    draw.text((6, pad_t - 4), f"{ymax:.0f}", fill=TEXT_MUTED, font=f)
    draw.text((6, pad_t + ph - 10), "0", fill=TEXT_MUTED, font=f)

    # Threshold lines
    ty_m = map_pt(0, thresh_mean)[1]
    ty_p = map_pt(0, thresh_patch)[1]
    draw_dashed_line(draw, (pad_l, ty_m), (pad_l + pw, ty_m), (34, 211, 238), width=1, dash=5, gap=5)
    draw_dashed_line(draw, (pad_l, ty_p), (pad_l + pw, ty_p), (239, 68, 68), width=1, dash=6, gap=4)

    if len(transitions) >= 2:
        pts_p = [map_pt(i, v) for i, v in enumerate(patches)]
        pts_m = [map_pt(i, v) for i, v in enumerate(means)]
        draw.line(pts_p, fill=ACCENT_AMBER, width=2)
        draw.line(pts_m, fill=ACCENT_CYAN, width=2)
    else:
        x, y = map_pt(0, patches[0])
        draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=ACCENT_AMBER)

    for i, t in enumerate(transitions):
        if t["is_outlier"]:
            ox, oy = map_pt(i, max(t["max_patch_delta"], t["mean_gray_delta"]))
            draw.ellipse((ox - 4, oy - 4, ox + 4, oy + 4), fill=ACCENT_RED, outline=(255, 255, 255), width=1)

    draw.text((pad_l, pad_t + ph + 4), "pair 0", fill=TEXT_MUTED, font=f)
    end_lbl = f"pair {len(transitions) - 1}"
    ew, _ = text_size(draw, end_lbl, f)
    draw.text((pad_l + pw - ew, pad_t + ph + 4), end_lbl, fill=TEXT_MUTED, font=f)
    return chart


def cmd_sequence(args: argparse.Namespace) -> int:
    src = Path(args.source).expanduser()
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if not src.exists():
        raise ProofError(f"sequence source does not exist: {src}")

    with tempfile.TemporaryDirectory(prefix="visual_proof_seq_") as td:
        tmp = Path(td)
        if src.is_dir():
            frame_paths = sorted(
                [f for f in src.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_EXTS],
                key=lambda p: natural_key(p.name),
            )
            source_kind = "directory"
        elif src.suffix.lower() in VIDEO_EXTS:
            ff_cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(src)]
            if args.fps is not None:
                ff_cmd.extend(["-vf", f"fps={args.fps}"])
            ff_cmd.append(str(tmp / "frame_%06d.png"))
            run_cmd(ff_cmd, "ffmpeg")
            frame_paths = sorted(tmp.glob("frame_*.png"), key=lambda p: natural_key(p.name))
            source_kind = "video"
        else:
            raise ProofError(f"sequence expects a video file or frame directory, got: {src}")

        if len(frame_paths) < 2:
            raise ProofError(f"sequence requires at least 2 frames (found {len(frame_paths)})")

        transitions: list[dict[str, Any]] = []
        with Image.open(frame_paths[0]) as first_im:
            prev_gray = rec709_luma(first_im)
            ref_size = first_im.size

        for i in range(len(frame_paths) - 1):
            with Image.open(frame_paths[i + 1]) as next_im:
                if next_im.size != ref_size:
                    next_im = next_im.resize(ref_size, Image.Resampling.LANCZOS)
                curr_gray = rec709_luma(next_im)
            abs_diff = np.abs(curr_gray - prev_gray)
            mean_delta = float(abs_diff.mean())
            psz = max(1, min(args.patch_size, abs_diff.shape[0], abs_diff.shape[1]))
            max_patch = float(uniform_filter(abs_diff, size=psz, mode="nearest").max())
            transitions.append(
                {
                    "pair_index": i,
                    "frame_a_index": i,
                    "frame_b_index": i + 1,
                    "frame_a": frame_paths[i].name,
                    "frame_b": frame_paths[i + 1].name,
                    "mean_gray_delta": round(mean_delta, 4),
                    "max_patch_delta": round(max_patch, 4),
                }
            )
            prev_gray = curr_gray

        mean_vals = np.array([t["mean_gray_delta"] for t in transitions], dtype=np.float64)
        patch_vals = np.array([t["max_patch_delta"] for t in transitions], dtype=np.float64)

        med_mean = float(np.median(mean_vals))
        mad_mean = float(np.median(np.abs(mean_vals - med_mean)))
        raw_thresh_mean = med_mean + args.mad_sigma * mad_mean
        eff_thresh_mean = max(raw_thresh_mean, args.min_delta)

        med_patch = float(np.median(patch_vals))
        mad_patch = float(np.median(np.abs(patch_vals - med_patch)))
        raw_thresh_patch = med_patch + args.mad_sigma * mad_patch
        eff_thresh_patch = max(raw_thresh_patch, args.min_delta * 2.0)

        for t in transitions:
            mean_hit = t["mean_gray_delta"] > eff_thresh_mean
            patch_hit = t["max_patch_delta"] > eff_thresh_patch
            t["is_outlier"] = bool(mean_hit or patch_hit)
            t["outlier_reasons"] = (
                (["mean_gray"] if mean_hit else []) + (["max_patch"] if patch_hit else [])
            )
            t["severity"] = round(
                max(
                    t["mean_gray_delta"] / max(eff_thresh_mean, 1e-6),
                    t["max_patch_delta"] / max(eff_thresh_patch, 1e-6),
                ),
                4,
            )

        ranked = sorted(
            transitions,
            key=lambda t: (t["is_outlier"], t["severity"], t["max_patch_delta"], t["mean_gray_delta"]),
            reverse=True,
        )
        top_n = ranked[: max(1, min(args.top, len(ranked)))]
        outliers = [t for t in transitions if t["is_outlier"]]

        # Render pops.png with sparkline + top-N adjacent pairs
        pair_rows: list[Image.Image] = []
        for rank_idx, t in enumerate(top_n, start=1):
            with Image.open(frame_paths[t["frame_a_index"]]) as fa, Image.open(frame_paths[t["frame_b_index"]]) as fb:
                a_im, b_im = fa.convert("RGB"), fb.convert("RGB")
            diff_im, diff_m = heat_diff_image(a_im, b_im, amplify=5.0, threshold=0)
            badge = " [OUTLIER]" if t["is_outlier"] else ""
            row_title = (
                f"#{rank_idx}{badge}  {t['frame_a']} -> {t['frame_b']}  "
                f"(mean_gray={t['mean_gray_delta']:.2f}, max_patch={t['max_patch_delta']:.2f})"
            )
            pair_rows.append(
                render_diff_row(
                    a_im,
                    b_im,
                    diff_im,
                    diff_m,
                    row_title,
                    panel_w=360,
                    stripe_color=ACCENT_RED if t["is_outlier"] else ACCENT_GREEN,
                )
            )

        pad = 12
        title_h = 44
        sheet_w = max(r.width for r in pair_rows) + 2 * pad
        spark = draw_sequence_sparkline(transitions, eff_thresh_mean, eff_thresh_patch, sheet_w - 2 * pad)
        sheet_h = title_h + pad + spark.height + pad + sum(r.height + pad for r in pair_rows)
        sheet = Image.new("RGB", (sheet_w, sheet_h), BG_DARK)
        draw = ImageDraw.Draw(sheet)
        draw.rectangle((0, 0, sheet_w, title_h), fill=HEADER_BG)
        hdr = (
            f"Sequence Pop/Flicker Check — {src.name} ({len(frame_paths)} frames, "
            f"{len(outliers)} outliers @ median+{args.mad_sigma:g}*MAD)"
        )
        draw.text((pad, 12), fit_text(draw, hdr, load_font(15), sheet_w - 2 * pad), fill=TEXT_LIGHT, font=load_font(15))
        sheet.paste(spark, (pad, title_h + pad))
        cy = title_h + pad + spark.height + pad
        for r in pair_rows:
            sheet.paste(r, (pad, cy))
            cy += r.height + pad

        pops_path = out_dir / "pops.png"
        sheet.save(pops_path)

    failed_gates: list[str] = []
    if args.fail_pops and len(outliers) > 0:
        failed_gates.append(f"pops-detected:{len(outliers)}")
    if args.fail_max_pops is not None and len(outliers) > args.fail_max_pops:
        failed_gates.append(f"pops-exceed-max:{len(outliers)}>{args.fail_max_pops}")

    payload = {
        "subcommand": "sequence",
        "source": str(src.resolve()),
        "source_kind": source_kind,
        "frame_count": len(frame_paths),
        "pair_count": len(transitions),
        "patch_size": args.patch_size,
        "mad_sigma": args.mad_sigma,
        "min_delta": args.min_delta,
        "stats": {
            "mean_gray_delta": {
                "median": round(med_mean, 4),
                "mad": round(mad_mean, 4),
                "raw_threshold": round(raw_thresh_mean, 4),
                "effective_threshold": round(eff_thresh_mean, 4),
            },
            "max_patch_delta": {
                "median": round(med_patch, 4),
                "mad": round(mad_patch, 4),
                "raw_threshold": round(raw_thresh_patch, 4),
                "effective_threshold": round(eff_thresh_patch, 4),
            },
        },
        "outlier_count": len(outliers),
        "outliers": outliers,
        "top_jumps": top_n,
        "transitions": transitions,
        "outputs": {"pops": str(pops_path.resolve())},
        "failed_gates": failed_gates,
    }
    json_path = Path(args.json) if args.json else out_dir / "sequence.json"
    write_json_if(json_path, payload)
    print(json.dumps(payload, indent=2))
    return EXIT_GATE_FAILED if failed_gates else 0


# ---------------------------------------------------------------------------
# Subcommand 5: pdf
# ---------------------------------------------------------------------------
def parse_pdfinfo(pdf_path: Path) -> tuple[dict[str, Any], dict[int, list[float]]]:
    base_txt = run_cmd(["pdfinfo", str(pdf_path)], "pdfinfo")
    meta: dict[str, Any] = {}
    for line in base_txt.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip().lower().replace(" ", "_")] = v.strip()
    pages = int(meta.get("pages", 0))
    if pages <= 0:
        raise ProofError(f"pdfinfo returned invalid page count for {pdf_path}")

    box_txt = run_cmd(["pdfinfo", "-f", "1", "-l", str(pages), "-box", str(pdf_path)], "pdfinfo")
    num = r"(-?\d+(?:\.\d+)?)"
    sizes: dict[int, list[float]] = {}
    for m in re.finditer(rf"^Page\s+(\d+)\s+CropBox:\s+{num}\s+{num}\s+{num}\s+{num}", box_txt, re.M):
        pg = int(m.group(1))
        c = [float(m.group(i)) for i in range(2, 6)]
        sizes[pg] = [c[2] - c[0], c[3] - c[1]]
    for m in re.finditer(r"^Page\s+(\d+)\s+rot:\s+(-?\d+)", box_txt, re.M):
        pg, rot = int(m.group(1)), int(m.group(2))
        if rot % 180 == 90 and pg in sizes:
            sizes[pg] = [sizes[pg][1], sizes[pg][0]]
    meta["pages"] = pages
    return meta, sizes


def parse_pdffonts(pdf_path: Path) -> list[dict[str, Any]]:
    txt = run_cmd(["pdffonts", str(pdf_path)], "pdffonts")
    lines = txt.splitlines()
    if len(lines) < 3:
        return []
    sep_line = lines[1]
    spans = [(m.start(), m.end()) for m in re.finditer(r"-+", sep_line)]
    if len(spans) < 7:
        return []
    fonts: list[dict[str, Any]] = []
    for row in lines[2:]:
        if not row.strip():
            continue
        cols = []
        for idx, (s, e) in enumerate(spans):
            val = row[s:].strip() if idx == len(spans) - 1 else row[s:e].strip()
            cols.append(val)
        fonts.append(
            {
                "name": cols[0],
                "type": cols[1],
                "encoding": cols[2],
                "emb": cols[3] == "yes",
                "sub": cols[4] == "yes",
                "uni": cols[5] == "yes",
                "object_id": cols[6],
            }
        )
    return fonts


def detect_bleed_slivers(img: Image.Image, bleed_px: int) -> dict[str, Any]:
    if bleed_px < 2:
        return {"checked": False, "has_sliver": False, "edges": {}}
    arr = np.asarray(img.convert("RGB"), dtype=np.uint8)
    h, w, _ = arr.shape
    if bleed_px * 3 >= min(h, w):
        return {"checked": False, "has_sliver": False, "edges": {}}

    outer_w = max(2, bleed_px // 2)
    edges: dict[str, dict[str, Any]] = {}

    # Inked inside trim: any pixel across the inner trim band has RGB min < 240.
    # Blank outer bleed: all pixels in the outermost strip have RGB min >= 248.
    def eval_edge(inner_band: np.ndarray, outer_band: np.ndarray, axis_band: int) -> dict[str, Any]:
        inked_in = inner_band.min(axis=2).min(axis=axis_band) < 240
        blank_out = outer_band.min(axis=2).min(axis=axis_band) >= 248
        sliver_mask = inked_in & blank_out
        pct = float(sliver_mask.mean() * 100.0)
        return {
            "sliver_pct": round(pct, 2),
            "flagged": bool(pct > 2.0),
        }

    # Trim inset = bleed_px; avoid corner overlap by trimming corners by bleed_px
    sl = slice(bleed_px, w - bleed_px)
    sv = slice(bleed_px, h - bleed_px)
    edges["top"] = eval_edge(arr[bleed_px : 2 * bleed_px, sl], arr[:outer_w, sl], axis_band=0)
    edges["bottom"] = eval_edge(arr[h - 2 * bleed_px : h - bleed_px, sl], arr[h - outer_w :, sl], axis_band=0)
    edges["left"] = eval_edge(arr[sv, bleed_px : 2 * bleed_px], arr[sv, :outer_w], axis_band=1)
    edges["right"] = eval_edge(arr[sv, w - 2 * bleed_px : w - bleed_px], arr[sv, w - outer_w :], axis_band=1)

    flagged_edges = [k for k, v in edges.items() if v["flagged"]]
    return {
        "checked": True,
        "has_sliver": bool(flagged_edges),
        "flagged_edges": flagged_edges,
        "edges": edges,
    }


def render_pdf_geometry_overlay(
    img: Image.Image,
    page: int,
    total_pages: int,
    dpi: int,
    bleed_in: float,
    safe_in: float,
    gutter_in: float,
    binding_side: str,
    barcode_back: bool,
    sliver_info: dict[str, Any],
) -> Image.Image:
    base = img.convert("RGBA")
    ov = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(ov)
    w, h = base.size
    bleed_px = int(round(bleed_in * dpi))
    safe_px = int(round(safe_in * dpi))
    gutter_px = int(round(gutter_in * dpi))
    lw = max(2, dpi // 75)
    f = load_font(max(11, dpi // 12))

    # 1. Bleed strip + red trim line
    if bleed_px > 0 and bleed_px * 2 < min(w, h):
        draw.rectangle((0, 0, w, bleed_px), fill=(239, 68, 68, 45))
        draw.rectangle((0, h - bleed_px, w, h), fill=(239, 68, 68, 45))
        draw.rectangle((0, bleed_px, bleed_px, h - bleed_px), fill=(239, 68, 68, 45))
        draw.rectangle((w - bleed_px, bleed_px, w, h - bleed_px), fill=(239, 68, 68, 45))
        draw.rectangle((bleed_px, bleed_px, w - bleed_px - 1, h - bleed_px - 1), outline=(239, 68, 68, 240), width=lw)

    # 2. Amber outer safe margin (inside trim)
    s_inset = bleed_px + safe_px
    if safe_px > 0 and s_inset * 2 < min(w, h):
        draw_dashed_rect(
            draw,
            (s_inset, s_inset, w - s_inset - 1, h - s_inset - 1),
            (245, 158, 11, 240),
            width=lw,
            dash=10,
            gap=6,
        )

    # 3. Magenta gutter danger band (inside trim along binding edge)
    is_spread = w > int(h * 1.4)
    resolved_side = binding_side
    if resolved_side == "auto":
        if is_spread:
            resolved_side = "center"
        else:
            resolved_side = "left" if page % 2 == 1 else "right"
    if gutter_px > 0 and gutter_px < w - 2 * bleed_px:
        if resolved_side in ("left", "both"):
            gx0, gx1 = bleed_px, bleed_px + gutter_px
            draw.rectangle((gx0, bleed_px, gx1, h - bleed_px), fill=(232, 62, 140, 58))
            draw.line([(gx1, bleed_px), (gx1, h - bleed_px)], fill=(232, 62, 140, 240), width=lw)
        if resolved_side in ("right", "both"):
            gx0, gx1 = w - bleed_px - gutter_px, w - bleed_px
            draw.rectangle((gx0, bleed_px, gx1, h - bleed_px), fill=(232, 62, 140, 58))
            draw.line([(gx0, bleed_px), (gx0, h - bleed_px)], fill=(232, 62, 140, 240), width=lw)
        if resolved_side == "center":
            cx = w // 2
            half = gutter_px // 2
            draw.rectangle((cx - half, bleed_px, cx + half, h - bleed_px), fill=(232, 62, 140, 58))
            draw_dashed_line(draw, (cx, 0), (cx, h), (232, 62, 140, 245), width=lw)

    # 4. Back-cover ISBN barcode exclusion zone (2.0" x 1.2")
    #    On a full-wrap spread (back = left half, front = right half), anchor bottom-right of the left half.
    if barcode_back and page == total_pages:
        bw = int(round(2.0 * dpi))
        bh = int(round(1.2 * dpi))
        inset = int(round(0.5 * dpi))
        if is_spread:
            bx1 = max(bleed_px + bw, (w // 2) - (gutter_px // 2) - inset)
        else:
            bx1 = max(bleed_px + bw, w - bleed_px - inset)
        by1 = max(bleed_px + bh, h - bleed_px - inset)
        bx0 = max(bleed_px, bx1 - bw)
        by0 = max(bleed_px, by1 - bh)
        draw.rectangle((bx0, by0, bx1, by1), fill=(34, 211, 238, 65), outline=(34, 211, 238, 245), width=lw)
        draw_tag(draw, (bx0 + 4, by0 + 4), "BARCODE 2.0x1.2in", f, (14, 116, 144, 230))

    # Highlight detected bleed slivers prominently
    if sliver_info.get("has_sliver"):
        for edge in sliver_info.get("flagged_edges", []):
            if edge == "top":
                draw.rectangle((0, 0, w, max(6, bleed_px)), outline=(255, 255, 0, 255), width=lw + 1)
            elif edge == "bottom":
                draw.rectangle((0, h - max(6, bleed_px), w, h), outline=(255, 255, 0, 255), width=lw + 1)
            elif edge == "left":
                draw.rectangle((0, 0, max(6, bleed_px), h), outline=(255, 255, 0, 255), width=lw + 1)
            elif edge == "right":
                draw.rectangle((w - max(6, bleed_px), 0, w, h), outline=(255, 255, 0, 255), width=lw + 1)
        draw_tag(draw, (bleed_px + 6, bleed_px + 6), f"BLEED SLIVER: {','.join(sliver_info['flagged_edges'])}", f, (220, 38, 38, 240))

    composited = Image.alpha_composite(base, ov).convert("RGB")
    # Add crisp legend header bar above page without covering artwork
    bar_h = 30
    out = Image.new("RGB", (w, h + bar_h), HEADER_BG)
    out.paste(composited, (0, bar_h))
    od = ImageDraw.Draw(out)
    lf = load_font(11)
    legend = f"p{page}/{total_pages}  RED=trim({bleed_in:g}in)  AMBER=safe({safe_in:g}in)  MAGENTA=gutter({gutter_in:g}in {resolved_side})"
    if barcode_back and page == total_pages:
        legend += "  CYAN=barcode"
    od.text((8, 8), fit_text(od, legend, lf, w - 16), fill=TEXT_LIGHT, font=lf)
    return out


def compute_tac_heatmap(
    rgb_img: Image.Image,
    cmyk_arr: np.ndarray,
    warn_pct: float = 240.0,
    max_pct: float = 280.0,
) -> tuple[Image.Image, dict[str, Any]]:
    tac = cmyk_arr.sum(axis=2) * (100.0 / 255.0)
    h_t, w_t = tac.shape
    if rgb_img.size != (w_t, h_t):
        rgb_img = rgb_img.resize((w_t, h_t), Image.Resampling.LANCZOS)
    gray = rec709_luma(rgb_img)

    # Base: subtle slate-tinted grayscale so page layout stays readable
    norm_low = np.clip(tac / max(warn_pct, 1.0), 0.0, 1.0)
    out = np.zeros((h_t, w_t, 3), dtype=np.float32)
    out[:, :, 0] = gray * 0.42
    out[:, :, 1] = gray * 0.46 + norm_low * 28.0
    out[:, :, 2] = gray * 0.52 + norm_low * 65.0

    warn_mask = (tac > warn_pct) & (tac <= max_pct)
    over_mask = tac > max_pct

    if np.any(warn_mask):
        u = np.clip((tac[warn_mask] - warn_pct) / max(max_pct - warn_pct, 1.0), 0.0, 1.0)
        out[warn_mask, 0] = 245.0
        out[warn_mask, 1] = 185.0 * (1 - u) + 95.0 * u
        out[warn_mask, 2] = 20.0

    if np.any(over_mask):
        u = np.clip((tac[over_mask] - max_pct) / 120.0, 0.0, 1.0)
        out[over_mask, 0] = 255.0
        out[over_mask, 1] = 25.0 * (1 - u)
        out[over_mask, 2] = 85.0 * (1 - u) + 235.0 * u

    heat_img = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), mode="RGB")
    metrics = {
        "max_tac_pct": round(float(tac.max()), 2),
        "p99_tac_pct": round(float(np.percentile(tac, 99)), 2),
        "mean_tac_pct": round(float(tac.mean()), 2),
        "pct_over_240": round(float((tac > warn_pct).mean() * 100.0), 4),
        "pct_over_280": round(float((tac > max_pct).mean() * 100.0), 4),
        "warn_threshold_pct": warn_pct,
        "max_threshold_pct": max_pct,
    }
    return heat_img, metrics


def cmd_pdf(args: argparse.Namespace) -> int:
    pdf_path = Path(args.pdf).expanduser()
    if not pdf_path.is_file():
        raise ProofError(f"PDF does not exist: {pdf_path}")
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    meta, sizes = parse_pdfinfo(pdf_path)
    total_pages = int(meta["pages"])
    selected_pages = parse_page_spec(args.pages, total_pages)
    fonts = parse_pdffonts(pdf_path)
    unembedded = [f for f in fonts if not f["emb"]]

    cmyk_profile_path: Path | None = None
    if args.cmyk_profile:
        cmyk_profile_path = Path(args.cmyk_profile).expanduser()
        if not cmyk_profile_path.is_file():
            raise ProofError(f"CMYK ICC profile does not exist: {cmyk_profile_path}")

    geom_tiles: list[tuple[Image.Image, str, str]] = []
    tac_tiles: list[tuple[Image.Image, str, str]] = []
    page_reports: list[dict[str, Any]] = []
    failed_gates: list[str] = []

    with tempfile.TemporaryDirectory(prefix="visual_proof_pdf_sub_") as td:
        tmp = Path(td)
        for pg in selected_pages:
            rgb_img = render_pdf_page_rgb(pdf_path, pg, args.dpi, tmp)
            bleed_px = int(round(args.bleed * args.dpi))
            sliver_info = detect_bleed_slivers(rgb_img, bleed_px)

            geom_img = render_pdf_geometry_overlay(
                rgb_img,
                page=pg,
                total_pages=total_pages,
                dpi=args.dpi,
                bleed_in=args.bleed,
                safe_in=args.safe,
                gutter_in=args.gutter,
                binding_side=args.binding_side,
                barcode_back=args.barcode_back,
                sliver_info=sliver_info,
            )
            geom_file = out_dir / f"page-{pg:03d}-geometry.png"
            geom_img.save(geom_file)

            if cmyk_profile_path is not None:
                cmyk_im = ImageCms.profileToProfile(
                    rgb_img,
                    SRGB_ICC if Path(SRGB_ICC).is_file() else ImageCms.createProfile("sRGB"),
                    str(cmyk_profile_path),
                    outputMode="CMYK",
                )
                cmyk_arr = np.asarray(cmyk_im, dtype=np.float32)
            else:
                cmyk_arr = render_pdf_page_cmyk(pdf_path, pg, args.dpi, tmp)

            tac_img, tac_metrics = compute_tac_heatmap(
                rgb_img,
                cmyk_arr,
                warn_pct=args.tac_warn,
                max_pct=args.tac_max,
            )
            tac_file = out_dir / f"page-{pg:03d}-tac.png"
            tac_img.save(tac_file)

            w_pt, h_pt = sizes.get(pg, [rgb_img.width * 72.0 / args.dpi, rgb_img.height * 72.0 / args.dpi])
            sliver_tag = "SLIVER!" if sliver_info["has_sliver"] else "bleed ok"
            geom_tiles.append((geom_img, f"Page {pg}", f"{w_pt / 72:.2f}x{h_pt / 72:.2f}in  {sliver_tag}"))
            tac_tiles.append(
                (
                    tac_img,
                    f"Page {pg} TAC",
                    f"max={tac_metrics['max_tac_pct']:.0f}%  >{args.tac_warn:g}%:{tac_metrics['pct_over_240']:.2f}%  >{args.tac_max:g}%:{tac_metrics['pct_over_280']:.2f}%",
                )
            )

            page_reports.append(
                {
                    "page": pg,
                    "size_pt": [round(w_pt, 2), round(h_pt, 2)],
                    "size_in": [round(w_pt / 72.0, 4), round(h_pt / 72.0, 4)],
                    "bleed_slivers": sliver_info,
                    "tac": tac_metrics,
                    "geometry_image": str(geom_file.resolve()),
                    "tac_image": str(tac_file.resolve()),
                }
            )

    cols = min(len(selected_pages), 4)
    geom_sheet = out_dir / "geometry.png"
    compose_labeled_grid(
        geom_tiles,
        cols=cols,
        cell_w=args.cell_width,
        title=f"PDF Print Geometry Proof — {pdf_path.name} (fonts: {len(fonts)}, unembedded: {len(unembedded)})",
    ).save(geom_sheet)

    tac_sheet = out_dir / "tac.png"
    compose_labeled_grid(
        tac_tiles,
        cols=cols,
        cell_w=args.cell_width,
        title=f"CMYK TAC Ink Coverage Heatmap — {pdf_path.name} (AMBER >{args.tac_warn:g}%, CRIMSON >{args.tac_max:g}%)",
    ).save(tac_sheet)

    sliver_pages = [p["page"] for p in page_reports if p["bleed_slivers"]["has_sliver"]]
    max_tac_overall = max((p["tac"]["max_tac_pct"] for p in page_reports), default=0.0)
    pages_over_240 = [p["page"] for p in page_reports if p["tac"]["pct_over_240"] > 0.0]
    pages_over_280 = [p["page"] for p in page_reports if p["tac"]["pct_over_280"] > 0.0]

    if args.fail_unembedded_fonts and unembedded:
        failed_gates.append(f"unembedded-fonts:{len(unembedded)}")
    if args.fail_bleed_sliver and sliver_pages:
        failed_gates.append(f"bleed-sliver-pages:{sliver_pages}")
    if args.fail_tac is not None and max_tac_overall > args.fail_tac:
        failed_gates.append(f"tac-exceeded:{max_tac_overall:.1f}%>{args.fail_tac:g}%")

    payload = {
        "subcommand": "pdf",
        "source_pdf": str(pdf_path.resolve()),
        "pdfinfo": meta,
        "geometry_params": {
            "bleed_in": args.bleed,
            "safe_in": args.safe,
            "gutter_in": args.gutter,
            "binding_side": args.binding_side,
            "barcode_back": args.barcode_back,
            "dpi": args.dpi,
        },
        "fonts": fonts,
        "unembedded_fonts": unembedded,
        "pages": page_reports,
        "summary": {
            "total_pages": total_pages,
            "checked_pages": len(page_reports),
            "font_count": len(fonts),
            "unembedded_font_count": len(unembedded),
            "sliver_pages": sliver_pages,
            "max_tac_pct": round(max_tac_overall, 2),
            "pages_over_240": pages_over_240,
            "pages_over_280": pages_over_280,
        },
        "outputs": {
            "geometry": str(geom_sheet.resolve()),
            "tac": str(tac_sheet.resolve()),
        },
        "failed_gates": failed_gates,
    }
    json_path = Path(args.json) if args.json else out_dir / "pdf_proof.json"
    write_json_if(json_path, payload)
    print(json.dumps(payload, indent=2))
    return EXIT_GATE_FAILED if failed_gates else 0


# ---------------------------------------------------------------------------
# CLI parser & entrypoint
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="visual-proof",
        description="Universal visual verification bench emitting labeled PNG proof sheets and JSON metrics.",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_sheet = sub.add_parser("sheet", help="Build contact, Rec.709 squint, and 150px silhouette proof sheets.")
    p_sheet.add_argument("paths", nargs="+", help="Image files, PDF files, or directories of images.")
    p_sheet.add_argument("-o", "--output-dir", required=True, help="Output directory for PNG proof sheets and JSON.")
    p_sheet.add_argument("--cols", type=int, default=None, help="Grid columns (auto by default).")
    p_sheet.add_argument("--cell-width", type=int, default=480, help="Cell width in pixels for contact/squint sheets.")
    p_sheet.add_argument("--dpi", type=int, default=150, help="Rasterization DPI for PDF inputs.")
    p_sheet.add_argument("--blur-radius", type=float, default=8.0, help="Gaussian blur radius for squint test.")
    p_sheet.add_argument("--yt-thumb", action="store_true", help="Overlay YouTube bottom-right duration pill danger zone.")
    p_sheet.add_argument("--yt-banner", action="store_true", help="Overlay YouTube TV/desktop/1546x423 safe bands.")
    p_sheet.add_argument("--circle-mask", action="store_true", help="Emit circular avatar crop preview (circle_mask.png).")
    p_sheet.add_argument("--icon-ladder", action="store_true", help="Emit 180/64/48/32/16px icon legibility strip (icon_ladder.png).")
    p_sheet.add_argument("--fail-low-contrast", type=float, default=None, help="Fail if any item squint p95-p05 spread is below threshold.")
    p_sheet.add_argument("--json", default=None, help="Override JSON output path (default: <out_dir>/sheet.json).")
    p_sheet.set_defaults(func=cmd_sheet)

    p_crops = sub.add_parser("crops", help="Emit a 1:1 native-pixel loupe crop sheet.")
    p_crops.add_argument("image", help="Source image or PDF file.")
    p_crops.add_argument("-o", "--output", required=True, help="Output PNG path.")
    p_crops.add_argument("--grid", default=None, help="Sample CxR 1:1 native-pixel windows (e.g. 3x3).")
    p_crops.add_argument("--roi", action="append", default=None, help="Repeatable 1:1 crop: x,y,w,h or label:x,y,w,h.")
    p_crops.add_argument("--gutter", action="store_true", help="Extract 1:1 center-gutter seam and inner-edge strips.")
    p_crops.add_argument("--crop-size", type=int, default=300, help="Default window size in pixels for --grid/--gutter.")
    p_crops.add_argument("--cols", type=int, default=None, help="Grid columns for output loupe sheet.")
    p_crops.add_argument("--page", type=int, default=1, help="PDF page number (when input is a PDF).")
    p_crops.add_argument("--dpi", type=int, default=300, help="PDF rasterization DPI (default 300 for print inspection).")
    p_crops.add_argument("--no-overview", action="store_true", help="Omit annotated overview map above loupe tiles.")
    p_crops.add_argument("--fail-blank", action="store_true", help="Fail if any crop has luma std-dev < 1.0.")
    p_crops.add_argument("--json", default=None, help="Optional path to write JSON metrics.")
    p_crops.set_defaults(func=cmd_crops)

    p_diff = sub.add_parser("diff", help="Build Before | After | 5x Amplified Heat-Diff comparison.")
    p_diff.add_argument("before", help="Before image/PDF or directory.")
    p_diff.add_argument("after", help="After image/PDF or directory.")
    p_diff.add_argument("-o", "--output", required=True, help="Output PNG path (or directory for directory mode).")
    p_diff.add_argument("--amplify", type=float, default=5.0, help="Heat-diff amplification multiplier (default 5.0).")
    p_diff.add_argument("--threshold", type=int, default=0, help="Per-pixel max-channel delta threshold (default 0).")
    p_diff.add_argument("--page", type=int, default=1, help="PDF page number when diffing PDF files.")
    p_diff.add_argument("--dpi", type=int, default=150, help="PDF rasterization DPI.")
    p_diff.add_argument("--fail-max-changed-pct", type=float, default=None, help="Fail if changed_pct exceeds threshold.")
    p_diff.add_argument("--fail-max-delta", type=float, default=None, help="Fail if max_delta exceeds threshold.")
    p_diff.add_argument("--fail-if-identical", action="store_true", help="Fail if inputs are pixel-identical.")
    p_diff.add_argument("--json", default=None, help="Optional path to write JSON metrics.")
    p_diff.set_defaults(func=cmd_diff)

    p_seq = sub.add_parser("sequence", help="Detect adjacent-frame temporal pops/flicker in video or frame directories.")
    p_seq.add_argument("source", help="Video file (.mp4/.mov/...) or directory of sequential image frames.")
    p_seq.add_argument("-o", "--output-dir", required=True, help="Output directory for pops.png and sequence.json.")
    p_seq.add_argument("--top", type=int, default=6, help="Number of highest-jump adjacent frame pairs to render.")
    p_seq.add_argument("--fps", type=float, default=None, help="Optional extraction frame rate for video inputs.")
    p_seq.add_argument("--patch-size", type=int, default=16, help="Local patch window size in pixels for max_patch_delta.")
    p_seq.add_argument("--mad-sigma", type=float, default=6.0, help="Outlier threshold multiplier (median + sigma*MAD).")
    p_seq.add_argument("--min-delta", type=float, default=2.0, help="Minimum delta floor preventing zero-MAD false triggers.")
    p_seq.add_argument("--fail-pops", action="store_true", help="Fail if any outlier pop/flicker transition is detected.")
    p_seq.add_argument("--fail-max-pops", type=int, default=None, help="Fail if outlier count exceeds limit.")
    p_seq.add_argument("--json", default=None, help="Override JSON output path (default: <out_dir>/sequence.json).")
    p_seq.set_defaults(func=cmd_sequence)

    p_pdf = sub.add_parser("pdf", help="Inspect print PDF geometry, embedded fonts, bleed slivers, and CMYK TAC.")
    p_pdf.add_argument("pdf", help="Input PDF file.")
    p_pdf.add_argument("-o", "--output-dir", required=True, help="Output directory for geometry/TAC PNGs and pdf_proof.json.")
    p_pdf.add_argument("--bleed", type=float, default=0.125, help="Bleed allowance in inches (default 0.125).")
    p_pdf.add_argument("--safe", type=float, default=0.50, help="Outer safe margin inside trim in inches (default 0.50).")
    p_pdf.add_argument("--gutter", type=float, default=0.625, help="Gutter danger band inside trim in inches (default 0.625).")
    p_pdf.add_argument(
        "--binding-side",
        choices=("auto", "left", "right", "both", "center"),
        default="auto",
        help="Gutter placement (default auto: odd=left, even=right).",
    )
    p_pdf.add_argument("--barcode-back", action="store_true", help="Draw back-cover ISBN barcode zone (2.0x1.2in) on final page.")
    p_pdf.add_argument("--pages", default=None, help="Optional page subset spec (e.g. 1-4,8).")
    p_pdf.add_argument("--dpi", type=int, default=150, help="Rasterization DPI (default 150).")
    p_pdf.add_argument("--cell-width", type=int, default=520, help="Cell width for combined geometry.png and tac.png sheets.")
    p_pdf.add_argument("--tac-warn", type=float, default=240.0, help="TAC warning threshold percent (default 240).")
    p_pdf.add_argument("--tac-max", type=float, default=280.0, help="TAC over-limit threshold percent (default 280).")
    p_pdf.add_argument("--cmyk-profile", default=None, help="Optional ICC CMYK profile to separate RGB content for TAC.")
    p_pdf.add_argument("--fail-unembedded-fonts", action="store_true", help="Fail if any PDF font is not embedded.")
    p_pdf.add_argument("--fail-bleed-sliver", action="store_true", help="Fail if any page shows a bleed white-sliver.")
    p_pdf.add_argument("--fail-tac", type=float, default=None, help="Fail if max page TAC exceeds percentage threshold.")
    p_pdf.add_argument("--json", default=None, help="Override JSON output path (default: <out_dir>/pdf_proof.json).")
    p_pdf.set_defaults(func=cmd_pdf)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ProofError as exc:
        print(f"visual-proof: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
