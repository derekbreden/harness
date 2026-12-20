#!/usr/bin/env python3
"""Universal visual verification bench emitting labeled PNG proof sheets and JSON metrics."""

from __future__ import annotations

import argparse
import base64
import heapq
import html as html_mod
import io
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import zlib
from collections import deque
from pathlib import Path
from typing import Any, Callable, Iterator

import numpy as np
from PIL import Image, ImageChops, ImageCms, ImageDraw, ImageFilter, ImageFont, ImageOps, UnidentifiedImageError
from scipy.ndimage import maximum_filter, uniform_filter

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
MID_GRAY = (128, 128, 128)
CHECKER_LIGHT = 204
CHECKER_DARK = 153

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

# A pop is a frame (or two) whose neighbours on either side still match each other:
# the neighbours may differ by at most this share of the intrusion.
REVERT_RATIO = 0.5
# A stutter is one step 1.6-3x the steady motion around it (a dropped or duplicated frame).
STUTTER_MIN_RATIO = 1.6
STUTTER_MAX_RATIO = 3.0
STUTTER_STEADY_RATIO = 1.5
STUTTER_BLOCK_RATIO = 1.5
# A change confined to one small patch has to be this many times --min-delta to count;
# fainter local shimmer (compression refresh, a glow twinkling) is below what a viewer sees.
PATCH_FLOOR_FACTOR = 3.0
SIZE_TOLERANCE_IN = 0.01
DIFF_MAX_ROWS = 40


class ProofError(Exception):
    """Raised on invalid CLI arguments, unreadable inputs, or external tool errors."""


class ProofArgumentParser(argparse.ArgumentParser):
    """Usage errors exit 1 so exit code 2 always means a --fail-* gate tripped."""

    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(1, f"visual-proof: {message}\n")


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


# ---------------------------------------------------------------------------
# Image loading: upright, transparency preserved until it is composited on purpose
# ---------------------------------------------------------------------------
def normalize_mode(im: Image.Image) -> Image.Image:
    """Return RGB, or RGBA when the image really carries transparency."""
    if im.mode in ("I", "F") or im.mode.startswith("I;16"):
        arr = np.asarray(im, dtype=np.float32)
        if arr.size and float(arr.max()) > 255.0:
            arr = arr / 257.0
        return Image.fromarray(np.clip(np.rint(arr), 0, 255).astype(np.uint8)).convert("RGB")
    has_alpha = im.mode in ("RGBA", "LA", "PA", "La", "RGBa") or "transparency" in im.info
    if not has_alpha:
        return im if im.mode == "RGB" else im.convert("RGB")
    rgba = im.convert("RGBA")
    if rgba.getextrema()[3][0] == 255:
        return rgba.convert("RGB")
    return rgba


def open_image(path: Path) -> Image.Image:
    """Open an image upright (EXIF orientation applied) as RGB, or RGBA when it has transparency."""
    try:
        with Image.open(path) as im:
            im.load()
            upright = ImageOps.exif_transpose(im)
            return normalize_mode(im.copy() if upright is im else upright)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as exc:
        raise ProofError(f"cannot read image {path}: {exc}") from exc


def checkerboard(size: tuple[int, int], cell: int = 8) -> Image.Image:
    w, h = size
    cell = max(1, cell)
    row = (np.arange(w) // cell) % 2
    col = (np.arange(h) // cell) % 2
    grid = np.where(row[None, :] ^ col[:, None], CHECKER_DARK, CHECKER_LIGHT).astype(np.uint8)
    return Image.fromarray(grid).convert("RGB")


def flatten(img: Image.Image, bg: Any = "checker", cell: int = 8) -> Image.Image:
    """Composite transparency onto a checkerboard (or a flat RGB colour); opaque images pass through."""
    if img.mode == "RGB":
        return img
    if img.mode != "RGBA":
        img = normalize_mode(img)
        if img.mode == "RGB":
            return img
    base = checkerboard(img.size, cell) if bg == "checker" else Image.new("RGB", img.size, bg)
    base.paste(img, (0, 0), img)
    return base


def rec709_luma(img: Image.Image) -> np.ndarray:
    """Rec.709 luma; transparency is composited onto mid-gray first."""
    arr = np.asarray(flatten(img, MID_GRAY), dtype=np.float32)
    return 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]


def resize_contain(img: Image.Image, max_w: int, max_h: int) -> Image.Image:
    w, h = img.size
    scale = min(max_w / max(w, 1), max_h / max(h, 1))
    nw = max(1, int(round(w * scale)))
    nh = max(1, int(round(h * scale)))
    if (nw, nh) == (w, h):
        return img.copy()
    return img.resize((nw, nh), Image.Resampling.LANCZOS)


def require_image_output(path: Path, flag: str = "-o") -> None:
    if path.suffix.lower() not in IMAGE_EXTS:
        raise ProofError(f"{flag} {path} needs an image extension ({', '.join(sorted(IMAGE_EXTS))})")


def note_skipped(skipped: list[str]) -> None:
    if skipped:
        names = ", ".join(Path(s).name for s in skipped[:8]) + (" ..." if len(skipped) > 8 else "")
        print(f"visual-proof: skipped {len(skipped)} unsupported file(s): {names}", file=sys.stderr)


def list_image_dir(directory: Path, skipped: list[str] | None = None) -> list[Path]:
    """Supported images in a directory, naturally sorted; other visible files are recorded as skipped."""
    found: list[Path] = []
    for f in sorted(directory.iterdir(), key=lambda x: natural_key(x.name)):
        if not f.is_file() or f.name.startswith("."):
            continue
        if f.suffix.lower() in IMAGE_EXTS:
            found.append(f)
        elif skipped is not None:
            skipped.append(str(f))
    return found


def parse_page_spec(spec: str | None, total_pages: int) -> list[int]:
    if not spec:
        return list(range(1, total_pages + 1))
    pages: set[int] = set()
    try:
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
    except ValueError as exc:
        raise ProofError(f"invalid --pages value {spec!r}; use page numbers and ranges such as 1-4,8") from exc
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
    png = Path(f"{prefix}.png")
    try:
        with Image.open(png) as im:
            return normalize_mode(im.copy())
    finally:
        png.unlink(missing_ok=True)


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
            "-jpegopt",
            "quality=100",
            "-singlefile",
            str(pdf_path),
            str(prefix),
        ],
        "pdftoppm",
    )
    jpg = Path(f"{prefix}.jpg")
    try:
        with Image.open(jpg) as im:
            if im.mode != "CMYK":
                im = im.convert("CMYK")
            return np.asarray(im, dtype=np.float32)
    finally:
        jpg.unlink(missing_ok=True)


def iter_image_items(
    paths: list[Path],
    dpi: int = 150,
    pages: list[int] | None = None,
    skipped: list[str] | None = None,
) -> Iterator[tuple[str, str, Image.Image]]:
    """Yield (label, source path, image) one at a time so no caller holds every input at full size."""
    count = 0
    with tempfile.TemporaryDirectory(prefix="visual_proof_pdf_") as td:
        tmp = Path(td)
        for raw in paths:
            p = raw.expanduser()
            if not p.exists():
                raise ProofError(f"input does not exist: {raw}")
            if p.is_dir():
                for f in list_image_dir(p, skipped):
                    count += 1
                    yield f.name, str(f.resolve()), open_image(f)
            elif p.suffix.lower() == ".pdf":
                total = pdf_page_count(p)
                for pg in pages if pages is not None else range(1, total + 1):
                    if pg < 1 or pg > total:
                        raise ProofError(f"page {pg} out of bounds for {p} ({total} pages)")
                    count += 1
                    yield f"{p.name} p{pg}", str(p.resolve()), render_pdf_page_rgb(p, pg, dpi, tmp)
            elif p.suffix.lower() in IMAGE_EXTS:
                count += 1
                yield p.name, str(p.resolve()), open_image(p)
            else:
                raise ProofError(f"unsupported input file type: {p}")
    if count == 0:
        raise ProofError("no supported images or PDF pages found in inputs")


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
        fitted = [flatten(t[0]) for t in tiles]
        box_w = max(im.width for im in fitted)
        box_h = max(im.height for im in fitted)
    else:
        max_h_cap = cell_h if cell_h is not None else int(cell_w * 1.45)
        fitted = [flatten(resize_contain(t[0], cell_w, max_h_cap)) for t in tiles]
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
    base = flatten(img).convert("RGBA")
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
    return flatten(Image.alpha_composite(base, ov))


def overlay_yt_banner(img: Image.Image) -> Image.Image:
    base = flatten(img).convert("RGBA")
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
    return flatten(Image.alpha_composite(base, ov))


def center_square(img: Image.Image) -> Image.Image:
    w, h = img.size
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    return img.crop((left, top, left + side, top + side))


def render_circle_mask_sheet(items: list[tuple[str, Image.Image]], diameter: int = 200) -> Image.Image:
    """Circular avatar preview on light and dark cards; transparent art stays transparent."""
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

    for idx, (name, square) in enumerate(items):
        r, c = divmod(idx, cols)
        x = pad + c * (col_w + pad)
        y = title_h + pad + r * (row_h + pad)
        sq = square if square.size == (diameter, diameter) else square.resize((diameter, diameter), Image.Resampling.LANCZOS)
        paste_mask = ImageChops.multiply(mask, sq.getchannel("A")) if sq.mode == "RGBA" else mask
        # Light and dark half-cards
        half_w = col_w // 2
        draw.rectangle((x, y, x + half_w, y + diameter + 20), fill=(248, 250, 252))
        draw.rectangle((x + half_w, y, x + col_w, y + diameter + 20), fill=(15, 17, 22))
        draw.rectangle((x, y, x + col_w, y + row_h), outline=BORDER_SUBTLE, width=1)
        lx = x + (half_w - diameter) // 2
        dx = x + half_w + (half_w - diameter) // 2
        cy = y + 10
        canvas.paste(sq, (lx, cy), paste_mask)
        canvas.paste(sq, (dx, cy), paste_mask)
        draw.ellipse((lx, cy, lx + diameter - 1, cy + diameter - 1), outline=(203, 213, 225), width=1)
        draw.ellipse((dx, cy, dx + diameter - 1, cy + diameter - 1), outline=(71, 85, 105), width=1)
        draw.rectangle((x + 1, y + diameter + 20, x + col_w - 1, y + row_h - 1), fill=CARD_BG)
        draw.text((x + 10, y + diameter + 25), fit_text(draw, name, lbl_font, col_w - 20), fill=TEXT_LIGHT, font=lbl_font)
    return canvas


def render_icon_ladder_sheet(items: list[tuple[str, Image.Image]]) -> Image.Image:
    """Icon at 180/64/48/32/16 px on light and dark strips; transparent art is pasted through its alpha."""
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
    for idx, (name, sq) in enumerate(items):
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
                canvas.paste(icon, (cx, iy), icon if icon.mode == "RGBA" else None)
                tag = f"{sz}px"
                tw, _ = text_size(draw, tag, sz_font)
                draw.text((cx + max(0, (sz - tw) // 2), strip_y + max(ICON_LADDER_SIZES) + 10), tag, fill=txt_col, font=sz_font)
                cx += sz + gap
    return canvas


# ---------------------------------------------------------------------------
# Pixel diff: exact changed-pixel counts over premultiplied RGB and alpha
# ---------------------------------------------------------------------------
def diff_arrays(before: Image.Image, after: Image.Image, threshold: int = 0) -> tuple[np.ndarray, dict[str, Any]]:
    """Per-pixel largest channel difference (alpha included) and exact change metrics.

    Colour is compared premultiplied by alpha, so colour hidden under fully transparent pixels
    never counts and an alpha-only edit always does. Images of different sizes are padded with
    transparency, which makes the uncovered area count as changed.
    """
    size_mismatch = before.size != after.size
    w = max(before.width, after.width)
    h = max(before.height, after.height)
    use_alpha = before.mode == "RGBA" or after.mode == "RGBA" or size_mismatch

    def prepare(img: Image.Image) -> np.ndarray:
        if not use_alpha:
            return np.asarray(flatten(img, MID_GRAY))
        rgba = img if img.mode == "RGBA" else img.convert("RGBA")
        if rgba.size != (w, h):
            padded = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            padded.paste(rgba, (0, 0))
            rgba = padded
        return np.asarray(rgba)

    b = prepare(before)
    a = prepare(after)
    max_alpha_delta = 0.0
    if use_alpha:
        b_alpha = b[:, :, 3].astype(np.uint16)
        a_alpha = a[:, :, 3].astype(np.uint16)
        b_rgb = ((b[:, :, :3].astype(np.uint16) * b_alpha[:, :, None] + 127) // 255).astype(np.int16)
        a_rgb = ((a[:, :, :3].astype(np.uint16) * a_alpha[:, :, None] + 127) // 255).astype(np.int16)
        d_alpha = np.abs(a_alpha.astype(np.int16) - b_alpha.astype(np.int16))
        d_rgb = np.abs(a_rgb - b_rgb)
        mag = np.maximum(d_rgb.max(axis=2), d_alpha)
        max_alpha_delta = float(d_alpha.max()) if d_alpha.size else 0.0
    else:
        d_rgb = np.abs(a.astype(np.int16) - b.astype(np.int16))
        mag = d_rgb.max(axis=2)

    total = int(w * h)
    changed_pixels = int(np.count_nonzero(mag > threshold))
    metrics = {
        "width": w,
        "height": h,
        "size_mismatch": size_mismatch,
        "before_size": list(before.size),
        "after_size": list(after.size),
        "changed_pixels": changed_pixels,
        "total_pixels": total,
        "changed_pct": round(100.0 * changed_pixels / max(total, 1), 6),
        "max_delta": float(mag.max()) if total else 0.0,
        "max_alpha_delta": max_alpha_delta,
        "mean_abs_delta": round(float(d_rgb.mean()), 4) if total else 0.0,
        "threshold": threshold,
    }
    return mag, metrics


def changed_pct_exact(metrics: dict[str, Any]) -> float:
    return 100.0 * metrics["changed_pixels"] / max(metrics["total_pixels"], 1)


def heat_colours(t: np.ndarray) -> np.ndarray:
    """4-stop thermal palette for magnitudes scaled to 0..1."""
    heat = np.zeros(t.shape + (3,), dtype=np.float32)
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
    return heat


def heat_panel(mag: np.ndarray, context: Image.Image, size: tuple[int, int], amplify: float, threshold: int) -> Image.Image:
    """Colourise |delta| at panel size over a dimmed copy of the image.

    Magnitudes are max-pooled, never averaged, so a single changed pixel in a large image
    still lights a visible dot.
    """
    tw, th = size
    h, w = mag.shape
    if tw < w or th < h:
        ky = (math.ceil(h / th) + 2) | 1
        kx = (math.ceil(w / tw) + 2) | 1
        pooled = maximum_filter(mag, size=(ky, kx), mode="nearest")
        rows = np.minimum(((np.arange(th) + 0.5) * h / th).astype(np.intp), h - 1)
        cols = np.minimum(((np.arange(tw) + 0.5) * w / tw).astype(np.intp), w - 1)
        small = maximum_filter(pooled[np.ix_(rows, cols)].astype(np.float32), size=3, mode="nearest")
    else:
        rows = np.minimum((np.arange(th) * h / th).astype(np.intp), h - 1)
        cols = np.minimum((np.arange(tw) * w / tw).astype(np.intp), w - 1)
        small = mag[np.ix_(rows, cols)].astype(np.float32)

    ctx = flatten(context, MID_GRAY)
    if ctx.size != (tw, th):
        ctx = ctx.resize((tw, th), Image.Resampling.BILINEAR)
    c = np.asarray(ctx, dtype=np.float32)
    gray = 0.2126 * c[:, :, 0] + 0.7152 * c[:, :, 1] + 0.0722 * c[:, :, 2]
    base = np.stack([gray * 0.22, gray * 0.23, gray * 0.26], axis=2)
    heat = heat_colours(np.clip(small * amplify / 255.0, 0.0, 1.0))
    out = np.where((small > threshold)[:, :, None], heat, base)
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))


def format_pct(pct: float) -> str:
    if pct == 0:
        return "0%"
    if pct < 0.01:
        return "<0.01%"
    return f"{pct:.2f}%"


def render_diff_row(
    before: Image.Image,
    after: Image.Image,
    mag: np.ndarray,
    metrics: dict[str, Any],
    row_title: str,
    panel_w: int = 420,
    stripe_color: tuple[int, int, int] | None = None,
    amplify: float = 5.0,
    headers: tuple[str, str] = ("Before", "After"),
) -> Image.Image:
    pad = 12
    header_h = 34
    sub_h = 22
    max_h = int(panel_w * 1.4)
    b_panel = flatten(resize_contain(before, panel_w, max_h))
    a_panel = flatten(resize_contain(after, panel_w, max_h))
    scale = min(panel_w / max(metrics["width"], 1), max_h / max(metrics["height"], 1))
    heat_size = (max(1, int(round(metrics["width"] * scale))), max(1, int(round(metrics["height"] * scale))))
    panels = [b_panel, a_panel, heat_panel(mag, a_panel, heat_size, amplify, metrics["threshold"])]
    pw = max(p.width for p in panels)
    ph = max(p.height for p in panels)
    row_w = pad + 3 * (pw + pad)
    row_h = header_h + sub_h + ph + pad * 2

    canvas = Image.new("RGB", (row_w, row_h), CARD_BG)
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, 0, row_w, header_h), fill=HEADER_BG)

    pct = changed_pct_exact(metrics)
    unchanged = metrics["changed_pixels"] == 0 and not metrics["size_mismatch"]
    status_color = stripe_color if stripe_color is not None else (ACCENT_GREEN if unchanged else ACCENT_AMBER if pct < 5 else ACCENT_RED)
    stat_line = (
        f"{row_title}  |  changed: {metrics['changed_pixels']:,} px ({format_pct(pct)})  "
        f"max_delta: {metrics['max_delta']:.0f}  mean_abs: {metrics['mean_abs_delta']:.2f}"
    )
    if metrics["size_mismatch"]:
        stat_line += f"  [SIZE MISMATCH {metrics['before_size']} vs {metrics['after_size']}]"
    draw.rectangle((0, 0, 5, header_h), fill=status_color)
    draw.text((14, 9), fit_text(draw, stat_line, load_font(12), row_w - 24), fill=TEXT_LIGHT, font=load_font(12))

    sub_font = load_font(11)
    for idx, (im, lbl) in enumerate(zip(panels, (*headers, f"{amplify:g}x Amplified Heat-Diff (max-pooled)"))):
        x = pad + idx * (pw + pad)
        y = header_h + 6
        draw.text((x, y), fit_text(draw, lbl, sub_font, pw), fill=TEXT_MUTED, font=sub_font)
        ix = x + (pw - im.width) // 2
        iy = y + sub_h + (ph - im.height) // 2
        draw.rectangle((x - 1, y + sub_h - 1, x + pw, y + sub_h + ph), outline=BORDER_SUBTLE, width=1)
        canvas.paste(im, (ix, iy))
    return canvas


def stack_rows(rows: list[Image.Image], header: str) -> Image.Image:
    pad = 12
    title_h = 44
    sheet_w = max(r.width for r in rows) + 2 * pad
    sheet_h = title_h + pad + sum(r.height + pad for r in rows)
    sheet = Image.new("RGB", (sheet_w, sheet_h), BG_DARK)
    draw = ImageDraw.Draw(sheet)
    draw.rectangle((0, 0, sheet_w, title_h), fill=HEADER_BG)
    draw.text((pad, 12), fit_text(draw, header, load_font(15), sheet_w - 2 * pad), fill=TEXT_LIGHT, font=load_font(15))
    cy = title_h + pad
    for r in rows:
        sheet.paste(r, (pad, cy))
        cy += r.height + pad
    return sheet


def write_json_if(path: Path | None, payload: dict[str, Any]) -> None:
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def compact_json(payload: dict[str, Any]) -> str:
    """JSON with one line per top-level key and per list element, so a summary stays short."""
    lines = ["{"]
    items = list(payload.items())
    for i, (key, value) in enumerate(items):
        comma = "," if i < len(items) - 1 else ""
        if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
            lines.append(f"  {json.dumps(key)}: [")
            lines.extend(f"    {json.dumps(v)}{',' if j < len(value) - 1 else ''}" for j, v in enumerate(value))
            lines.append(f"  ]{comma}")
        else:
            lines.append(f"  {json.dumps(key)}: {json.dumps(value)}{comma}")
    lines.append("}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Subcommand 1: sheet
# ---------------------------------------------------------------------------
def squint_tile(gray: Image.Image, blur_pct: float, blur_radius: float | None, work_max: int = 960) -> tuple[Image.Image, float, float, float]:
    """Blur a grayscale image by a radius tied to its short side.

    Returns (blurred image, p05, p95, radius in source pixels). The blur runs on a copy of at
    most `work_max` px so the squint looks the same whatever the source resolution.
    """
    w, h = gray.size
    scale = min(1.0, work_max / max(w, h, 1))
    work = gray if scale >= 1.0 else gray.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.Resampling.BOX)
    source_radius = blur_radius if blur_radius is not None else max(0.5, min(w, h) * blur_pct / 100.0)
    blurred = work.filter(ImageFilter.GaussianBlur(radius=max(0.3, source_radius * scale)))
    arr = np.asarray(blurred, dtype=np.float32)
    return blurred, float(np.percentile(arr, 5)), float(np.percentile(arr, 95)), float(source_radius)


def make_thumb(img: Image.Image, width: int = 150) -> Image.Image:
    """Exact-width thumbnail (default 150 px), transparency shown on a checkerboard."""
    w, h = img.size
    th = max(1, int(round(h * (width / max(w, 1)))))
    return flatten(img.resize((width, th), Image.Resampling.LANCZOS), cell=6)


def cmd_sheet(args: argparse.Namespace) -> int:
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cell_w = args.cell_width
    cell_h = int(cell_w * 1.45)

    contact_tiles: list[tuple[Image.Image, str, str]] = []
    squint_tiles: list[tuple[Image.Image, str, str]] = []
    thumb_tiles: list[tuple[Image.Image, str, str]] = []
    circle_items: list[tuple[str, Image.Image]] = []
    ladder_items: list[tuple[str, Image.Image]] = []
    item_metrics: list[dict[str, Any]] = []
    failed_gates: list[str] = []
    skipped: list[str] = []

    # Each input is reduced to cell-sized tiles as soon as its metrics are taken.
    for label, src, img in iter_image_items([Path(p) for p in args.paths], dpi=args.dpi, skipped=skipped):
        w, h = img.size
        has_alpha = img.mode == "RGBA"
        luma = rec709_luma(img)
        luma_mean = float(luma.mean())
        luma_std = float(luma.std())
        gray_img = Image.fromarray(np.clip(np.rint(luma), 0, 255).astype(np.uint8))
        del luma
        squint_img, p05, p95, radius = squint_tile(gray_img, args.blur_pct, args.blur_radius)
        del gray_img
        spread = p95 - p05

        tile = flatten(resize_contain(img, cell_w, cell_h))
        if args.yt_thumb:
            tile = overlay_yt_thumb(tile)
        if args.yt_banner:
            tile = overlay_yt_banner(tile)
        contact_tiles.append((tile, label, f"{w}x{h} ({w / max(h, 1):.2f}:1)" + ("  alpha" if has_alpha else "")))
        squint_tiles.append((resize_contain(squint_img, cell_w, cell_h), label, f"Y mean={luma_mean:.1f}  spread={spread:.1f}"))

        thumb = make_thumb(img)
        if args.yt_thumb:
            thumb = overlay_yt_thumb(thumb)
        thumb_tiles.append((thumb, label, f"150x{thumb.height}"))

        if args.circle_mask or args.icon_ladder:
            square = center_square(img)
            if args.circle_mask:
                circle_items.append((label, square.resize((200, 200), Image.Resampling.LANCZOS)))
            if args.icon_ladder:
                side = min(square.width, 2 * max(ICON_LADDER_SIZES))
                ladder_items.append((label, square if square.width == side else square.resize((side, side), Image.Resampling.LANCZOS)))

        item_metrics.append(
            {
                "label": label,
                "source": src,
                "width": w,
                "height": h,
                "aspect": round(w / max(h, 1), 4),
                "has_alpha": has_alpha,
                "luma_mean": round(luma_mean, 2),
                "luma_std": round(luma_std, 2),
                "squint_blur_px": round(radius, 2),
                "squint_p05": round(p05, 2),
                "squint_p95": round(p95, 2),
                "value_spread": round(spread, 2),
            }
        )
        if args.fail_low_contrast is not None and spread < args.fail_low_contrast:
            failed_gates.append(f"low-contrast:{label} (spread {spread:.1f} < {args.fail_low_contrast})")
        del img

    count = len(item_metrics)
    cols = args.cols or min(count, 4)
    blur_note = f"blur r={args.blur_radius:g}px" if args.blur_radius is not None else f"blur {args.blur_pct:g}% of short side"

    outputs: dict[str, str] = {}
    contact_path = out_dir / "contact.png"
    compose_labeled_grid(contact_tiles, cols=cols, cell_w=cell_w, title=f"Contact Sheet ({count} items)").save(contact_path)
    outputs["contact"] = str(contact_path.resolve())

    squint_path = out_dir / "squint.png"
    compose_labeled_grid(squint_tiles, cols=cols, cell_w=cell_w, title=f"Rec.709 Squint Value Test ({blur_note})").save(squint_path)
    outputs["squint"] = str(squint_path.resolve())

    thumb_path = out_dir / "thumb150.png"
    compose_labeled_grid(
        thumb_tiles,
        cols=min(count, 6),
        cell_w=150,
        title="150px Silhouette (1:1 @ 150px)",
        exact_size=True,
    ).save(thumb_path)
    outputs["thumb150"] = str(thumb_path.resolve())

    if args.circle_mask:
        circle_path = out_dir / "circle_mask.png"
        render_circle_mask_sheet(circle_items).save(circle_path)
        outputs["circle_mask"] = str(circle_path.resolve())

    if args.icon_ladder:
        icon_path = out_dir / "icon_ladder.png"
        render_icon_ladder_sheet(ladder_items).save(icon_path)
        outputs["icon_ladder"] = str(icon_path.resolve())

    payload = {
        "subcommand": "sheet",
        "count": count,
        "overlays": {
            "yt_thumb": args.yt_thumb,
            "yt_banner": args.yt_banner,
            "circle_mask": args.circle_mask,
            "icon_ladder": args.icon_ladder,
        },
        "items": item_metrics,
        "skipped_inputs": skipped,
        "outputs": outputs,
        "failed_gates": failed_gates,
    }
    json_path = Path(args.json) if args.json else out_dir / "sheet.json"
    write_json_if(json_path, payload)
    print(json.dumps(payload, indent=2))
    note_skipped(skipped)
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


def cmd_crops(args: argparse.Namespace) -> int:
    out_path = Path(args.output)
    require_image_output(out_path)
    source = iter_image_items([Path(args.image)], dpi=args.dpi, pages=[args.page])
    try:
        src_label, src_path, img = next(source)
    finally:
        source.close()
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
            if x < 0 or y < 0 or x + w > img_w or y + h > img_h:
                raise ProofError(f"--roi {raw} lies outside the {img_w}x{img_h} image")
            selected.append((lbl, x, y, w, h, False))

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
        # Outer left/right edge strips at mid-height
        mid_y = max(0, (img_h - gh) // 2)
        selected.append(("edge-left", 0, mid_y, gw, gh, False))
        selected.append(("edge-right", max(0, img_w - gw), mid_y, gw, gh, False))

    crop_tiles: list[tuple[Image.Image, str, str]] = []
    crop_metrics: list[dict[str, Any]] = []
    failed_gates: list[str] = []

    for idx, (lbl, x, y, w, h, is_gutter) in enumerate(selected, start=1):
        raw_patch = img.crop((x, y, x + w, y + h))
        luma = rec709_luma(raw_patch)
        std = float(luma.std())
        patch = flatten(raw_patch)
        if is_gutter:
            if patch is raw_patch:
                patch = patch.copy()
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
        ov_img = flatten(resize_contain(img, ov_max_w, 260))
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

    out_path.parent.mkdir(parents=True, exist_ok=True)
    final_img.save(out_path)

    payload = {
        "subcommand": "crops",
        "source": src_path,
        "source_size": [img_w, img_h],
        "has_alpha": img.mode == "RGBA",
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
def diff_units(path: Path, page: int | None) -> list[int | None]:
    """What one diff input contributes: every PDF page (or the one requested), or a single image."""
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        total = pdf_page_count(path)
        if page is None:
            return list(range(1, total + 1))
        if page < 1 or page > total:
            raise ProofError(f"page {page} out of bounds for {path} ({total} pages)")
        return [page]
    if suffix in IMAGE_EXTS:
        return [None]
    raise ProofError(f"unsupported input file type: {path}")


def load_diff_unit(path: Path, unit: int | None, dpi: int, tmp: Path) -> Image.Image:
    return open_image(path) if unit is None else render_pdf_page_rgb(path, unit, dpi, tmp)


def cmd_diff(args: argparse.Namespace) -> int:
    before_p = Path(args.before).expanduser()
    after_p = Path(args.after).expanduser()
    out_p = Path(args.output).expanduser()
    if not before_p.exists():
        raise ProofError(f"before path does not exist: {before_p}")
    if not after_p.exists():
        raise ProofError(f"after path does not exist: {after_p}")
    if before_p.is_dir() != after_p.is_dir():
        raise ProofError("before and after must both be files or both be directories")

    failed_gates: list[str] = []
    skipped: list[str] = []
    only_before: list[str] = []
    only_after: list[str] = []
    page_counts: list[int] | None = None
    Loader = Callable[[Path], Image.Image]
    units: list[tuple[str, str, str, Loader, Loader]] = []

    if before_p.is_dir():
        mode = "directory"
        b_files = {f.name: f for f in list_image_dir(before_p, skipped)}
        a_files = {f.name: f for f in list_image_dir(after_p, skipped)}
        common = sorted(set(b_files) & set(a_files), key=natural_key)
        only_before = sorted(set(b_files) - set(a_files), key=natural_key)
        only_after = sorted(set(a_files) - set(b_files), key=natural_key)
        if not common:
            raise ProofError(f"no matching image filenames between {before_p} and {after_p}")
        for name in common:
            units.append(
                (
                    name,
                    str(b_files[name].resolve()),
                    str(a_files[name].resolve()),
                    lambda tmp, p=b_files[name]: open_image(p),
                    lambda tmp, p=a_files[name]: open_image(p),
                )
            )
    else:
        b_units = diff_units(before_p, args.page)
        a_units = diff_units(after_p, args.page)
        mode = "pair" if len(b_units) == 1 and len(a_units) == 1 else "pages"
        if mode == "pages":
            page_counts = [len(b_units), len(a_units)]
        for bu, au in zip(b_units, a_units):
            if mode == "pair":
                b_label = before_p.name if bu is None else f"{before_p.name} p{bu}"
                a_label = after_p.name if au is None else f"{after_p.name} p{au}"
                name = f"{b_label} -> {a_label}"
            else:
                name = f"page {bu}" if bu == au else f"page {bu} -> {au}"
            units.append(
                (
                    name,
                    str(before_p.resolve()),
                    str(after_p.resolve()),
                    lambda tmp, u=bu: load_diff_unit(before_p, u, args.dpi, tmp),
                    lambda tmp, u=au: load_diff_unit(after_p, u, args.dpi, tmp),
                )
            )

    dir_output = mode != "pair" and out_p.suffix == ""
    if not dir_output:
        require_image_output(out_p)
    if dir_output:
        out_p.mkdir(parents=True, exist_ok=True)
    else:
        out_p.parent.mkdir(parents=True, exist_ok=True)

    pairs: list[dict[str, Any]] = []
    changed_rows: list[tuple[float, int, Image.Image]] = []
    sample_rows: list[Image.Image] = []
    with tempfile.TemporaryDirectory(prefix="visual_proof_diff_") as td:
        tmp = Path(td)
        for idx, (name, b_src, a_src, load_b, load_a) in enumerate(units):
            b_im = load_b(tmp)
            a_im = load_a(tmp)
            mag, metrics = diff_arrays(b_im, a_im, threshold=args.threshold)
            metrics["amplify"] = args.amplify
            differs = metrics["changed_pixels"] > 0 or metrics["size_mismatch"]
            entry = {"name": name, "before": b_src, "after": a_src, **metrics}
            keep_row = mode == "pair" or dir_output or differs or len(sample_rows) < 3
            if keep_row:
                row = render_diff_row(b_im, a_im, mag, metrics, name, amplify=args.amplify)
                if mode == "pair":
                    row.save(out_p)
                    entry["output"] = str(out_p.resolve())
                else:
                    if dir_output:
                        per_pair = out_p / f"diff_{re.sub(r'[^A-Za-z0-9._-]+', '_', Path(name).stem)}.png"
                        row.save(per_pair)
                        entry["output"] = str(per_pair.resolve())
                    if differs:
                        heapq.heappush(changed_rows, (changed_pct_exact(metrics), -idx, row))
                        if len(changed_rows) > DIFF_MAX_ROWS:
                            heapq.heappop(changed_rows)
                    elif len(sample_rows) < 3:
                        sample_rows.append(row)
            pairs.append(entry)
            del b_im, a_im, mag

    def gate_checks(entries: list[dict[str, Any]]) -> None:
        worst_pct = max(changed_pct_exact(p) for p in entries)
        worst_delta = max(p["max_delta"] for p in entries)
        if args.fail_max_changed_pct is not None and worst_pct > args.fail_max_changed_pct:
            failed_gates.append(f"max-changed-pct:{worst_pct:.6g}>{args.fail_max_changed_pct:g}")
        if args.fail_max_delta is not None and worst_delta > args.fail_max_delta:
            failed_gates.append(f"max-delta:{worst_delta:g}>{args.fail_max_delta:g}")

    gate_checks(pairs)
    unmatched = bool(only_before or only_after) or (page_counts is not None and page_counts[0] != page_counts[1])
    if unmatched and not args.allow_unmatched:
        if page_counts is not None:
            failed_gates.append(f"page-count-mismatch:{page_counts[0]}!={page_counts[1]}")
        else:
            failed_gates.append(f"unmatched-files:-{len(only_before)}/+{len(only_after)}")
    identical = not unmatched and all(p["changed_pixels"] == 0 and not p["size_mismatch"] for p in pairs)
    if args.fail_if_identical and identical:
        failed_gates.append("identical-inputs")

    if mode == "pair":
        payload = {
            "subcommand": "diff",
            "mode": "pair",
            **pairs[0],
            "failed_gates": failed_gates,
        }
        payload.pop("name", None)
        write_json_if(Path(args.json) if args.json else None, payload)
        print(json.dumps(payload, indent=2))
        return EXIT_GATE_FAILED if failed_gates else 0

    differing = [p for p in pairs if p["changed_pixels"] > 0 or p["size_mismatch"]]
    changed_pixels = int(sum(p["changed_pixels"] for p in pairs))
    avg_changed = float(np.mean([changed_pct_exact(p) for p in pairs]))
    max_delta = float(max(p["max_delta"] for p in pairs))
    mean_abs = float(np.mean([p["mean_abs_delta"] for p in pairs]))
    shown = [row for _, _, row in sorted(changed_rows, key=lambda r: (-r[0], -r[1]))] or sample_rows
    kind = "Directory" if mode == "directory" else "Page"
    hdr = f"{kind} Diff ({len(pairs)} matched, {len(differing)} differ)  |  changed: {changed_pixels:,} px  max_delta: {max_delta:.0f}"
    if page_counts is not None and page_counts[0] != page_counts[1]:
        hdr += f"  |  PAGE COUNT {page_counts[0]} vs {page_counts[1]}"
    if only_before or only_after:
        hdr += f"  |  unmatched: -{len(only_before)}/+{len(only_after)}"
    if len(differing) > len(changed_rows):
        hdr += f"  |  showing the {len(changed_rows)} most changed"
    elif not differing:
        hdr += "  |  no differences; first pairs shown as a sample"
    summary_png = (out_p / "diff_summary.png") if dir_output else out_p
    stack_rows(shown, hdr).save(summary_png)

    payload = {
        "subcommand": "diff",
        "mode": mode,
        "before": str(before_p.resolve()),
        "after": str(after_p.resolve()),
        "matched_count": len(pairs),
        "differing_count": len(differing),
        "only_in_before": only_before,
        "only_in_after": only_after,
        "page_counts": page_counts,
        "changed_pixels": changed_pixels,
        "changed_pct": round(avg_changed, 6),
        "max_delta": round(max_delta, 4),
        "mean_abs_delta": round(mean_abs, 4),
        "pairs": pairs,
        "skipped_inputs": skipped,
        "output": str(summary_png.resolve()),
        "failed_gates": failed_gates,
    }
    json_path = Path(args.json) if args.json else (out_p / "diff.json" if dir_output else None)
    write_json_if(json_path, payload)
    print(json.dumps(payload, indent=2))
    note_skipped(skipped)
    return EXIT_GATE_FAILED if failed_gates else 0


# ---------------------------------------------------------------------------
# Subcommand 4: sequence
# ---------------------------------------------------------------------------
def block_sums(values: np.ndarray, rows: int = 6, cols: int = 8) -> np.ndarray:
    """Sum a map over a coarse rows x cols grid."""
    h, w = values.shape
    bh, bw = max(1, h // rows), max(1, w // cols)
    rows, cols = min(rows, h // bh), min(cols, w // bw)
    return values[: bh * rows, : bw * cols].reshape(rows, bh, cols, bw).sum(axis=(1, 3))


def luma_of(rgb: np.ndarray) -> np.ndarray:
    f = rgb.astype(np.float32)
    return 0.2126 * f[:, :, 0] + 0.7152 * f[:, :, 1] + 0.0722 * f[:, :, 2]


def video_filter_chain(fps: float | None, analysis_size: int) -> str | None:
    parts: list[str] = []
    if fps is not None:
        parts.append(f"fps={fps:g}")
    if analysis_size > 0:
        s = analysis_size
        parts.append(f"scale=w='if(gte(iw,ih),min(iw,{s}),-2)':h='if(gte(iw,ih),-2,min(ih,{s}))':flags=area")
    return ",".join(parts) or None


def parse_frame_rate(text: str) -> float | None:
    """Frames per second from ffprobe's rational ("30/1", "30000/1001,"); None when it gives none."""
    match = re.search(r"(\d+)(?:/(\d+))?", text)
    if not match:
        return None
    den = int(match.group(2) or 1)
    fps = int(match.group(1)) / den if den else 0.0
    return fps if fps > 0 else None


def probe_video(src: Path, vf: str | None) -> tuple[tuple[int, int], float | None]:
    """Size of the frames ffmpeg will emit through the filter chain, and the stream frame rate."""
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(src)]
    if vf:
        cmd += ["-vf", vf]
    cmd += ["-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"]
    try:
        proc = subprocess.run(cmd, capture_output=True, check=False)
    except FileNotFoundError as exc:
        raise ProofError("required command not found: ffmpeg") from exc
    if proc.returncode != 0 or not proc.stdout:
        raise ProofError(f"ffmpeg failed: {proc.stderr.decode(errors='replace').strip() or 'no video frames'}")
    with Image.open(io.BytesIO(proc.stdout)) as im:
        size = im.size
    try:
        rate = run_cmd(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=avg_frame_rate", "-of", "csv=p=0", str(src)],
            "ffprobe",
        )
    except ProofError:
        rate = ""
    return size, parse_frame_rate(rate)


def iter_video_frames(
    src: Path, vf: str | None, size: tuple[int, int], start: float | None = None, end: float | None = None
) -> Iterator[np.ndarray]:
    """Decoded frames streamed straight from ffmpeg at analysis size: no frame files on disk."""
    w, h = size
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error"]
    if start:
        cmd += ["-ss", f"{start:.3f}"]
    if end is not None:
        cmd += ["-to", f"{end:.3f}"]
    cmd += ["-i", str(src)]
    if vf:
        cmd += ["-vf", vf]
    cmd += ["-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    nbytes = w * h * 3
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err)
        assert proc.stdout is not None
        try:
            while True:
                buf = proc.stdout.read(nbytes)
                if len(buf) < nbytes:
                    break
                yield np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 3)
        finally:
            proc.stdout.close()
            rc = proc.wait()
        if rc != 0:
            err.seek(0)
            raise ProofError(f"ffmpeg failed: {err.read().decode(errors='replace').strip()}")


def iter_dir_frames(frame_paths: list[Path], analysis_size: int) -> Iterator[np.ndarray]:
    target: tuple[int, int] | None = None
    for p in frame_paths:
        img = flatten(open_image(p), MID_GRAY)
        if target is None:
            w, h = img.size
            scale = min(1.0, analysis_size / max(w, h, 1)) if analysis_size > 0 else 1.0
            target = (max(1, round(w * scale)), max(1, round(h * scale)))
        if img.size != target:
            img = img.resize(target, Image.Resampling.BOX if img.width >= target[0] else Image.Resampling.BILINEAR)
        yield np.asarray(img)


def analyze_sequence(frames: Iterator[np.ndarray], args: argparse.Namespace) -> dict[str, Any]:
    """Single streaming pass: per-transition deltas, reverting pops, dropped-frame stutters.

    A pop is one or two frames that differ from the frames on both sides while those two
    neighbours still match each other: over the whole frame (mean), or in a patch while
    nothing anywhere else has moved on. A stutter is a single step 1.6-3x larger than the
    steady motion on both sides of it (optionally right after a repeated frame) that only
    enlarges that motion. Cuts, wipes, fades, and animation starting or settling are neither.
    """
    floor_m = args.min_delta
    floor_p = args.min_delta * PATCH_FLOOR_FACTOR
    win: deque = deque(maxlen=4)
    maps: deque = deque(maxlen=5)
    trans: list[dict[str, Any]] = []
    pops: list[dict[str, Any]] = []
    stutters: list[dict[str, Any]] = []
    pop_frames: set[int] = set()
    pop_pairs: set[int] = set()
    stash: dict[tuple[str, int], tuple[np.ndarray, np.ndarray]] = {}
    keep = max(args.top, 1) + 8
    stash_limit = 4 * max(args.top, 1)
    heap: list[tuple[float, int, np.ndarray, np.ndarray]] = []
    size: tuple[int, int] | None = None
    psz = 1

    def steady(indices: list[int]) -> float | None:
        ms = [trans[i]["mean_gray_delta"] for i in indices]
        if min(trans[i]["max_patch_delta"] for i in indices) <= floor_p:
            return None
        lo, hi = min(ms), max(ms)
        if lo <= 0 or hi / lo > STUTTER_STEADY_RATIO:
            return None
        return float(np.median(ms))

    def check_stutter(j: int) -> None:
        if j < 2 or j + 2 >= len(trans) or any(i in pop_pairs for i in range(j - 2, j + 3)):
            return
        base = steady([j - 2, j - 1, j + 1, j + 2])
        after_hold = False
        if base is None and j >= 3 and j - 3 not in pop_pairs:
            alt = steady([j - 3, j - 2, j + 1, j + 2])
            hold = trans[j - 1]
            if alt is not None and hold["mean_gray_delta"] <= 0.1 * alt and hold["max_patch_delta"] <= floor_p:
                base, after_hold = alt, True
        if base is None:
            return
        ratio = trans[j]["mean_gray_delta"] / base
        if not STUTTER_MIN_RATIO <= ratio <= STUTTER_MAX_RATIO:
            return
        # The moving content itself has to jump visibly further; a faint frame-wide lift does not count.
        context_patch = float(np.median([trans[i]["max_patch_delta"] for i in (j - 2, j + 1, j + 2)]))
        if trans[j]["max_patch_delta"] - context_patch < floor_p:
            return
        # maps holds transitions j-2 .. j+2 here. A dropped frame enlarges the motion already under
        # way wherever that motion is; a step that only adds something new in one place (text
        # appearing, a blink) leaves the rest of the frame moving exactly as before.
        if len(maps) < (5 if after_hold else 4):
            return
        steady_blocks = block_sums(0.5 * ((maps[-5] if after_hold else maps[-4]) + maps[-2]))
        spike_blocks = block_sums(maps[-3])
        moving = steady_blocks > 0.02 * float(steady_blocks.sum())
        if not moving.any():
            return
        ratios = spike_blocks[moving] / steady_blocks[moving]
        order = np.argsort(ratios)
        cumulative = np.cumsum(steady_blocks[moving][order])
        typical = float(ratios[order][np.searchsorted(cumulative, 0.5 * cumulative[-1])])
        if typical >= STUTTER_BLOCK_RATIO:
            stutters.append(
                {
                    "kind": "stutter",
                    "pair_index": j,
                    "frame_a_index": j,
                    "frame_b_index": j + 1,
                    "step_ratio": round(ratio, 3),
                    "after_repeated_frame": after_hold,
                }
            )
            # win holds frames k-4..k-1 when transition k-1 was just added and j == k-3.
            if len(stash) < stash_limit:
                stash[("stutter", j)] = (win[-3][2], win[-2][2])

    for k, rgb in enumerate(frames):
        luma = luma_of(rgb)
        if size is None:
            size = (rgb.shape[1], rgb.shape[0])
            psz = max(1, min(args.patch_size, rgb.shape[0], rgb.shape[1]))
        if win:
            prev = win[-1]
            d = np.abs(luma - prev[1])
            pmap = uniform_filter(d, size=psz, mode="nearest")
            t = {
                "pair_index": k - 1,
                "frame_a_index": k - 1,
                "frame_b_index": k,
                "mean_gray_delta": float(d.mean()),
                "max_patch_delta": float(pmap.max()),
            }
            trans.append(t)
            maps.append(pmap)

            severity = max(t["mean_gray_delta"] / floor_m, t["max_patch_delta"] / floor_p)
            if len(heap) < keep:
                heapq.heappush(heap, (severity, k - 1, prev[2], rgb))
            elif severity > heap[0][0]:
                heapq.heapreplace(heap, (severity, k - 1, prev[2], rgb))

            for length in (1, 2):
                s = k - length
                if s - 1 < 0 or len(win) < length + 1 or len(maps) < length + 1:
                    continue
                if any(f in pop_frames for f in range(s, k)):
                    continue
                e_t, x_t = trans[s - 1], trans[k - 1]
                lo_m = min(e_t["mean_gray_delta"], x_t["mean_gray_delta"])
                lo_p = min(e_t["max_patch_delta"], x_t["max_patch_delta"])
                if lo_m <= floor_m and lo_p <= floor_p:
                    continue
                before = win[-(length + 1)]
                bridge = np.abs(luma - before[1])
                reasons: list[str] = []
                strength = 0.0
                if lo_m > floor_m and float(bridge.mean()) <= REVERT_RATIO * lo_m:
                    reasons.append("mean_gray")
                    strength = max(strength, lo_m / floor_m)
                if lo_p > floor_p:
                    # Patches that changed on the way in and again on the way out, weighed against
                    # everything that is different once the intruder is gone. An object or a wipe
                    # passing through also changes a patch twice, but then it shows up elsewhere.
                    both = np.minimum(maps[-(length + 1)], maps[-1])
                    popped = float(both[both > floor_p].sum())
                    if popped > 0:
                        after = uniform_filter(bridge, size=psz, mode="nearest")
                        elsewhere = float(after[after > floor_p].sum())
                        if elsewhere <= REVERT_RATIO * popped:
                            reasons.append("max_patch")
                            strength = max(strength, float(both.max()) / floor_p)
                if reasons:
                    pops.append(
                        {
                            "kind": "pop",
                            "frame_index": s,
                            "length": length,
                            "entry_pair": s - 1,
                            "exit_pair": k - 1,
                            "reasons": reasons,
                            "strength": round(strength, 3),
                        }
                    )
                    pop_frames.update(range(s, k))
                    pop_pairs.update(range(s - 1, k))
                    if len(stash) < stash_limit:
                        stash[("pop", s)] = (before[2], win[-length][2])

            check_stutter(len(trans) - 3)
        win.append((k, luma, rgb))

    return {
        "size": size,
        "trans": trans,
        "pops": pops,
        "stutters": [s for s in stutters if s["pair_index"] not in pop_pairs],
        "pop_pairs": pop_pairs,
        "stash": stash,
        "heap": heap,
        "floors": (floor_m, floor_p),
    }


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

    draw.text((pad_l, 6), "Temporal Delta Profile  (cyan = mean_gray, amber = max_patch, red = pop, magenta = stutter, gray = other change)", fill=TEXT_LIGHT, font=f)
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

    marks = {"change": (TEXT_MUTED, 2), "stutter": (ACCENT_MAGENTA, 4), "pop": (ACCENT_RED, 4)}
    for wanted in ("change", "stutter", "pop"):
        col, r = marks[wanted]
        for i, t in enumerate(transitions):
            if t.get("event") == wanted:
                ox, oy = map_pt(i, max(t["max_patch_delta"], t["mean_gray_delta"]))
                draw.ellipse((ox - r, oy - r, ox + r, oy + r), fill=col, outline=(255, 255, 255) if r > 2 else None, width=1)

    draw.text((pad_l, pad_t + ph + 4), "pair 0", fill=TEXT_MUTED, font=f)
    end_lbl = f"pair {len(transitions) - 1}"
    ew, _ = text_size(draw, end_lbl, f)
    draw.text((pad_l + pw - ew, pad_t + ph + 4), end_lbl, fill=TEXT_MUTED, font=f)
    return chart


def cmd_sequence(args: argparse.Namespace) -> int:
    src = Path(args.source).expanduser()
    out_dir = Path(args.output_dir)
    if not src.exists():
        raise ProofError(f"sequence source does not exist: {src}")
    if args.analysis_size < 0:
        raise ProofError("--analysis-size must be 0 (native) or a positive pixel count")

    skipped: list[str] = []
    fps: float | None = None
    if src.is_dir():
        frame_paths = list_image_dir(src, skipped)
        if len(frame_paths) < 2:
            raise ProofError(f"sequence requires at least 2 frames (found {len(frame_paths)})")
        source_kind = "directory"
        frames = iter_dir_frames(frame_paths, args.analysis_size)
        fps = args.fps

        def frame_name(i: int) -> str:
            return frame_paths[i].name
    elif src.suffix.lower() in VIDEO_EXTS:
        source_kind = "video"
        vf = video_filter_chain(args.fps, args.analysis_size)
        size, native_fps = probe_video(src, vf)
        fps = args.fps if args.fps is not None else native_fps
        frames = iter_video_frames(src, vf, size)

        def frame_name(i: int) -> str:
            return f"frame {i}"
    else:
        raise ProofError(f"sequence expects a video file or frame directory, got: {src}")

    result = analyze_sequence(frames, args)
    transitions: list[dict[str, Any]] = result["trans"]
    if len(transitions) < 1:
        raise ProofError(f"sequence requires at least 2 frames (found {len(transitions) + (1 if result['size'] else 0)})")
    frame_count = len(transitions) + 1
    floor_m, floor_p = result["floors"]
    pops: list[dict[str, Any]] = result["pops"]
    stutters: list[dict[str, Any]] = result["stutters"]
    pop_pairs: set[int] = result["pop_pairs"]
    stutter_pairs = {s["pair_index"] for s in stutters}

    def stamp(frame_index: int) -> float | None:
        return round(frame_index / fps, 3) if fps else None

    mean_vals = np.array([t["mean_gray_delta"] for t in transitions], dtype=np.float64)
    patch_vals = np.array([t["max_patch_delta"] for t in transitions], dtype=np.float64)
    # "Other changes" (cuts, onsets, fades) stand clear of the clip's own motion: above
    # median + sigma*MAD and at least half again the median, so steady motion lists nothing.
    med_mean = float(np.median(mean_vals))
    mad_mean = float(np.median(np.abs(mean_vals - med_mean)))
    thr_mean = max(med_mean + args.mad_sigma * mad_mean, 1.5 * med_mean, floor_m)
    med_patch = float(np.median(patch_vals))
    mad_patch = float(np.median(np.abs(patch_vals - med_patch)))
    thr_patch = max(med_patch + args.mad_sigma * mad_patch, 1.5 * med_patch, floor_p)

    changes: list[dict[str, Any]] = []
    for t in transitions:
        i = t["pair_index"]
        t["severity"] = round(max(t["mean_gray_delta"] / floor_m, t["max_patch_delta"] / floor_p), 4)
        t["frame_a"] = frame_name(t["frame_a_index"])
        t["frame_b"] = frame_name(t["frame_b_index"])
        t["time_s"] = stamp(t["frame_b_index"])
        t["mean_gray_delta"] = round(t["mean_gray_delta"], 4)
        t["max_patch_delta"] = round(t["max_patch_delta"], 4)
        if i in pop_pairs:
            t["event"] = "pop"
        elif i in stutter_pairs:
            t["event"] = "stutter"
        elif t["mean_gray_delta"] > thr_mean or t["max_patch_delta"] > thr_patch:
            t["event"] = "change"
            changes.append(t)
        else:
            t["event"] = None
    for p in pops:
        p["frame"] = frame_name(p["frame_index"])
        p["time_s"] = stamp(p["frame_index"])
    for s in stutters:
        s["frame_a"] = frame_name(s["frame_a_index"])
        s["frame_b"] = frame_name(s["frame_b_index"])
        s["time_s"] = stamp(s["frame_b_index"])

    # Proof rows: every pop and stutter first, then the largest other changes, up to --top.
    rows: list[Image.Image] = []
    limit = max(1, args.top)

    def add_row(a: np.ndarray, b: np.ndarray, title: str, stripe: tuple[int, int, int], headers: tuple[str, str]) -> None:
        a_im, b_im = Image.fromarray(a), Image.fromarray(b)
        mag, metrics = diff_arrays(a_im, b_im)
        rows.append(render_diff_row(a_im, b_im, mag, metrics, title, panel_w=360, stripe_color=stripe, headers=headers))

    for p in sorted(pops, key=lambda e: -e["strength"]):
        if len(rows) >= limit:
            break
        if ("pop", p["frame_index"]) not in result["stash"]:
            continue
        a, b = result["stash"][("pop", p["frame_index"])]
        when = f" t={p['time_s']}s" if p["time_s"] is not None else ""
        add_row(
            a,
            b,
            f"#{len(rows) + 1} [POP] {p['frame']}{when}: differs from both neighbours, reverts after {p['length']} frame(s)",
            ACCENT_RED,
            (f"Before ({frame_name(p['frame_index'] - 1)})", f"Pop ({p['frame']})"),
        )
    for s in stutters:
        if len(rows) >= limit:
            break
        if ("stutter", s["pair_index"]) not in result["stash"]:
            continue
        a, b = result["stash"][("stutter", s["pair_index"])]
        when = f" t={s['time_s']}s" if s["time_s"] is not None else ""
        add_row(
            a,
            b,
            f"#{len(rows) + 1} [STUTTER] {s['frame_a']} -> {s['frame_b']}{when}: step {s['step_ratio']:g}x the steady motion around it",
            ACCENT_MAGENTA,
            (s["frame_a"], s["frame_b"]),
        )
    # Ordinary motion gets no row; with nothing flagged at all, the largest step is shown once as a sample.
    ranked = sorted(result["heap"], key=lambda e: -e[0])
    candidates = [e for e in ranked if transitions[e[1]]["event"] == "change"]
    if not rows and not candidates:
        candidates = ranked[:1]
    for _, pair_index, a, b in candidates:
        if len(rows) >= limit:
            break
        t = transitions[pair_index]
        when = f" t={t['time_s']}s" if t["time_s"] is not None else ""
        tag = "change" if t["event"] == "change" else "largest step, nothing flagged"
        add_row(
            a,
            b,
            f"#{len(rows) + 1} [{tag}] {t['frame_a']} -> {t['frame_b']}{when} (mean_gray={t['mean_gray_delta']:.2f}, max_patch={t['max_patch_delta']:.2f})",
            TEXT_MUTED,
            (t["frame_a"], t["frame_b"]),
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    pad = 12
    title_h = 44
    sheet_w = max(r.width for r in rows) + 2 * pad
    spark = draw_sequence_sparkline(transitions, thr_mean, thr_patch, sheet_w - 2 * pad)
    sheet_h = title_h + pad + spark.height + pad + sum(r.height + pad for r in rows)
    sheet = Image.new("RGB", (sheet_w, sheet_h), BG_DARK)
    draw = ImageDraw.Draw(sheet)
    draw.rectangle((0, 0, sheet_w, title_h), fill=HEADER_BG)
    hdr = f"Sequence Pop Check — {src.name} ({frame_count} frames: {len(pops)} pops, {len(stutters)} stutters, {len(changes)} other changes)"
    draw.text((pad, 12), fit_text(draw, hdr, load_font(15), sheet_w - 2 * pad), fill=TEXT_LIGHT, font=load_font(15))
    sheet.paste(spark, (pad, title_h + pad))
    cy = title_h + pad + spark.height + pad
    for r in rows:
        sheet.paste(r, (pad, cy))
        cy += r.height + pad
    pops_path = out_dir / "pops.png"
    sheet.save(pops_path)

    failed_gates: list[str] = []
    defects = len(pops) + len(stutters)
    if args.fail_pops and pops:
        failed_gates.append(f"pops-detected:{len(pops)}")
    if args.fail_pops and stutters:
        failed_gates.append(f"stutters-detected:{len(stutters)}")
    if args.fail_max_pops is not None and defects > args.fail_max_pops:
        failed_gates.append(f"pops-exceed-max:{defects}>{args.fail_max_pops}")

    json_path = Path(args.json) if args.json else out_dir / "sequence.json"
    top_changes = [
        {k: t[k] for k in ("pair_index", "frame_a", "frame_b", "time_s", "mean_gray_delta", "max_patch_delta")}
        for t in sorted(changes, key=lambda c: -c["severity"])[:5]
    ]
    summary = {
        "subcommand": "sequence",
        "source": str(src.resolve()),
        "source_kind": source_kind,
        "frame_count": frame_count,
        "pair_count": len(transitions),
        "fps": round(fps, 4) if fps else None,
        "analysis_size": list(result["size"]),
        "pop_count": len(pops),
        "stutter_count": len(stutters),
        "change_count": len(changes),
        "pops": pops[:10],
        "stutters": stutters[:10],
        "top_changes": top_changes,
        "listing_truncated": len(pops) > 10 or len(stutters) > 10,
        "outputs": {"pops": str(pops_path.resolve()), "json": str(json_path.resolve())},
        "failed_gates": failed_gates,
    }
    payload = {
        **summary,
        "pops": pops,
        "stutters": stutters,
        "patch_size": args.patch_size,
        "mad_sigma": args.mad_sigma,
        "min_delta": args.min_delta,
        "revert_ratio": REVERT_RATIO,
        "stats": {
            "mean_gray_delta": {"median": round(med_mean, 4), "mad": round(mad_mean, 4), "change_threshold": round(thr_mean, 4)},
            "max_patch_delta": {"median": round(med_patch, 4), "mad": round(mad_patch, 4), "change_threshold": round(thr_patch, 4)},
        },
        "skipped_inputs": skipped,
        "transitions": transitions,
    }
    write_json_if(json_path, payload)
    # Stdout carries the verdict only; the per-transition list stays in sequence.json.
    print(compact_json(summary))
    note_skipped(skipped)
    return EXIT_GATE_FAILED if failed_gates else 0


# ---------------------------------------------------------------------------
# Subcommand: cadence
# ---------------------------------------------------------------------------
def novelty_patches(
    cur: np.ndarray, prev: np.ndarray, reach: int, rows: int, cols: int, ignore: np.ndarray | None = None
) -> np.ndarray:
    """Per-patch mean |cur - prev| after the best shift of prev within +/-reach pixels.

    Each patch takes its own best shift, so drift, slow pans and small zooms cost little,
    while something that appears, disappears or changes shape keeps its full difference.
    Pixels where ``ignore`` is True (a caption bar, a clock) never count.
    """
    h, w = cur.shape
    r = max(0, min(reach, (min(h, w) - 2) // 2))
    core = cur[r : h - r, r : w - r]
    ch, cw = core.shape
    bh, bw = max(1, ch // rows), max(1, cw // cols)
    nr, nc = max(1, ch // bh), max(1, cw // bw)
    keep = None if ignore is None else ~ignore[r : h - r, r : w - r][: bh * nr, : bw * nc]
    best: np.ndarray | None = None
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            shifted = prev[r + dy : h - r + dy, r + dx : w - r + dx]
            diff = np.abs(core - shifted)[: bh * nr, : bw * nc]
            if keep is not None:
                diff = diff * keep
            blocks = diff.reshape(nr, bh, nc, bw).mean(axis=(1, 3))
            best = blocks if best is None else np.minimum(best, blocks)
    assert best is not None
    return best


def parse_fraction_rect(spec: str) -> tuple[float, float, float, float]:
    try:
        x, y, w, h = (float(v) for v in spec.split(","))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected x,y,w,h as fractions of the frame, got {spec!r}") from exc
    if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 - x + 1e-9 and 0 < h <= 1 - y + 1e-9):
        raise argparse.ArgumentTypeError(f"mask must lie inside the frame (fractions 0-1), got {spec!r}")
    return (x, y, w, h)


def runs_below(flags: list[bool]) -> list[tuple[int, int]]:
    """Index ranges [start, end) where flags is False."""
    out: list[tuple[int, int]] = []
    start: int | None = None
    for i, f in enumerate(flags):
        if not f and start is None:
            start = i
        elif f and start is not None:
            out.append((start, i))
            start = None
    if start is not None:
        out.append((start, len(flags)))
    return out


def clock(seconds: float) -> str:
    m, s = divmod(max(0.0, seconds), 60.0)
    return f"{int(m)}:{s:04.1f}"


def draw_cadence_strip(
    times: list[float],
    novelty: list[float],
    threshold: float,
    gaps: list[dict[str, Any]],
    flag_gap: float,
    t0: float,
    t1: float,
    width: int,
    height: int = 190,
) -> Image.Image:
    chart = Image.new("RGB", (width, height), CARD_BG)
    draw = ImageDraw.Draw(chart)
    pad_l, pad_r, pad_t, pad_b = 54, 18, 28, 26
    pw = max(10, width - pad_l - pad_r)
    ph = max(10, height - pad_t - pad_b)
    f = load_font(11)
    draw.text(
        (pad_l, 7),
        f"Novelty per sample (amber), threshold (dashed); red bands = no new picture for {flag_gap:g}s or longer",
        fill=TEXT_LIGHT,
        font=f,
    )
    draw.rectangle((pad_l, pad_t, pad_l + pw, pad_t + ph), fill=(18, 21, 27), outline=BORDER_SUBTLE, width=1)
    span = max(t1 - t0, 1e-6)
    ymax = max(max(novelty, default=1.0), threshold * 2.0, 4.0)

    def x_of(t: float) -> float:
        return pad_l + pw * (t - t0) / span

    def y_of(v: float) -> float:
        return pad_t + ph - ph * min(v, ymax) / ymax

    for g in gaps:
        if g["length_s"] >= flag_gap:
            draw.rectangle((x_of(g["start_s"]), pad_t + 1, x_of(g["end_s"]), pad_t + ph - 1), fill=(92, 30, 36))
    ty = y_of(threshold)
    draw_dashed_line(draw, (pad_l, ty), (pad_l + pw, ty), ACCENT_RED, width=1, dash=6, gap=4)
    if len(times) >= 2:
        draw.line([(x_of(t), y_of(v)) for t, v in zip(times, novelty)], fill=ACCENT_AMBER, width=2)
    step = 10.0 if span <= 180 else 60.0
    tick = math.ceil(t0 / step) * step
    while tick <= t1 + 1e-9:
        x = x_of(tick)
        draw.line([(x, pad_t + ph), (x, pad_t + ph + 4)], fill=TEXT_MUTED, width=1)
        draw.text((x - 12, pad_t + ph + 6), clock(tick)[:-2], fill=TEXT_MUTED, font=f)
        tick += step
    draw.text((6, pad_t - 4), f"{ymax:.0f}", fill=TEXT_MUTED, font=f)
    draw.text((6, pad_t + ph - 10), "0", fill=TEXT_MUTED, font=f)
    return chart


def cmd_cadence(args: argparse.Namespace) -> int:
    src = Path(args.source).expanduser()
    out_dir = Path(args.output_dir)
    if not src.is_file() or src.suffix.lower() not in VIDEO_EXTS:
        raise ProofError(f"cadence expects a video file, got: {src}")
    if args.sample_fps <= 0 or args.lag <= 0:
        raise ProofError("--sample-fps and --lag must be positive")
    rows, cols = parse_grid_spec(args.grid)[::-1]
    k = max(1, round(args.lag * args.sample_fps))
    vf = video_filter_chain(args.sample_fps, args.analysis_size)
    size, _native = probe_video(src, vf)
    start = max(0.0, args.start or 0.0)
    if args.end is not None and args.end <= start:
        raise ProofError("--end must be later than --start")

    times: list[float] = []
    novelty: list[float] = []
    still: list[float] = []
    thumbs: dict[int, Image.Image] = {}
    history: deque = deque(maxlen=k + 1)
    prev_luma: np.ndarray | None = None
    ignore: np.ndarray | None = None
    for i, rgb in enumerate(iter_video_frames(src, vf, size, start=start or None, end=args.end)):
        t = start + i / args.sample_fps
        luma = luma_of(rgb)
        sec = int(t)
        if sec not in thumbs:
            thumbs[sec] = Image.fromarray(rgb).resize((192, max(1, round(192 * rgb.shape[0] / rgb.shape[1]))), Image.Resampling.BILINEAR)
        history.append(luma)
        times.append(round(t, 4))
        if ignore is None and args.mask:
            ignore = np.zeros(luma.shape, dtype=bool)
            mh, mw = luma.shape
            for fx, fy, fw, fh in args.mask:
                ignore[round(fy * mh) : round((fy + fh) * mh), round(fx * mw) : round((fx + fw) * mw)] = True
        novelty.append(float(novelty_patches(luma, history[0], args.reach, rows, cols, ignore).max()) if len(history) > k else 0.0)
        moved = np.abs(luma - prev_luma) if prev_luma is not None else None
        still.append(float(moved[~ignore].mean() if ignore is not None else moved.mean()) if moved is not None else 0.0)
        prev_luma = luma
    if len(times) <= k:
        raise ProofError(f"cadence needs more than {args.lag:g}s of video in the analysed window")

    # The first k samples have nothing to compare against yet; they count as neither news nor gap.
    times_a, nov_a, still_a = times[k:], novelty[k:], still[k:]
    dt = 1.0 / args.sample_fps
    t0, t1 = times[0], times[-1] + dt
    novel = [v >= args.event_delta for v in nov_a]
    events = [times_a[i] for i in range(len(novel)) if novel[i] and (i == 0 or not novel[i - 1])]
    gaps = [
        {"start_s": round(times_a[a], 3), "end_s": round(times_a[b - 1] + dt, 3), "length_s": round((b - a) * dt, 3)}
        for a, b in runs_below(novel)
    ]
    frozen_flags = [v >= args.frozen_delta for v in still_a]
    frozen = [
        {"start_s": round(times_a[a], 3), "end_s": round(times_a[b - 1] + dt, 3), "length_s": round((b - a) * dt, 3)}
        for a, b in runs_below(frozen_flags)
        if (b - a) * dt >= 0.5
    ]
    gaps.sort(key=lambda g: -g["length_s"])
    frozen.sort(key=lambda g: -g["length_s"])
    longest_gap = gaps[0]["length_s"] if gaps else 0.0
    longest_frozen = frozen[0]["length_s"] if frozen else 0.0
    minutes = max((t1 - t0) / 60.0, 1e-6)
    novel_share = sum(novel) / max(len(novel), 1)
    flag_gap = args.fail_gap if args.fail_gap is not None else 4.0
    flagged = [g for g in gaps if g["length_s"] >= flag_gap]

    out_dir.mkdir(parents=True, exist_ok=True)
    pad, title_h, sheet_w = 12, 64, 1240
    strip = draw_cadence_strip(times_a, nov_a, args.event_delta, gaps, flag_gap, t0, t1, sheet_w - 2 * pad)
    shown = flagged[: args.top] if flagged else gaps[:1]
    row_h = 0
    rows_img: list[Image.Image] = []
    font = load_font(13)
    for g in shown:
        secs = sorted({int(g["start_s"]), int((g["start_s"] + g["end_s"]) / 2), max(int(g["start_s"]), int(g["end_s"] - 1e-6))})
        tiles = [thumbs[s] for s in secs if s in thumbs]
        if not tiles:
            continue
        th = max(t.height for t in tiles)
        row = Image.new("RGB", (sheet_w - 2 * pad, th + 30), CARD_BG)
        d = ImageDraw.Draw(row)
        d.rectangle((0, 0, 5, row.height), fill=ACCENT_RED if g["length_s"] >= flag_gap else TEXT_MUTED)
        d.text((14, 6), f"{g['length_s']:.1f}s with nothing new: {clock(g['start_s'])} to {clock(g['end_s'])}  (thumbs at {', '.join(clock(s) for s in secs)})", fill=TEXT_LIGHT, font=font)
        x = 14
        for tile in tiles:
            row.paste(tile, (x, 26))
            x += tile.width + 8
        rows_img.append(row)
        row_h += row.height + pad
    sheet = Image.new("RGB", (sheet_w, title_h + pad + strip.height + pad + row_h), BG_DARK)
    draw = ImageDraw.Draw(sheet)
    draw.rectangle((0, 0, sheet_w, title_h), fill=HEADER_BG)
    draw.text((pad, 10), fit_text(draw, f"Cadence: {src.name}  ({clock(t0)} to {clock(t1)})", load_font(16), sheet_w - 2 * pad), fill=TEXT_LIGHT, font=load_font(16))
    draw.text(
        (pad, 36),
        f"Longest stretch with nothing new {longest_gap:.1f}s; new picture in {100 * novel_share:.0f}% of samples; "
        f"longest frozen picture {longest_frozen:.1f}s; {len(events) / minutes:.1f} onsets of new picture a minute",
        fill=TEXT_MUTED,
        font=load_font(13),
    )
    sheet.paste(strip, (pad, title_h + pad))
    cy = title_h + pad + strip.height + pad
    for r in rows_img:
        sheet.paste(r, (pad, cy))
        cy += r.height + pad
    png_path = out_dir / "cadence.png"
    sheet.save(png_path)

    failed_gates: list[str] = []
    if args.fail_gap is not None and longest_gap > args.fail_gap:
        failed_gates.append(f"gap-exceeds:{longest_gap:g}>{args.fail_gap:g}")
    if args.fail_frozen is not None and longest_frozen > args.fail_frozen:
        failed_gates.append(f"frozen-exceeds:{longest_frozen:g}>{args.fail_frozen:g}")
    json_path = Path(args.json) if args.json else out_dir / "cadence.json"
    summary = {
        "subcommand": "cadence",
        "source": str(src.resolve()),
        "window_s": [round(t0, 3), round(t1, 3)],
        "analysis_size": list(size),
        "sample_fps": args.sample_fps,
        "lag_s": round(k / args.sample_fps, 4),
        "event_delta": args.event_delta,
        "events_per_minute": round(len(events) / minutes, 2),
        "event_count": len(events),
        "novel_share": round(novel_share, 4),
        "longest_gap_s": longest_gap,
        "gaps_over_flag": len(flagged),
        "flag_gap_s": flag_gap,
        "top_gaps": gaps[:5],
        "longest_frozen_s": longest_frozen,
        "outputs": {"cadence": str(png_path.resolve()), "json": str(json_path.resolve())},
        "failed_gates": failed_gates,
    }
    payload = {
        **summary,
        "grid": args.grid,
        "reach_px": args.reach,
        "mask": [list(m) for m in args.mask],
        "frozen_delta": args.frozen_delta,
        "events_s": [round(e, 3) for e in events],
        "gaps": gaps,
        "frozen": frozen,
        "samples": [{"t": t, "novelty": round(v, 3)} for t, v in zip(times_a, nov_a)],
    }
    write_json_if(json_path, payload)
    print(compact_json(summary))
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


CMYK_OPERATOR_RE = re.compile(rb"(?:^|[\s\[\]])(?:[-+]?(?:\d+\.?\d*|\.\d+)\s+){4}[kK](?=[\s\[\]]|$)")
IMAGE_STREAM_RE = re.compile(rb"/Subtype\s*/Image|/DCTDecode|/JPXDecode|/CCITTFaxDecode|/JBIG2Decode")


def looks_like_text(blob: bytes) -> bool:
    sample = blob[:4096]
    if not sample:
        return False
    printable = sum(1 for b in sample if 32 <= b < 127 or b in (9, 10, 13))
    return printable / len(sample) >= 0.9


def pdf_cmyk_evidence(pdf_path: Path) -> list[str]:
    """Signs that a PDF specifies colour as CMYK or spot ink rather than RGB.

    Looks at image colour spaces (pdfimages), colour-space names and CMYK ICC profiles in the
    file, and k/K fill and stroke operators in page content. An RGB-only PDF returns nothing.
    """
    evidence: set[str] = set()
    try:
        listing = run_cmd(["pdfimages", "-list", str(pdf_path)], "pdfimages")
    except ProofError:
        listing = ""
    for row in listing.splitlines()[2:]:
        cols = row.split()
        if len(cols) >= 7 and (cols[5] == "cmyk" or (cols[5] in ("icc", "devn", "sep", "index") and cols[6] == "4")):
            evidence.add("CMYK image")
    try:
        data = pdf_path.read_bytes()
    except OSError as exc:
        raise ProofError(f"cannot read PDF {pdf_path}: {exc}") from exc

    def scan_names(blob: bytes) -> None:
        if b"/DeviceCMYK" in blob:
            evidence.add("/DeviceCMYK colour space")
        if b"/Separation" in blob or b"/DeviceN" in blob:
            evidence.add("spot-ink colour space")

    scan_names(data)
    for m in re.finditer(rb"stream\r?\n", data):
        if data[max(0, m.start() - 3) : m.start()] == b"end":
            continue
        end = data.find(b"endstream", m.end())
        if end < 0:
            break
        head = data[max(0, m.start() - 2048) : m.start()]
        cut = head.rfind(b" obj")
        if IMAGE_STREAM_RE.search(head[cut:] if cut >= 0 else head):
            continue
        raw = data[m.end() : end]
        blobs = [raw]
        try:
            blobs.append(zlib.decompressobj().decompress(raw))
        except zlib.error:
            pass
        for blob in blobs:
            if blob is not raw:
                scan_names(blob)
            if len(blob) >= 40 and blob[36:40] == b"acsp" and blob[16:20] == b"CMYK":
                evidence.add("CMYK ICC profile")
            if looks_like_text(blob) and CMYK_OPERATOR_RE.search(blob):
                evidence.add("k/K fill or stroke operator")
    return sorted(evidence)


def parse_trim(spec: str | None) -> tuple[float, float] | None:
    if not spec:
        return None
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*[xX]\s*(\d+(?:\.\d+)?)\s*", spec)
    if not m:
        raise ProofError(f"invalid --trim {spec!r}; use WxH in inches, e.g. 8.5x8.5")
    w, h = float(m.group(1)), float(m.group(2))
    if w <= 0 or h <= 0:
        raise ProofError("--trim dimensions must be positive")
    return w, h


def detect_bleed_slivers(img: Image.Image, bleed_px: int) -> dict[str, Any]:
    if bleed_px < 2:
        return {"checked": False, "has_sliver": False, "edges": {}}
    arr = np.asarray(flatten(img, (255, 255, 255)), dtype=np.uint8)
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


def bleed_verdict(
    size_in: tuple[float, float],
    trim: tuple[float, float] | None,
    bleed_in: float,
    sliver_info: dict[str, Any],
) -> dict[str, Any]:
    """PASS only when the page is exactly trim + bleed (single page or facing spread) and no sliver shows.

    Without a trim size the page geometry cannot be checked, so the verdict is NOT_VERIFIED
    (or FAIL when a white sliver is visible in the bleed strip).
    """
    w_in, h_in = size_in
    reasons: list[str] = []
    if sliver_info.get("has_sliver"):
        reasons.append("white sliver in bleed: " + ",".join(sliver_info.get("flagged_edges", [])))
    if trim is None:
        if reasons:
            return {"verdict": "FAIL", "layout": None, "reasons": reasons}
        return {
            "verdict": "NOT_VERIFIED",
            "layout": None,
            "reasons": ["no --trim given, so the page size was not checked against trim + bleed"],
        }
    tw, th = trim
    single = (tw + 2 * bleed_in, th + 2 * bleed_in)
    spread = (2 * tw + 2 * bleed_in, th + 2 * bleed_in)

    def matches(target: tuple[float, float]) -> bool:
        return abs(w_in - target[0]) <= SIZE_TOLERANCE_IN and abs(h_in - target[1]) <= SIZE_TOLERANCE_IN

    layout = "single" if matches(single) else "spread" if matches(spread) else None
    if layout is None:
        reasons.insert(
            0,
            f"page is {w_in:.3f}x{h_in:.3f}in; trim {tw:g}x{th:g}in with {bleed_in:g}in bleed needs "
            f"{single[0]:.3f}x{single[1]:.3f}in (or a {spread[0]:.3f}x{spread[1]:.3f}in spread)",
        )
    return {
        "verdict": "FAIL" if reasons else "PASS",
        "layout": layout,
        "reasons": reasons,
        "expected_single_in": [round(single[0], 4), round(single[1], 4)],
        "expected_spread_in": [round(spread[0], 4), round(spread[1], 4)],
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
    sliver_info: dict[str, Any],
    layout: str | None = None,
) -> Image.Image:
    base = flatten(img).convert("RGBA")
    ov = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(ov)
    w, h = base.size
    bleed_px = int(round(bleed_in * dpi))
    safe_px = int(round(safe_in * dpi))
    gutter_px = int(round(gutter_in * dpi))
    lw = max(2, dpi // 75)
    f = load_font(max(11, dpi // 12))

    # 1. Bleed strip (the trim line itself is drawn after the gutter band so it stays visible)
    has_bleed = bleed_px > 0 and bleed_px * 2 < min(w, h)
    if has_bleed:
        draw.rectangle((0, 0, w, bleed_px), fill=(239, 68, 68, 45))
        draw.rectangle((0, h - bleed_px, w, h), fill=(239, 68, 68, 45))
        draw.rectangle((0, bleed_px, bleed_px, h - bleed_px), fill=(239, 68, 68, 45))
        draw.rectangle((w - bleed_px, bleed_px, w, h - bleed_px), fill=(239, 68, 68, 45))

    # 2. Magenta gutter danger band: the full gutter inside trim on a single page,
    #    and the full gutter on each side of the fold on a spread.
    is_spread = layout == "spread" if layout is not None else w > int(h * 1.4)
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
            draw.rectangle((cx - gutter_px, bleed_px, cx + gutter_px, h - bleed_px), fill=(232, 62, 140, 58))
            draw_dashed_line(draw, (cx, 0), (cx, h), (232, 62, 140, 245), width=lw)

    # 3. Red trim line and amber outer safe margin (inside trim), on top of the gutter band
    if has_bleed:
        draw.rectangle((bleed_px, bleed_px, w - bleed_px - 1, h - bleed_px - 1), outline=(239, 68, 68, 240), width=lw)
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

    composited = flatten(Image.alpha_composite(base, ov))
    # Add crisp legend header bar above page without covering artwork
    bar_h = 30
    out = Image.new("RGB", (w, h + bar_h), HEADER_BG)
    out.paste(composited, (0, bar_h))
    od = ImageDraw.Draw(out)
    lf = load_font(11)
    trim_note = f"RED=trim({bleed_in:g}in bleed)" if bleed_px > 0 else "no bleed (page edge = trim)"
    side_note = f"{resolved_side}, each side of fold" if resolved_side == "center" else resolved_side
    legend = f"p{page}/{total_pages}  {trim_note}  AMBER=safe({safe_in:g}in)  MAGENTA=gutter({gutter_in:g}in {side_note})"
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

    heat_img = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))
    metrics = {
        "measured": True,
        "max_tac_pct": round(float(tac.max()), 2),
        "p99_tac_pct": round(float(np.percentile(tac, 99)), 2),
        "mean_tac_pct": round(float(tac.mean()), 2),
        "pct_over_240": round(float((tac > warn_pct).mean() * 100.0), 4),
        "pct_over_280": round(float((tac > max_pct).mean() * 100.0), 4),
        "warn_threshold_pct": warn_pct,
        "max_threshold_pct": max_pct,
    }
    return heat_img, metrics


TAC_NOT_MEASURED = (
    "this PDF has no CMYK content, so its ink coverage is set by the press's own RGB conversion; "
    "pass --cmyk-profile <icc> to estimate it against a named profile"
)


def cmd_pdf(args: argparse.Namespace) -> int:
    pdf_path = Path(args.pdf).expanduser()
    if not pdf_path.is_file():
        raise ProofError(f"PDF does not exist: {pdf_path}")
    trim = parse_trim(args.trim)
    if args.fail_bleed and trim is None:
        raise ProofError("--fail-bleed needs --trim WxH so the page size can be checked against trim + bleed")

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

    # Ink coverage is only a measurement when the PDF carries CMYK values or a profile is named.
    cmyk_evidence = pdf_cmyk_evidence(pdf_path)
    if cmyk_profile_path is not None:
        tac_method: str | None = "icc-profile"
        tac_note = f"estimated by separating the rendered page through {cmyk_profile_path.name}"
    elif cmyk_evidence:
        tac_method = "pdf-cmyk"
        tac_note = "read from the PDF's own CMYK values (" + "; ".join(cmyk_evidence) + "); any RGB elements under-read"
    else:
        tac_method = None
        tac_note = "not measured: " + TAC_NOT_MEASURED
    if args.fail_tac is not None and tac_method is None:
        raise ProofError(f"--fail-tac cannot be evaluated: {TAC_NOT_MEASURED}")

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cell_h = int(args.cell_width * 1.45)
    geom_tiles: list[tuple[Image.Image, str, str]] = []
    tac_tiles: list[tuple[Image.Image, str, str]] = []
    page_reports: list[dict[str, Any]] = []
    failed_gates: list[str] = []

    with tempfile.TemporaryDirectory(prefix="visual_proof_pdf_sub_") as td:
        tmp = Path(td)
        for pg in selected_pages:
            rgb_img = flatten(render_pdf_page_rgb(pdf_path, pg, args.dpi, tmp), (255, 255, 255))
            bleed_px = int(round(args.bleed * args.dpi))
            sliver_info = detect_bleed_slivers(rgb_img, bleed_px)
            w_pt, h_pt = sizes.get(pg, [rgb_img.width * 72.0 / args.dpi, rgb_img.height * 72.0 / args.dpi])
            verdict = bleed_verdict((w_pt / 72.0, h_pt / 72.0), trim, args.bleed, sliver_info)

            geom_img = render_pdf_geometry_overlay(
                rgb_img,
                page=pg,
                total_pages=total_pages,
                dpi=args.dpi,
                bleed_in=args.bleed,
                safe_in=args.safe,
                gutter_in=args.gutter,
                binding_side=args.binding_side,
                sliver_info=sliver_info,
                layout=verdict["layout"],
            )
            geom_file = out_dir / f"page-{pg:03d}-geometry.png"
            geom_img.save(geom_file)

            if verdict["verdict"] == "PASS":
                bleed_tag = "bleed PASS" if args.bleed > 0 else "trim size PASS"
            elif verdict["verdict"] == "FAIL":
                bleed_tag = "bleed FAIL"
            else:
                bleed_tag = "bleed not verified (no --trim)"
            geom_tiles.append((resize_contain(geom_img, args.cell_width, cell_h), f"Page {pg}", f"{w_pt / 72:.2f}x{h_pt / 72:.2f}in  {bleed_tag}"))

            tac_file = out_dir / f"page-{pg:03d}-tac.png"
            if tac_method is None:
                tac_metrics: dict[str, Any] = {"measured": False}
                tac_file.unlink(missing_ok=True)
            else:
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
                tac_img, tac_metrics = compute_tac_heatmap(rgb_img, cmyk_arr, warn_pct=args.tac_warn, max_pct=args.tac_max)
                tac_img.save(tac_file)
                tac_tiles.append(
                    (
                        resize_contain(tac_img, args.cell_width, cell_h),
                        f"Page {pg} TAC",
                        f"max={tac_metrics['max_tac_pct']:.0f}%  >{args.tac_warn:g}%:{tac_metrics['pct_over_240']:.2f}%  >{args.tac_max:g}%:{tac_metrics['pct_over_280']:.2f}%",
                    )
                )

            report = {
                "page": pg,
                "size_pt": [round(w_pt, 2), round(h_pt, 2)],
                "size_in": [round(w_pt / 72.0, 4), round(h_pt / 72.0, 4)],
                "bleed": verdict,
                "bleed_slivers": sliver_info,
                "tac": tac_metrics,
                "geometry_image": str(geom_file.resolve()),
            }
            if tac_method is not None:
                report["tac_image"] = str(tac_file.resolve())
            page_reports.append(report)

    cols = min(len(selected_pages), 4)
    outputs: dict[str, str] = {}
    geom_sheet = out_dir / "geometry.png"
    compose_labeled_grid(
        geom_tiles,
        cols=cols,
        cell_w=args.cell_width,
        title=f"PDF Print Geometry Proof — {pdf_path.name} (fonts: {len(fonts)}, unembedded: {len(unembedded)})",
    ).save(geom_sheet)
    outputs["geometry"] = str(geom_sheet.resolve())

    tac_sheet = out_dir / "tac.png"
    if tac_method is None:
        tac_sheet.unlink(missing_ok=True)
    else:
        compose_labeled_grid(
            tac_tiles,
            cols=cols,
            cell_w=args.cell_width,
            title=f"CMYK TAC Ink Coverage ({tac_method}) — {pdf_path.name} (AMBER >{args.tac_warn:g}%, CRIMSON >{args.tac_max:g}%)",
        ).save(tac_sheet)
        outputs["tac"] = str(tac_sheet.resolve())

    sliver_pages = [p["page"] for p in page_reports if p["bleed_slivers"]["has_sliver"]]
    bleed_fail_pages = [p["page"] for p in page_reports if p["bleed"]["verdict"] == "FAIL"]
    measured = [p for p in page_reports if p["tac"]["measured"]]
    max_tac_overall = max((p["tac"]["max_tac_pct"] for p in measured), default=None)
    pages_over_240 = [p["page"] for p in measured if p["tac"]["pct_over_240"] > 0.0]
    pages_over_280 = [p["page"] for p in measured if p["tac"]["pct_over_280"] > 0.0]
    if trim is None:
        bleed_summary = "FAIL" if bleed_fail_pages else "NOT_VERIFIED"
    else:
        bleed_summary = "FAIL" if bleed_fail_pages else "PASS"

    if args.fail_unembedded_fonts and unembedded:
        failed_gates.append(f"unembedded-fonts:{len(unembedded)}")
    if args.fail_bleed and bleed_fail_pages:
        failed_gates.append(f"bleed-fail-pages:{bleed_fail_pages}")
    if args.fail_tac is not None and max_tac_overall is not None and max_tac_overall > args.fail_tac:
        failed_gates.append(f"tac-exceeded:{max_tac_overall:.1f}%>{args.fail_tac:g}%")

    payload = {
        "subcommand": "pdf",
        "source_pdf": str(pdf_path.resolve()),
        "pdfinfo": meta,
        "geometry_params": {
            "trim_in": list(trim) if trim else None,
            "bleed_in": args.bleed,
            "safe_in": args.safe,
            "gutter_in": args.gutter,
            "binding_side": args.binding_side,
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
            "bleed_verdict": bleed_summary,
            "bleed_fail_pages": bleed_fail_pages,
            "sliver_pages": sliver_pages,
            "tac_measured": tac_method is not None,
            "tac_method": tac_method,
            "tac_note": tac_note,
            "cmyk_evidence": cmyk_evidence,
            "max_tac_pct": max_tac_overall,
            "pages_over_240": pages_over_240,
            "pages_over_280": pages_over_280,
        },
        "outputs": outputs,
        "failed_gates": failed_gates,
    }
    json_path = Path(args.json) if args.json else out_dir / "pdf_proof.json"
    write_json_if(json_path, payload)
    print(json.dumps(payload, indent=2))
    return EXIT_GATE_FAILED if failed_gates else 0


# ---------------------------------------------------------------------------
# CLI parser & entrypoint
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Subcommand: walk (visual boundary + "why is this here?" screen walk)
# ---------------------------------------------------------------------------
WALK_KINDS = ("room", "distance", "pole-a", "pole-b")
WALK_KIND_META: dict[str, tuple[str, tuple[int, int, int]]] = {
    "room": ("ROOM", (86, 179, 132)),
    "distance": ("DIST", (45, 184, 174)),
    "pole-a": ("POLE A", (239, 98, 92)),
    "pole-b": ("POLE B", (245, 166, 35)),
}
IDIOM_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def parse_walk_data(raw: Any, source_label: str, img_size: tuple[int, int]) -> dict[str, Any]:
    w_img, h_img = img_size
    if not isinstance(raw, dict):
        raise ProofError(f"{source_label}: walk JSON must be an object")
    items_raw = raw.get("items")
    if not isinstance(items_raw, list) or not items_raw:
        raise ProofError(f"{source_label}: 'items' must be a non-empty list")
    coords = str(raw.get("coords", "px")).lower()
    if coords not in ("px", "norm1000"):
        raise ProofError(f"{source_label}: unsupported coords mode {coords!r} (use 'px' or 'norm1000')")

    parsed_items: list[dict[str, Any]] = []
    for idx, item in enumerate(items_raw, start=1):
        if not isinstance(item, dict):
            raise ProofError(f"{source_label}: items[{idx - 1}] must be an object")
        box = item.get("box")
        if not isinstance(box, list) or len(box) != 4 or not all(isinstance(v, (int, float)) for v in box):
            raise ProofError(f"{source_label}: items[{idx - 1}].box must be [x, y, w, h]")
        bx, by, bw, bh = (float(v) for v in box)
        if coords == "norm1000":
            bx, by, bw, bh = bx * w_img / 1000.0, by * h_img / 1000.0, bw * w_img / 1000.0, bh * h_img / 1000.0
        if bw <= 0 or bh <= 0:
            raise ProofError(f"{source_label}: items[{idx - 1}].box width and height must be positive")
        if bx >= w_img or by >= h_img or (bx + bw) <= 0 or (by + bh) <= 0:
            raise ProofError(f"{source_label}: items[{idx - 1}].box lies outside image ({w_img}x{h_img})")
        x0 = max(0, min(w_img - 1, int(round(bx))))
        y0 = max(0, min(h_img - 1, int(round(by))))
        x1 = max(x0 + 1, min(w_img, int(round(bx + bw))))
        y1 = max(y0 + 1, min(h_img, int(round(by + bh))))

        status = str(item.get("status", "")).strip().lower()
        if status not in ("red", "green"):
            raise ProofError(f"{source_label}: items[{idx - 1}].status must be 'red' or 'green', got {status!r}")
        label = str(item.get("label", "")).strip()
        if not label:
            raise ProofError(f"{source_label}: items[{idx - 1}].label must be non-empty")

        kind_raw = item.get("kind")
        kind: str | None = None
        if kind_raw is not None and str(kind_raw).strip():
            kind = str(kind_raw).strip().lower()
            if kind not in WALK_KINDS:
                raise ProofError(
                    f"{source_label}: items[{idx - 1}].kind must be one of {', '.join(WALK_KINDS)}, got {kind!r}"
                )

        idiom_raw = item.get("idiom")
        idiom: str | None = None
        if idiom_raw is not None and str(idiom_raw).strip():
            idiom = str(idiom_raw).strip().lower()
            if not IDIOM_SLUG_RE.match(idiom):
                raise ProofError(f"{source_label}: items[{idx - 1}].idiom must be a kebab-case slug, got {idiom!r}")

        note = str(item.get("note") or "").strip()

        parsed_items.append(
            {
                "num": idx,
                "box": [x0, y0, x1 - x0, y1 - y0],
                "status": status,
                "label": label,
                "absent": bool(item.get("absent", False)),
                "kind": kind,
                "idiom": idiom,
                "note": note,
            }
        )

    kinds_summary = {k: sum(1 for it in parsed_items if it["kind"] == k) for k in WALK_KINDS}
    kinds_summary = {k: v for k, v in kinds_summary.items() if v > 0}
    return {
        "author": str(raw.get("author") or Path(source_label).stem),
        "title": str(raw.get("title") or ""),
        "items": parsed_items,
        "red": sum(1 for it in parsed_items if it["status"] == "red"),
        "green": sum(1 for it in parsed_items if it["status"] == "green"),
        "absent": sum(1 for it in parsed_items if it["absent"]),
        "kinds": kinds_summary,
    }


def parse_walk_json(path: Path, img_size: tuple[int, int]) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ProofError(f"cannot read walk JSON {path}: {exc}") from exc
    return parse_walk_data(raw, str(path), img_size)


def _box_intersection(a: list[int], b: list[int]) -> float:
    ax0, ay0, aw, ah = a
    bx0, by0, bw, bh = b
    ix0 = max(ax0, bx0)
    iy0 = max(ay0, by0)
    ix1 = min(ax0 + aw, bx0 + bw)
    iy1 = min(ay0 + ah, by0 + bh)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    return float((ix1 - ix0) * (iy1 - iy0))


def _box_iou(a: list[int], b: list[int]) -> float:
    inter = _box_intersection(a, b)
    if inter <= 0.0:
        return 0.0
    union = float(a[2] * a[3] + b[2] * b[3]) - inter
    return inter / union if union > 0 else 0.0


def _box_containment(inner: list[int], outer: list[int]) -> float:
    area = float(inner[2] * inner[3])
    if area <= 0:
        return 0.0
    return _box_intersection(inner, outer) / area


def analyze_walk_diff(wa: dict[str, Any], wb: dict[str, Any], img_size: tuple[int, int] | None = None) -> dict[str, Any]:
    """Compare two independent walks for mega-box lumping, verdict flips, absent gaps, and unmatched regions."""
    lumps: list[dict[str, Any]] = []
    lump_pairs: set[tuple[int, int]] = set()
    img_area = float(img_size[0] * img_size[1]) if img_size else 0.0

    def find_lumps(outer_w: dict[str, Any], outer_side: str, inner_w: dict[str, Any], inner_side: str) -> None:
        for oit in outer_w["items"]:
            o_area = float(oit["box"][2] * oit["box"][3])
            if img_area > 0 and o_area >= img_area * 0.65:
                continue
            kids = []
            for iit in inner_w["items"]:
                if iit["absent"] != oit["absent"]:
                    continue
                i_area = float(iit["box"][2] * iit["box"][3])
                if i_area < o_area * 0.85 and _box_containment(iit["box"], oit["box"]) >= 0.45:
                    kids.append(iit)
            if len(kids) >= 2:
                lumps.append(
                    {
                        "lumper": outer_w["author"],
                        "lumper_side": outer_side,
                        "lumper_num": oit["num"],
                        "lumper_label": oit["label"],
                        "lumper_status": oit["status"],
                        "split_by": inner_w["author"],
                        "split_side": inner_side,
                        "split_nums": [k["num"] for k in kids],
                        "split_labels": [k["label"] for k in kids],
                        "split_reds": sum(1 for k in kids if k["status"] == "red"),
                    }
                )
                for k in kids:
                    pair = (oit["num"], k["num"]) if outer_side == "a" else (k["num"], oit["num"])
                    lump_pairs.add(pair)

    find_lumps(wa, "a", wb, "b")
    find_lumps(wb, "b", wa, "a")

    verdict_flips: list[dict[str, Any]] = []
    for ia in wa["items"]:
        for ib in wb["items"]:
            if ia["status"] == ib["status"]:
                continue
            if (ia["num"], ib["num"]) in lump_pairs:
                continue
            iou = _box_iou(ia["box"], ib["box"])
            ca = _box_containment(ia["box"], ib["box"])
            cb = _box_containment(ib["box"], ia["box"])
            if iou >= 0.20 or max(ca, cb) >= 0.55:
                verdict_flips.append(
                    {
                        "a_num": ia["num"],
                        "a_status": ia["status"],
                        "a_label": ia["label"],
                        "b_num": ib["num"],
                        "b_status": ib["status"],
                        "b_label": ib["label"],
                        "iou": round(iou, 3),
                    }
                )

    absent_gaps: list[dict[str, Any]] = []
    for side, mine, other in (("a", wa, wb), ("b", wb, wa)):
        for it in mine["items"]:
            if not it["absent"]:
                continue
            matched_absent = any(
                o["absent"] and (_box_iou(it["box"], o["box"]) >= 0.15 or max(_box_containment(it["box"], o["box"]), _box_containment(o["box"], it["box"])) >= 0.40)
                for o in other["items"]
            )
            if not matched_absent:
                absent_gaps.append(
                    {"side": side, "author": mine["author"], "num": it["num"], "label": it["label"]}
                )

    only_in_a = [
        {"num": ia["num"], "status": ia["status"], "label": ia["label"]}
        for ia in wa["items"]
        if not ia["absent"]
        and max(
            (max(_box_containment(ia["box"], ib["box"]), _box_containment(ib["box"], ia["box"])) for ib in wb["items"]),
            default=0.0,
        )
        < 0.15
    ]
    only_in_b = [
        {"num": ib["num"], "status": ib["status"], "label": ib["label"]}
        for ib in wb["items"]
        if not ib["absent"]
        and max(
            (max(_box_containment(ib["box"], ia["box"]), _box_containment(ia["box"], ib["box"])) for ia in wa["items"]),
            default=0.0,
        )
        < 0.15
    ]

    return {
        "granularity_lumps": lumps,
        "verdict_flips": verdict_flips,
        "absent_gaps": absent_gaps,
        "only_in_a": only_in_a,
        "only_in_b": only_in_b,
    }


def find_blind_run_bin() -> Path | None:
    repo_candidate = Path(__file__).resolve().parents[2] / "tools" / "blind-run" / "blind-run"
    for candidate in (
        repo_candidate,
        Path(shutil.which("blind-run")) if shutil.which("blind-run") else None,
        Path.home() / ".local" / "bin" / "blind-run",
    ):
        if candidate and candidate.is_file():
            return candidate
    return None


def build_blind_walk_prompt(context: str, role: str, img_size: tuple[int, int]) -> str:
    w_img, h_img = img_size
    if role == "stranger":
        role_line = (
            "You are a first-time visitor seeing this screen cold, with zero context "
            "from the people who built it."
        )
    else:
        role_line = (
            "You are an insider-user who already knows this real-world activity cold "
            "(you do NOT want rules tutorials, onboarding tips, or domain explanations). "
            "You are seeing this screen fresh, with zero context from the people who built it."
        )
    return (
        f"You are inspecting a rendered UI screenshot (`screen.png`, {w_img}x{h_img} pixels) "
        f"alongside a pixel coordinate ruler overlay (`grid.png`, same {w_img}x{h_img} pixels).\n\n"
        f"Scene: {context.strip()}\n"
        f"Role: {role_line}\n\n"
        "Inspect BOTH images carefully and perform a two-beat visual walk.\n\n"
        "BEAT 1 — NECESSITY, TRANSLATION & INTERRUPTION (BEFORE judging visual polish):\n"
        "Imagine turning your head away for 5 seconds mid-action and looking back. "
        "Walk every distinct visible control, button, pill, header, line, label, game piece, or panel:\n"
        "1. Origin (`kind`) — for every item, ask 'What is this for?' and classify its origin:\n"
        "   - \"room\": already exists in the real-world activity.\n"
        "   - \"distance\": genuinely repairs something moving to glass/distance broke, and earns its space quietly.\n"
        "   - \"pole-a\": software-widget cliché that neither belongs in the real activity nor repairs distance "
        "(e.g., premature back/nav chrome inside an active session, Undo where the real activity has none, "
        "redundant toolbar pills, literally printed goal/instruction text). ALWAYS mark status \"red\".\n"
        "   - \"pole-b\": decorative 'physical/vintage' costume nobody uses in real life (e.g., printed stationery "
        "banners, double borders, 30 ruled gridlines when real humans use blank paper) OR messy realism that hides "
        "sequence/who acted. ALWAYS mark status \"red\".\n"
        "2. Zero translation — mark \"red\" any developer abbreviation, internal enum string, or unfamiliar code "
        "that makes a fluent person pause to decode something they already recognize effortlessly in real life.\n"
        "3. Look-away recovery & missing pieces — if looking back after 5 seconds leaves you unsure what happened, "
        "whose turn it is, or what a tap will do, or if an essential piece of the experience is missing, draw a "
        "box where it belongs with \"absent\": true and \"status\": \"red\".\n\n"
        "BEAT 2 — CRAFT & LEGIBILITY:\n"
        "Mark \"red\" genuine overlap, clipping, low contrast, cramped tap targets, or broken visual hierarchy.\n\n"
        "HARD BOXING RULES:\n"
        "- Skip device OS status bars (clock, date, wifi, battery) and NEVER draw a full-screen background box.\n"
        "- In toolbars, corners, headers, and overlays: ONE CONTROL = ONE BOX. Never lump 2-3 separate buttons/pills "
        "(such as Video, Undo, Score, or Last Trick) into a single box.\n"
        "- For repeated uniform elements (ordinary cards in a hand, identical numbered bid buttons, repeated player "
        "seats, ordinary table cells/grid rows): box the uniform group ONCE as a single green box, and draw a "
        "separate individual box ONLY for specific elements inside the group that are red or notable (e.g., an "
        "unreadable Joker card inside the hand, a faint disabled button, or a repeated redundant icon). Aim for "
        "~10-25 high-signal boxes per screen so the visual overlay stays scannable.\n"
        "- A visually crisp, well-outlined \"pole-a\" or \"pole-b\" control or jargon code is STILL \"red\" — "
        "clean styling never excuses an illegitimate button, fake costume, or unreadable abbreviation.\n"
        "- Keep `label` to 1-5 plain words stating what the item is for or why it fails. NEVER use empty "
        "styling praise like 'calm', 'quiet', 'clean', 'crisp', 'sculpted', or 'distinct outlines'.\n"
        "- Use exact pixel coordinates [x, y, w, h] measured from `grid.png` within 0.."
        f"{w_img} and 0..{h_img}.\n\n"
        "Return ONLY a single valid JSON object (no surrounding prose) matching this exact schema:\n"
        "{\n"
        '  "author": "Cold Manager",\n'
        '  "title": "<short screen name>",\n'
        '  "coords": "px",\n'
        '  "items": [\n'
        "    {\n"
        '      "box": [x, y, w, h],\n'
        '      "status": "red" | "green",\n'
        '      "kind": "room" | "distance" | "pole-a" | "pole-b",\n'
        '      "label": "1-5 plain words",\n'
        '      "absent": false,\n'
        '      "note": "one concise sentence explaining why"\n'
        "    }\n"
        "  ]\n"
        "}\n"
    )


def extract_walk_json_from_reply(text: str) -> dict[str, Any]:
    stripped = text.strip()
    candidates: list[str] = []
    if stripped.startswith("{"):
        candidates.append(stripped)
    for match in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, flags=re.DOTALL):
        candidates.append(match.group(1))
    first_brace = stripped.find("{")
    last_brace = stripped.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        candidates.append(stripped[first_brace : last_brace + 1])

    for cand in candidates:
        try:
            obj = json.loads(cand)
        except ValueError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("items"), list):
            return obj
    raise ProofError("blind walk reply did not contain a valid walk JSON object with an 'items' list")


def render_walk_grid(img: Image.Image, step: int | None = None) -> Image.Image:
    base = flatten(img, bg="checker").convert("RGB")
    w, h = base.size
    if step is None:
        step = 100 if max(w, h) >= 800 else 50
    if step <= 0:
        raise ProofError("--grid-step must be positive")
    draw = ImageDraw.Draw(base)
    font = load_font(max(12, min(20, int(max(w, h) / 95))))
    for x in range(0, w, step):
        major = (x % (step * 2)) == 0
        col = (245, 200, 66) if major else (170, 175, 185)
        draw.line([(x, 0), (x, h)], fill=col, width=2 if major else 1)
        lbl = str(x)
        tw, th = text_size(draw, lbl, font)
        draw.rectangle([x + 2, 2, x + tw + 8, th + 6], fill=(15, 20, 28))
        draw.text((x + 5, 4), lbl, fill=(245, 220, 110), font=font)
    for y in range(0, h, step):
        major = (y % (step * 2)) == 0
        col = (245, 200, 66) if major else (170, 175, 185)
        draw.line([(0, y), (w, y)], fill=col, width=2 if major else 1)
        if y > 0:
            lbl = str(y)
            tw, th = text_size(draw, lbl, font)
            draw.rectangle([2, y + 2, tw + 8, y + th + 6], fill=(15, 20, 28))
            draw.text((5, y + 4), lbl, fill=(245, 220, 110), font=font)
    return base


def annotate_walk_canvas(base: Image.Image, walk: dict[str, Any], target_w: int) -> Image.Image:
    src_w, src_h = base.size
    scale = min(1.0, target_w / float(src_w)) if target_w > 0 else 1.0
    dst_w = max(1, int(round(src_w * scale)))
    dst_h = max(1, int(round(src_h * scale)))
    canvas = base.resize((dst_w, dst_h), Image.Resampling.LANCZOS).convert("RGBA")
    overlay = Image.new("RGBA", (dst_w, dst_h), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    stroke_w = max(2, int(round(dst_w / 320)))
    badge_r = max(9, min(14, int(round(dst_w / 72))))
    badge_font = load_font(max(11, int(round(badge_r * 1.15))))

    for it in walk["items"]:
        x, y, bw, bh = it["box"]
        x0, y0 = x * scale, y * scale
        x1, y1 = (x + bw) * scale, (y + bh) * scale
        rgb = ACCENT_RED if it["status"] == "red" else ACCENT_GREEN
        tint = (*rgb, 34 if it["status"] == "red" else 24)
        odraw.rectangle([x0, y0, x1, y1], fill=tint)
        if it["absent"]:
            draw_dashed_rect(odraw, (x0, y0, x1, y1), (*rgb, 245), width=stroke_w, dash=8, gap=6)
        else:
            odraw.rectangle([x0, y0, x1, y1], outline=(*rgb, 245), width=stroke_w)

    composed = Image.alpha_composite(canvas, overlay).convert("RGB")
    draw = ImageDraw.Draw(composed)
    for it in walk["items"]:
        x, y, _, _ = it["box"]
        cx = max(badge_r + 2, min(dst_w - badge_r - 2, int(round(x * scale))))
        cy = max(badge_r + 2, min(dst_h - badge_r - 2, int(round(y * scale))))
        rgb = ACCENT_RED if it["status"] == "red" else ACCENT_GREEN
        draw.ellipse([cx - badge_r - 2, cy - badge_r - 2, cx + badge_r + 2, cy + badge_r + 2], fill=HEADER_BG)
        draw.ellipse([cx - badge_r, cy - badge_r, cx + badge_r, cy + badge_r], fill=rgb)
        num_s = str(it["num"])
        tw, th = text_size(draw, num_s, badge_font)
        draw.text((cx - tw / 2, cy - th / 2 - 1), num_s, fill=(11, 17, 15), font=badge_font)
    return composed


def render_walk_rail_block(walk: dict[str, Any], width: int) -> Image.Image:
    pad = 14
    row_h = 28
    header_h = 34
    items = walk["items"]
    height = pad * 2 + header_h + max(1, len(items)) * row_h
    panel = Image.new("RGB", (width, height), CARD_BG)
    draw = ImageDraw.Draw(panel)
    draw.rectangle([0, 0, width - 1, height - 1], outline=BORDER_SUBTLE, width=1)
    hfont = load_font(14)
    ifont = load_font(13)
    nfont = load_font(12)
    kfont = load_font(10)
    summary = f"{walk['author']}  ({len(items)}: {walk['red']} red, {walk['green']} green)"
    draw.text((pad, pad), fit_text(draw, summary, hfont, width - pad * 2), fill=TEXT_LIGHT, font=hfont)
    draw.line([(pad, pad + header_h - 8), (width - pad, pad + header_h - 8)], fill=BORDER_SUBTLE, width=1)

    y = pad + header_h
    for it in items:
        rgb = ACCENT_RED if it["status"] == "red" else ACCENT_GREEN
        cx, cy, r = pad + 10, y + 11, 10
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=rgb)
        ns = str(it["num"])
        tw, th = text_size(draw, ns, nfont)
        draw.text((cx - tw / 2, cy - th / 2 - 1), ns, fill=(11, 17, 15), font=nfont)
        x_cur = pad + 28
        if it.get("kind") in WALK_KIND_META:
            ktag, kcol = WALK_KIND_META[it["kind"]]
            kw, kh = text_size(draw, ktag, kfont)
            pw = kw + 10
            py0, py1 = y + 3, y + 19
            draw.rounded_rectangle([x_cur, py0, x_cur + pw, py1], radius=4, outline=kcol, fill=(24, 28, 34), width=1)
            draw.text((x_cur + 5, y + 5), ktag, fill=kcol, font=kfont)
            x_cur += pw + 7
        lbl = f"{it['label']} (absent)" if it["absent"] else it["label"]
        if it.get("idiom"):
            lbl = f"{lbl}  #{it['idiom']}"
        draw.text((x_cur, y + 4), fit_text(draw, lbl, ifont, max(40, width - pad - x_cur)), fill=TEXT_LIGHT, font=ifont)
        y += row_h
    return panel


def render_walk_png(
    base: Image.Image,
    walks: list[dict[str, Any]],
    diff: dict[str, Any] | None = None,
) -> Image.Image:
    pad = 20
    header_h = 42
    hfont = load_font(16)
    sfont = load_font(12)
    if len(walks) == 1:
        w0 = walks[0]
        shot = annotate_walk_canvas(base, w0, target_w=1040)
        rail_w = 390
        rail = render_walk_rail_block(w0, rail_w)
        body_h = max(shot.height, rail.height)
        out = Image.new("RGB", (pad * 3 + shot.width + rail_w, header_h + pad * 2 + body_h), BG_DARK)
        draw = ImageDraw.Draw(out)
        draw.rectangle([0, 0, out.width, header_h], fill=HEADER_BG)
        title = f"WALK · {w0['title'] + ' · ' if w0['title'] else ''}{w0['author']} ({len(w0['items'])} items: {w0['red']} red, {w0['green']} green)"
        draw.text((pad, 11), fit_text(draw, title, hfont, out.width - pad * 2), fill=TEXT_LIGHT, font=hfont)
        out.paste(shot, (pad, header_h + pad))
        out.paste(rail, (pad * 2 + shot.width, header_h + pad))
        return out

    col_w = 720
    cols: list[Image.Image] = []
    for wk in walks:
        shot = annotate_walk_canvas(base, wk, target_w=col_w)
        rail = render_walk_rail_block(wk, shot.width)
        col = Image.new("RGB", (shot.width, shot.height + 12 + rail.height), BG_DARK)
        col.paste(shot, (0, 0))
        col.paste(rail, (0, shot.height + 12))
        cols.append(col)
    diff_bar_h = 0
    diff_line = ""
    if diff:
        bits = []
        if diff["granularity_lumps"]:
            bits.append(f"MEGA-BOX LUMPS: {len(diff['granularity_lumps'])}")
        if diff["verdict_flips"]:
            bits.append(f"VERDICT FLIPS: {len(diff['verdict_flips'])}")
        if diff["absent_gaps"]:
            bits.append(f"ABSENT GAPS: {len(diff['absent_gaps'])}")
        if diff["only_in_b"]:
            bits.append(f"ONLY IN {walks[1]['author'].upper()}: {len(diff['only_in_b'])}")
        if diff["only_in_a"]:
            bits.append(f"ONLY IN {walks[0]['author'].upper()}: {len(diff['only_in_a'])}")
        if bits:
            diff_line = "  ·  ".join(bits)
            diff_bar_h = 28

    total_w = pad * (len(cols) + 1) + sum(c.width for c in cols)
    total_h = header_h + diff_bar_h + pad * 2 + max(c.height for c in cols)
    out = Image.new("RGB", (total_w, total_h), BG_DARK)
    draw = ImageDraw.Draw(out)
    draw.rectangle([0, 0, total_w, header_h], fill=HEADER_BG)
    parts = "  vs  ".join(f"{w['author']} ({len(w['items'])} boxes: {w['red']} red, {w['green']} green)" for w in walks)
    draw.text((pad, 11), fit_text(draw, f"INDEPENDENT WALKS · {parts}", hfont, total_w - pad * 2), fill=TEXT_LIGHT, font=hfont)
    if diff_bar_h:
        draw.rectangle([0, header_h, total_w, header_h + diff_bar_h], fill=(38, 28, 26))
        draw.line([(0, header_h + diff_bar_h - 1), (total_w, header_h + diff_bar_h - 1)], fill=(120, 62, 54), width=1)
        draw.text((pad, header_h + 7), fit_text(draw, diff_line, sfont, total_w - pad * 2), fill=(253, 186, 116), font=sfont)
    x = pad
    for col in cols:
        out.paste(col, (x, header_h + diff_bar_h + pad))
        x += col.width + pad
    return out


def render_walk_html(
    base: Image.Image,
    walks: list[dict[str, Any]],
    diff: dict[str, Any] | None = None,
) -> str:
    src_w, src_h = base.size
    thumb = base.copy()
    if max(src_w, src_h) > 1000:
        thumb.thumbnail((1000, 1000), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    thumb.convert("RGB").save(buf, format="JPEG", quality=82)
    data_uri = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    esc = html_mod.escape

    def svg_boxes(wk: dict[str, Any], prefix: str, stroke_override: str | None = None, dashed_all: bool = False) -> str:
        sw = max(3, int(round(src_w / 380)))
        br = max(14, int(round(src_w / 88)))
        fs = max(15, int(round(br * 1.05)))
        out = []
        for it in wk["items"]:
            x, y, bw, bh = it["box"]
            col = stroke_override or ("#ef4444" if it["status"] == "red" else "#22c55e")
            fill = "none" if stroke_override else ("rgba(239,68,68,0.12)" if it["status"] == "red" else "rgba(34,197,94,0.09)")
            dash = f' stroke-dasharray="{sw * 3} {sw * 2}"' if (dashed_all or it["absent"]) else ""
            bx, by = max(br + 2, x), max(br + 2, y)
            badge = "" if stroke_override else (
                f'<circle cx="{bx}" cy="{by}" r="{br}" fill="{col}" stroke="#0d1412" stroke-width="{max(2, sw - 1)}"/>'
                f'<text x="{bx}" y="{by + fs * 0.36:.1f}" fill="#0b110f" font-family="system-ui,-apple-system,sans-serif" '
                f'font-size="{fs}" font-weight="800" text-anchor="middle">{it["num"]}</text>'
            )
            out.append(
                f'<g class="bgrp" data-k="{prefix}-{it["num"]}">'
                f'<rect x="{x}" y="{y}" width="{bw}" height="{bh}" rx="{sw * 2}" fill="{fill}" stroke="{col}" stroke-width="{sw}"{dash}/>'
                f"{badge}</g>"
            )
        return "".join(out)

    def rail_html(wk: dict[str, Any], prefix: str) -> str:
        rows = []
        for it in wk["items"]:
            cls = "red" if it["status"] == "red" else "green"
            kind = it.get("kind")
            kpill = f'<span class="ktag k-{esc(kind)}">{esc(WALK_KIND_META[kind][0])}</span>' if kind in WALK_KIND_META else ""
            idiom = it.get("idiom")
            ipill = (
                f'<a class="idiom" href="https://derekbreden.com/idioms/#{esc(idiom)}" target="_blank" rel="noopener">#{esc(idiom)}</a>'
                if idiom
                else ""
            )
            absent_txt = " · absent" if it["absent"] else ""
            note_html = f'<div class="rnote">{esc(it["note"])}</div>' if it.get("note") else ""
            rows.append(
                f'<div class="ritem" data-k="{prefix}-{it["num"]}">'
                f'<span class="num {cls}">{it["num"]}</span>'
                f'<div class="rbody"><div class="rtop">{kpill}<span class="vtxt">{esc(it["label"])}{absent_txt}</span>{ipill}</div>{note_html}</div>'
                f"</div>"
            )
        return "".join(rows)

    def diff_bar_html(wa: dict[str, Any], wb: dict[str, Any], d: dict[str, Any] | None) -> str:
        if not d:
            return ""
        chips: list[str] = []
        for lp in d["granularity_lumps"]:
            keys = [f"{lp['lumper_side']}-{lp['lumper_num']}"] + [f"{lp['split_side']}-{n}" for n in lp["split_nums"]]
            reds = f" ({lp['split_reds']} red)" if lp["split_reds"] else ""
            nums_txt = ", ".join(f"#{n}" for n in lp["split_nums"])
            chips.append(
                f'<span class="dchip lump" data-keys="{",".join(keys)}">'
                f'Lump: {esc(lp["lumper"])} #{lp["lumper_num"]} ({lp["lumper_status"]}) covers {esc(lp["split_by"])} {nums_txt}{reds}</span>'
            )
        for fl in d["verdict_flips"][:6]:
            keys = f"a-{fl['a_num']},b-{fl['b_num']}"
            chips.append(
                f'<span class="dchip flip" data-keys="{keys}">'
                f'Flip: #{fl["a_num"]} {fl["a_status"]} vs #{fl["b_num"]} {fl["b_status"]} ({esc(fl["b_label"])})</span>'
            )
        if len(d["verdict_flips"]) > 6:
            chips.append(f'<span class="dchip muted">+{len(d["verdict_flips"]) - 6} more flips</span>')
        for ag in d["absent_gaps"][:4]:
            chips.append(
                f'<span class="dchip gap" data-keys="{ag["side"]}-{ag["num"]}">'
                f'Absent gap: {esc(ag["author"])} #{ag["num"]} ({esc(ag["label"])})</span>'
            )
        if d["only_in_b"]:
            keys = ",".join(f"b-{x['num']}" for x in d["only_in_b"])
            chips.append(f'<span class="dchip muted" data-keys="{keys}">Only in {esc(wb["author"])}: {len(d["only_in_b"])}</span>')
        if d["only_in_a"]:
            keys = ",".join(f"a-{x['num']}" for x in d["only_in_a"])
            chips.append(f'<span class="dchip muted" data-keys="{keys}">Only in {esc(wa["author"])}: {len(d["only_in_a"])}</span>')
        if not chips:
            return ""
        return f'<div class="dbar"><span class="dlbl">Divergences</span>{"".join(chips)}</div>'

    css = """
:root { color-scheme: light dark; --bg: #faf9f5; --card: #ffffff; --ink: #202825; --muted: #545f5c; --line: #d1d3ca; --pill: #eceae0; --hi: #f1efe4; --dbbg: #fdf3ed; --dbbd: #d9825b; --dbtx: #8c3416; }
@media (prefers-color-scheme: dark) { :root { --bg: #141817; --card: #1d2321; --ink: #f7f4ea; --muted: #b5c0bc; --line: #343e3a; --pill: #262e2b; --hi: #293330; --dbbg: #2a1c17; --dbbd: #b85d3b; --dbtx: #ffb699; } }
* { box-sizing: border-box; margin: 0; padding: 0; }
body { background: var(--bg); color: var(--ink); font: 12.5px/1.35 system-ui, -apple-system, sans-serif; padding: 10px 12px; }
.bar { display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 8px; flex-wrap: wrap; }
.title { font-weight: 700; font-size: 13px; }
.sub { color: var(--muted); font-size: 11.5px; }
.tabs { display: inline-flex; background: var(--pill); padding: 2px; border-radius: 7px; border: 1px solid var(--line); }
.tabs button { border: 0; background: transparent; color: var(--muted); font: 600 11.5px/1 system-ui, sans-serif; padding: 5px 10px; border-radius: 5px; cursor: pointer; }
.tabs button.active { background: var(--ink); color: var(--bg); }
.dbar { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; padding: 6px 9px; margin-bottom: 8px; border-radius: 8px; background: var(--dbbg); border: 1px solid var(--dbbd); }
.dlbl { font-size: 10px; font-weight: 800; text-transform: uppercase; letter-spacing: .08em; color: var(--dbtx); margin-right: 2px; }
.dchip { font-size: 11px; font-weight: 600; padding: 2px 7px; border-radius: 99px; background: var(--card); border: 1px solid var(--line); color: var(--ink); cursor: pointer; }
.dchip.lump { border-color: #d97706; color: #b45309; }
.dchip.flip { border-color: #ef4444; color: #b91c1c; }
.dchip.gap { border-color: #0e8aa3; color: #0b687b; }
@media (prefers-color-scheme: dark) {
  .dchip.lump { color: #fbbf24; } .dchip.flip { color: #fca5a5; } .dchip.gap { color: #67e8f9; }
}
.view { display: none; } .view.active { display: block; }
.split { display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(220px, 0.9fr); gap: 10px; align-items: start; }
.cols2 { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; align-items: start; }
.stage { border-radius: 8px; overflow: hidden; border: 1px solid var(--line); }
.stage svg { display: block; width: 100%; height: auto; }
.rail { background: var(--card); border: 1px solid var(--line); border-radius: 8px; padding: 6px 7px; display: grid; gap: 3px; }
.rhead { font-size: 11px; font-weight: 700; color: var(--muted); text-transform: uppercase; letter-spacing: .06em; padding: 2px 5px 4px; border-bottom: 1px solid var(--line); margin-bottom: 2px; }
.ritem { display: flex; align-items: flex-start; gap: 7px; font-size: 11.5px; padding: 3px 5px; border-radius: 5px; cursor: pointer; }
.ritem.hot { background: var(--hi); }
.rbody { min-width: 0; flex: 1; }
.rtop { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; }
.rnote { font-size: 10.5px; color: var(--muted); margin-top: 1px; line-height: 1.3; }
.ktag { font-size: 9.5px; font-weight: 700; letter-spacing: .04em; padding: 1px 5px; border-radius: 4px; border: 1px solid; flex: none; }
.k-room { color: #166534; border-color: #22c55e; background: rgba(34,197,94,0.10); }
.k-distance { color: #0f766e; border-color: #14b8a6; background: rgba(20,184,166,0.10); }
.k-pole-a { color: #b91c1c; border-color: #ef4444; background: rgba(239,68,68,0.10); }
.k-pole-b { color: #b45309; border-color: #f59e0b; background: rgba(245,158,11,0.12); }
@media (prefers-color-scheme: dark) {
  .k-room { color: #86efac; } .k-distance { color: #5eead4; } .k-pole-a { color: #fca5a5; } .k-pole-b { color: #fcd34d; }
}
.idiom { font-size: 10px; font-weight: 600; color: var(--muted); text-decoration: none; padding: 1px 5px; border-radius: 99px; background: var(--pill); border: 1px solid var(--line); }
.idiom:hover { color: var(--ink); border-color: var(--ink); }
.num { width: 18px; height: 18px; border-radius: 999px; display: inline-grid; place-items: center; font-size: 10.5px; font-weight: 800; color: #0b110f; flex: none; margin-top: 1px; }
.num.red { background: #ef4444; } .num.green { background: #22c55e; }
.bgrp { transition: opacity .12s ease; cursor: pointer; }
svg.dim .bgrp:not(.hot) { opacity: .20; }
.legend { display: flex; gap: 12px; font-size: 11.5px; color: var(--muted); margin-bottom: 6px; }
.sw { display: inline-block; width: 14px; height: 0; border-top: 3px solid; vertical-align: middle; margin-right: 5px; }
"""

    if len(walks) == 1:
        w0 = walks[0]
        hdr = f"{esc(w0['title'] or w0['author'])} · {len(w0['items'])} boxes ({w0['red']} red, {w0['green']} green)"
        body = f"""<div class="bar"><div><span class="title">Visual Walk</span> <span class="sub">· {hdr} · hover any item</span></div></div>
<div class="split">
  <div class="stage"><svg id="svg-0" viewBox="0 0 {src_w} {src_h}" xmlns="http://www.w3.org/2000/svg"><image href="{data_uri}" width="{src_w}" height="{src_h}"/>{svg_boxes(w0, "a")}</svg></div>
  <div class="rail"><div class="rhead">{esc(w0["author"])}</div>{rail_html(w0, "a")}</div>
</div>"""
    else:
        wa, wb = walks[0], walks[1]
        hdr = f"{esc(wa['author'])} ({len(wa['items'])} boxes) vs {esc(wb['author'])} ({len(wb['items'])} boxes)"
        body = f"""<div class="bar">
  <div><span class="title">Independent Walks</span> <span class="sub">· {hdr}</span></div>
  <div class="tabs">
    <button class="tbtn active" data-t="side" type="button">Side by Side</button>
    <button class="tbtn" data-t="both" type="button">Both Borders</button>
  </div>
</div>
{diff_bar_html(wa, wb, diff)}
<div id="t-side" class="view active"><div class="cols2">
  <div>
    <div class="stage"><svg viewBox="0 0 {src_w} {src_h}" xmlns="http://www.w3.org/2000/svg"><image href="{data_uri}" width="{src_w}" height="{src_h}"/>{svg_boxes(wa, "a")}</svg></div>
    <div class="rail" style="margin-top:6px"><div class="rhead">{esc(wa["author"])} · {wa["red"]} red, {wa["green"]} green</div>{rail_html(wa, "a")}</div>
  </div>
  <div>
    <div class="stage"><svg viewBox="0 0 {src_w} {src_h}" xmlns="http://www.w3.org/2000/svg"><image href="{data_uri}" width="{src_w}" height="{src_h}"/>{svg_boxes(wb, "b")}</svg></div>
    <div class="rail" style="margin-top:6px"><div class="rhead">{esc(wb["author"])} · {wb["red"]} red, {wb["green"]} green</div>{rail_html(wb, "b")}</div>
  </div>
</div></div>
<div id="t-both" class="view">
  <div class="legend">
    <span><i class="sw" style="border-color:#22d3ee"></i>{esc(wa["author"])} ({len(wa["items"])} borders, solid cyan)</span>
    <span><i class="sw" style="border-color:#f59e0b;border-top-style:dashed"></i>{esc(wb["author"])} ({len(wb["items"])} borders, dashed amber)</span>
  </div>
  <div class="stage" style="max-width:640px;margin:0 auto"><svg viewBox="0 0 {src_w} {src_h}" xmlns="http://www.w3.org/2000/svg"><image href="{data_uri}" width="{src_w}" height="{src_h}"/>{svg_boxes(wa, "oa", stroke_override="#22d3ee")}{svg_boxes(wb, "ob", stroke_override="#f59e0b", dashed_all=True)}</svg></div>
</div>"""

    script = """
document.querySelectorAll(".tbtn").forEach(b => b.onclick = () => {
  document.querySelectorAll(".tbtn").forEach(x => x.classList.toggle("active", x === b));
  document.querySelectorAll(".view").forEach(v => v.classList.toggle("active", v.id === "t-" + b.dataset.t));
});
function setHotKeys(keys) {
  const ks = keys ? new Set(keys) : null;
  document.querySelectorAll(".stage svg").forEach(s => {
    let any = false;
    if (ks) {
      ks.forEach(k => { if (s.querySelector(`[data-k="${k}"]`)) any = true; });
    }
    s.classList.toggle("dim", any);
  });
  document.querySelectorAll("[data-k]").forEach(el => el.classList.toggle("hot", Boolean(ks && ks.has(el.dataset.k))));
}
document.querySelectorAll("[data-k]").forEach(el => {
  el.addEventListener("mouseenter", () => setHotKeys([el.dataset.k]));
  el.addEventListener("mouseleave", () => setHotKeys(null));
});
document.querySelectorAll("[data-keys]").forEach(el => {
  const keys = el.dataset.keys.split(",").filter(Boolean);
  el.addEventListener("mouseenter", () => setHotKeys(keys));
  el.addEventListener("mouseleave", () => setHotKeys(null));
});
"""
    return f'<!doctype html><html lang="en"><head><meta charset="utf-8"><style>{css}</style></head><body>{body}<script>{script}</script></body></html>'


def cmd_walk(args: argparse.Namespace) -> int:
    img_path = Path(args.image)
    out_path = Path(args.output)
    require_image_output(out_path)
    img = open_image(img_path)
    base = flatten(img, bg="checker").convert("RGB")

    if args.grid_only:
        grid = render_walk_grid(base, step=args.grid_step)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        grid.save(out_path)
        payload = {"command": "walk", "mode": "grid", "image": str(img_path), "size": list(base.size), "output": str(out_path)}
        write_json_if(Path(args.json) if args.json else None, payload)
        print(compact_json(payload))
        return 0

    if args.blind:
        if args.walks:
            raise ProofError("--blind does not take positional walk JSON files (use --compare <worker.json> to compare against a locked worker walk)")
        if not (args.context and args.context.strip()):
            raise ProofError("--blind requires --context with a concise neutral human scene")
        save_walk_path = Path(args.save_walk) if args.save_walk else out_path.with_suffix(".blind-walk.json")
        if args.json and Path(args.json).resolve() == save_walk_path.resolve():
            raise ProofError("--save-walk and --json must point to different files")
        prompt = build_blind_walk_prompt(args.context, args.role, base.size)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        if args.runner == "dry-run":
            sandbox_dir = out_path.parent / f"{out_path.stem}.blind-sandbox"
            sandbox_dir.mkdir(parents=True, exist_ok=True)
            base.save(sandbox_dir / "screen.png")
            render_walk_grid(base, step=args.grid_step).save(sandbox_dir / "grid.png")
            (sandbox_dir / "prompt.txt").write_text(prompt, encoding="utf-8")
            payload = {
                "command": "walk",
                "mode": "blind-dry-run",
                "image": str(img_path),
                "size": list(base.size),
                "role": args.role,
                "sandbox": str(sandbox_dir),
                "prompt_file": str(sandbox_dir / "prompt.txt"),
                "compare": str(Path(args.compare)) if args.compare else None,
            }
            write_json_if(Path(args.json) if args.json else None, payload)
            print(compact_json(payload))
            return 0

        blind_bin = find_blind_run_bin()
        if not blind_bin:
            raise ProofError("blind-run CLI not found (run ~/Developer/harness/install.sh)")

        tmp_ctx = None if args.keep_sandbox else tempfile.TemporaryDirectory(prefix="vp-blind-walk-")
        if args.keep_sandbox:
            sandbox_dir = out_path.parent / f"{out_path.stem}.blind-sandbox"
            sandbox_dir.mkdir(parents=True, exist_ok=True)
        else:
            sandbox_dir = Path(tmp_ctx.name)
        try:
            screen_file = sandbox_dir / "screen.png"
            grid_file = sandbox_dir / "grid.png"
            prompt_file = sandbox_dir / "prompt.txt"
            reply_file = sandbox_dir / "reply.txt"
            base.save(screen_file)
            render_walk_grid(base, step=args.grid_step).save(grid_file)
            prompt_file.write_text(prompt, encoding="utf-8")

            cmd = [
                sys.executable,
                str(blind_bin),
                "--runner",
                args.runner,
                "--sandbox",
                str(sandbox_dir),
                "--prompt-file",
                str(prompt_file),
                "--image",
                str(screen_file),
                "--image",
                str(grid_file),
                "--out",
                str(reply_file),
            ]
            if args.model:
                cmd.extend(["--model", args.model])
            proc = subprocess.run(cmd, text=True, capture_output=True)
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
                raise ProofError(f"blind-run ({args.runner}) failed: {detail[:300]}")
            reply_txt = reply_file.read_text(encoding="utf-8") if reply_file.is_file() else ""
            try:
                raw_walk = extract_walk_json_from_reply(reply_txt)
            except ProofError:
                raw_dump = out_path.with_suffix(".blind-raw.txt")
                raw_dump.write_text(reply_txt, encoding="utf-8")
                raise ProofError(f"blind walk reply was not valid walk JSON (raw reply saved to {raw_dump})")
            if not raw_walk.get("author") or raw_walk.get("author") == "Cold Manager":
                raw_walk["author"] = f"Cold Manager ({args.runner})"
            save_walk_path.parent.mkdir(parents=True, exist_ok=True)
            save_walk_path.write_text(json.dumps(raw_walk, indent=2) + "\n", encoding="utf-8")
            blind_walk = parse_walk_data(raw_walk, str(save_walk_path), base.size)
        finally:
            if tmp_ctx is not None:
                tmp_ctx.cleanup()

        if args.compare:
            worker_walk = parse_walk_json(Path(args.compare), base.size)
            walks = [worker_walk, blind_walk]
        else:
            walks = [blind_walk]
    else:
        if args.compare:
            raise ProofError("--compare is only used with --blind (pass 2 positional walk JSON files for offline comparison)")
        if not args.walks or len(args.walks) > 2:
            raise ProofError("walk expects 1 or 2 walk JSON files (or --grid-only / --blind)")
        walks = [parse_walk_json(Path(w), base.size) for w in args.walks]
        save_walk_path = None

    diff = analyze_walk_diff(walks[0], walks[1], img_size=base.size) if len(walks) == 2 else None
    png = render_walk_png(base, walks, diff=diff)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    png.save(out_path)

    html_out = None
    if args.html:
        html_out = Path(args.html)
        html_out.parent.mkdir(parents=True, exist_ok=True)
        html_out.write_text(render_walk_html(base, walks, diff=diff), encoding="utf-8")

    payload: dict[str, Any] = {
        "command": "walk",
        "mode": "compare" if len(walks) == 2 else "single",
        "image": str(img_path),
        "size": list(base.size),
        "output": str(out_path),
        "html": str(html_out) if html_out else None,
        "walks": [
            {
                "author": w["author"],
                "items": len(w["items"]),
                "red": w["red"],
                "green": w["green"],
                "absent": w["absent"],
                "kinds": w["kinds"],
            }
            for w in walks
        ],
    }
    if args.blind:
        payload["blind_runner"] = args.runner
        payload["blind_walk_json"] = str(save_walk_path)
    if diff is not None:
        payload["diff"] = diff
    write_json_if(Path(args.json) if args.json else None, payload)
    print(compact_json(payload))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = ProofArgumentParser(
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
    p_sheet.add_argument("--blur-pct", type=float, default=0.7, help="Squint blur radius as a percent of each image's short side (default 0.7).")
    p_sheet.add_argument("--blur-radius", type=float, default=None, help="Fixed squint blur radius in source pixels (overrides --blur-pct).")
    p_sheet.add_argument("--yt-thumb", action="store_true", help="Overlay YouTube bottom-right duration pill danger zone.")
    p_sheet.add_argument("--yt-banner", action="store_true", help="Overlay YouTube TV/desktop/1546x423 safe bands.")
    p_sheet.add_argument("--circle-mask", action="store_true", help="Emit circular avatar crop preview (circle_mask.png).")
    p_sheet.add_argument("--icon-ladder", action="store_true", help="Emit 180/64/48/32/16px icon legibility strip (icon_ladder.png).")
    p_sheet.add_argument(
        "--fail-low-contrast",
        type=float,
        default=None,
        help="Fail if any item's global tonal range (squint p95-p05, 0-255) is below this; 40 is a reasonable start.",
    )
    p_sheet.add_argument("--json", default=None, help="Override JSON output path (default: <out_dir>/sheet.json).")
    p_sheet.set_defaults(func=cmd_sheet)

    p_crops = sub.add_parser("crops", help="Emit a 1:1 native-pixel loupe crop sheet.")
    p_crops.add_argument("image", help="Source image or PDF file.")
    p_crops.add_argument("-o", "--output", required=True, help="Output PNG path.")
    p_crops.add_argument("--grid", default=None, help="Sample CxR 1:1 native-pixel windows (e.g. 3x3).")
    p_crops.add_argument("--roi", action="append", default=None, help="Repeatable 1:1 crop inside the image: x,y,w,h or label:x,y,w,h.")
    p_crops.add_argument("--gutter", action="store_true", help="Extract 1:1 center-gutter seam and outer-edge strips.")
    p_crops.add_argument("--crop-size", type=int, default=300, help="Default window size in pixels for --grid/--gutter.")
    p_crops.add_argument("--cols", type=int, default=None, help="Grid columns for output loupe sheet.")
    p_crops.add_argument("--page", type=int, default=1, help="PDF page number (when input is a PDF).")
    p_crops.add_argument("--dpi", type=int, default=300, help="PDF rasterization DPI (default 300 for print inspection).")
    p_crops.add_argument("--no-overview", action="store_true", help="Omit annotated overview map above loupe tiles.")
    p_crops.add_argument("--fail-blank", action="store_true", help="Fail if any crop has luma std-dev < 1.0.")
    p_crops.add_argument("--json", default=None, help="Optional path to write JSON metrics.")
    p_crops.set_defaults(func=cmd_crops)

    p_diff = sub.add_parser("diff", help="Build Before | After | 5x Amplified Heat-Diff comparison.")
    p_diff.add_argument("before", help="Before image, PDF, or directory of images.")
    p_diff.add_argument("after", help="After image, PDF, or directory of images.")
    p_diff.add_argument("-o", "--output", required=True, help="Output image path, or a directory for per-pair PNGs (PDF and directory inputs).")
    p_diff.add_argument("--amplify", type=float, default=5.0, help="Heat-diff amplification multiplier (default 5.0).")
    p_diff.add_argument("--threshold", type=int, default=0, help="Per-pixel max-channel delta threshold (default 0).")
    p_diff.add_argument("--page", type=int, default=None, help="Compare only this PDF page (default: every page).")
    p_diff.add_argument("--dpi", type=int, default=150, help="PDF rasterization DPI.")
    p_diff.add_argument("--fail-max-changed-pct", type=float, default=None, help="Fail if any pair's changed-pixel percentage exceeds this (0 = any changed pixel).")
    p_diff.add_argument("--fail-max-delta", type=float, default=None, help="Fail if max_delta exceeds threshold.")
    p_diff.add_argument("--fail-if-identical", action="store_true", help="Fail if not a single pixel differs.")
    p_diff.add_argument("--allow-unmatched", action="store_true", help="Do not fail on a page-count mismatch or on files present on one side only.")
    p_diff.add_argument("--json", default=None, help="Optional path to write JSON metrics.")
    p_diff.set_defaults(func=cmd_diff)

    p_seq = sub.add_parser("sequence", help="Detect reverting single-frame pops and dropped-frame stutters in video or frame directories.")
    p_seq.add_argument("source", help="Video file (.mp4/.mov/...) or directory of sequential image frames.")
    p_seq.add_argument("-o", "--output-dir", required=True, help="Output directory for pops.png and sequence.json.")
    p_seq.add_argument("--top", type=int, default=6, help="Number of proof rows to render (pops and stutters first).")
    p_seq.add_argument("--fps", type=float, default=None, help="Sample video at this rate instead of every frame (hides single-frame pops; for surveying long video).")
    p_seq.add_argument("--analysis-size", type=int, default=640, help="Analyse frames scaled so the long side is at most this many px (0 = native).")
    p_seq.add_argument("--patch-size", type=int, default=8, help="Local patch window in analysis pixels for max_patch_delta.")
    p_seq.add_argument("--mad-sigma", type=float, default=6.0, help="Threshold multiplier (median + sigma*MAD) for listing other changes such as cuts.")
    p_seq.add_argument("--min-delta", type=float, default=2.0, help="Smallest mean gray change that can count (a single patch needs three times this).")
    p_seq.add_argument("--fail-pops", action="store_true", help="Fail if any reverting pop or dropped-frame stutter is detected.")
    p_seq.add_argument("--fail-max-pops", type=int, default=None, help="Fail if pops plus stutters exceed this count.")
    p_seq.add_argument("--json", default=None, help="Override JSON output path (default: <out_dir>/sequence.json).")
    p_seq.set_defaults(func=cmd_sequence)

    p_cad = sub.add_parser(
        "cadence",
        help="Measure how long a video goes without new picture (dead air): novelty events per minute and the longest stretch with nothing new.",
    )
    p_cad.add_argument("source", help="Video file (.mp4/.mov/...).")
    p_cad.add_argument("-o", "--output-dir", required=True, help="Output directory for cadence.png and cadence.json.")
    p_cad.add_argument("--sample-fps", type=float, default=10.0, help="Analyse this many frames per second (default 10).")
    p_cad.add_argument("--lag", type=float, default=0.5, help="Compare each sample with the picture this many seconds earlier (default 0.5).")
    p_cad.add_argument("--analysis-size", type=int, default=320, help="Long side of the analysed frames in px (default 320).")
    p_cad.add_argument("--grid", default="8x5", help="Patch grid CxR for locating change (default 8x5).")
    p_cad.add_argument("--reach", type=int, default=4, help="Shift allowance in analysis px before a change counts, so drift and slow pans are not news (default 4).")
    p_cad.add_argument("--event-delta", type=float, default=10.0, help="Patch novelty (mean gray levels, 0-255) that counts as new picture (default 10).")
    p_cad.add_argument("--frozen-delta", type=float, default=0.25, help="Mean frame-to-frame change below which the picture counts as frozen (default 0.25).")
    p_cad.add_argument(
        "--mask",
        type=parse_fraction_rect,
        action="append",
        default=[],
        help="Repeatable x,y,w,h in fractions of the frame (e.g. 0,0.8,1,0.2 for a caption band) that never counts as new picture.",
    )
    p_cad.add_argument("--start", type=float, default=None, help="Analyse from this time in seconds.")
    p_cad.add_argument("--end", type=float, default=None, help="Analyse up to this time in seconds.")
    p_cad.add_argument("--top", type=int, default=6, help="Thumbnail rows for the longest gaps (default 6).")
    p_cad.add_argument("--fail-gap", type=float, default=None, help="Fail if any stretch with nothing new is longer than this many seconds.")
    p_cad.add_argument("--fail-frozen", type=float, default=None, help="Fail if the picture is frozen for longer than this many seconds.")
    p_cad.add_argument("--json", default=None, help="Override JSON output path (default: <out_dir>/cadence.json).")
    p_cad.set_defaults(func=cmd_cadence)

    p_pdf = sub.add_parser("pdf", help="Inspect print PDF geometry, embedded fonts, bleed, and CMYK TAC.")
    p_pdf.add_argument("pdf", help="Input PDF file.")
    p_pdf.add_argument("-o", "--output-dir", required=True, help="Output directory for geometry/TAC PNGs and pdf_proof.json.")
    p_pdf.add_argument("--trim", default=None, help="Trim size WxH in inches (e.g. 8.5x8.5); every page must be trim + 2x bleed, single or facing spread.")
    p_pdf.add_argument("--bleed", type=float, default=0.125, help="Bleed on each edge in inches (default 0.125; 0 for trimmed PDFs).")
    p_pdf.add_argument("--safe", type=float, default=0.50, help="Outer safe margin inside trim in inches (default 0.50).")
    p_pdf.add_argument("--gutter", type=float, default=0.625, help="Gutter danger band inside trim in inches, on each side of a spread's fold (default 0.625).")
    p_pdf.add_argument(
        "--binding-side",
        choices=("auto", "left", "right", "both", "center"),
        default="auto",
        help="Gutter placement (default auto: odd=left, even=right, spread=center).",
    )
    p_pdf.add_argument("--pages", default=None, help="Optional page subset spec (e.g. 1-4,8).")
    p_pdf.add_argument("--dpi", type=int, default=150, help="Rasterization DPI (default 150).")
    p_pdf.add_argument("--cell-width", type=int, default=520, help="Cell width for combined geometry.png and tac.png sheets.")
    p_pdf.add_argument("--tac-warn", type=float, default=240.0, help="TAC warning threshold percent (default 240).")
    p_pdf.add_argument("--tac-max", type=float, default=280.0, help="TAC over-limit threshold percent (default 280).")
    p_pdf.add_argument("--cmyk-profile", default=None, help="ICC CMYK profile used to estimate TAC for RGB PDFs (without it, RGB-only PDFs report TAC as not measured).")
    p_pdf.add_argument("--fail-unembedded-fonts", action="store_true", help="Fail if any PDF font is not embedded.")
    p_pdf.add_argument(
        "--fail-bleed",
        "--fail-bleed-sliver",
        dest="fail_bleed",
        action="store_true",
        help="Fail if any page is not trim + bleed or shows a white sliver in the bleed (needs --trim).",
    )
    p_pdf.add_argument("--fail-tac", type=float, default=None, help="Fail if max page TAC exceeds this percent (needs CMYK content or --cmyk-profile).")
    p_pdf.add_argument("--json", default=None, help="Override JSON output path (default: <out_dir>/pdf_proof.json).")
    p_pdf.set_defaults(func=cmd_pdf)

    p_walk = sub.add_parser(
        "walk",
        help="Render an item-by-item visual screen walk (origin kind, purpose, red/green) or run an isolated cold blind walk and compare against a worker walk.",
    )
    p_walk.add_argument("image", help="Rendered screenshot image.")
    p_walk.add_argument("walks", nargs="*", help="1 walk JSON for a single walk, or 2 walk JSONs to compare independently chosen boundaries.")
    p_walk.add_argument("-o", "--output", required=True, help="Output annotated PNG path.")
    p_walk.add_argument("--grid-only", action="store_true", help="Output a coordinate grid overlay on the screenshot for measuring box coordinates.")
    p_walk.add_argument("--grid-step", type=int, default=None, help="Grid line spacing in pixels for --grid-only or --blind.")
    p_walk.add_argument("--blind", action="store_true", help="Run an isolated cold blind walk via blind-run (two-beat: necessity/translation then craft).")
    p_walk.add_argument("--context", default=None, help="Neutral 1-sentence human scene for --blind (never pass builder checklists or fix lists).")
    p_walk.add_argument("--role", choices=("insider-user", "stranger"), default="insider-user", help="Cold walker persona for --blind (default: insider-user).")
    p_walk.add_argument("--runner", choices=("codex", "claude", "agy", "dry-run"), default="codex", help="Isolated runner for --blind (default: codex; dry-run writes sandbox without calling an LLM).")
    p_walk.add_argument("--model", default=None, help="Optional model override for --blind.")
    p_walk.add_argument("--compare", default=None, help="Optional locked Worker walk JSON to compare against AFTER --blind finishes independently.")
    p_walk.add_argument("--save-walk", default=None, help="Optional path to save the cold blind walk JSON (default: <output>.blind-walk.json).")
    p_walk.add_argument("--keep-sandbox", action="store_true", help="Keep the temporary blind sandbox directory beside -o for auditing.")
    p_walk.add_argument("--html", default=None, help="Optional self-contained hover-synced HTML path (for <agent-embed> or local-url).")
    p_walk.add_argument("--json", default=None, help="Optional path to write JSON summary.")
    p_walk.set_defaults(func=cmd_walk)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ProofError as exc:
        print(f"visual-proof: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        # An output path that cannot be created or written is an input error, not a crash.
        where = f" ({exc.filename})" if exc.filename else ""
        print(f"visual-proof: {exc.strerror or exc}{where}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
