"""Archival paper background normalization and full-bleed plate extension helpers."""

from __future__ import annotations

from PIL import Image, ImageDraw

RGB = tuple[int, int, int]
CREAM_HEX = "#FAF6EE"
CREAM_RGB: RGB = (250, 246, 238)


def hex_to_rgb(color: str | RGB) -> RGB:
    """Convert a #RRGGBB hex string or RGB 3-tuple to an RGB tuple."""
    if isinstance(color, tuple):
        return (int(color[0]), int(color[1]), int(color[2]))
    cleaned = color.strip().lstrip("#")
    if len(cleaned) != 6:
        raise ValueError(f"Expected 6-digit hex color, got {color!r}")
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def normalize_paper(
    im: Image.Image,
    *,
    target: str | RGB = CREAM_RGB,
    sample_pt: tuple[int, int] = (20, 20),
    lo: int = 15,
    hi: int = 30,
    sample_radius: int = 2,
) -> Image.Image:
    """Smoothly snap near-paper pixels within L-infinity [lo, hi] to an exact archival paper RGB."""
    if hi <= lo:
        raise ValueError(f"Expected hi > lo, got lo={lo}, hi={hi}")
    rgb_im = im.convert("RGB")
    w, h = rgb_im.size
    px = rgb_im.load()
    sx, sy = sample_pt

    rs: list[int] = []
    gs: list[int] = []
    bs: list[int] = []
    for dy in range(-sample_radius, sample_radius + 1):
        for dx in range(-sample_radius, sample_radius + 1):
            r, g, b = px[max(0, min(w - 1, sx + dx)), max(0, min(h - 1, sy + dy))]
            rs.append(r)
            gs.append(g)
            bs.append(b)
    rs.sort()
    gs.sort()
    bs.sort()
    mid = len(rs) // 2
    br, bg, bb = rs[mid], gs[mid], bs[mid]
    tr, tg, tb = hex_to_rgb(target)

    out = rgb_im.copy()
    opx = out.load()
    span = float(hi - lo)
    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            d = max(abs(r - br), abs(g - bg), abs(b - bb))
            if d <= lo:
                opx[x, y] = (tr, tg, tb)
            elif d < hi:
                t = (d - lo) / span
                opx[x, y] = (
                    int(round(tr * (1.0 - t) + r * t)),
                    int(round(tg * (1.0 - t) + g * t)),
                    int(round(tb * (1.0 - t) + b * t)),
                )
    return out


def find_ground_y(
    im: Image.Image,
    *,
    search_start_ratio: float = 0.65,
    ink_sum_threshold: int = 360,
    step_x: int = 3,
) -> int:
    """Locate the horizontal ground-line row with the highest density of dark ink pixels."""
    rgb_im = im.convert("RGB")
    w, h = rgb_im.size
    px = rgb_im.load()
    best_y, best_count = int(h * 0.9), -1
    for y in range(int(h * search_start_ratio), h):
        count = sum(1 for x in range(0, w, step_x) if (px[x, y][0] + px[x, y][1] + px[x, y][2]) < ink_sum_threshold)
        if count > best_count:
            best_count, best_y = count, y
    return best_y


def sample_ground_band(im: Image.Image, gy: int, sample_x: int, half_h: int = 5) -> Image.Image:
    """Sample a 1px-wide vertical strip straddling a ground line for seamless edge extension."""
    x = max(0, min(im.width - 1, sample_x))
    y0 = max(0, gy - half_h)
    y1 = min(im.height, gy + half_h + 1)
    return im.crop((x, y0, x + 1, y1))


def extend_ground_line(
    canvas: Image.Image,
    gy: int,
    strip: Image.Image,
    x0: int,
    x1: int,
    half_h: int = 5,
) -> None:
    """Stretch a sampled ground-line strip horizontally across [x0, x1) onto canvas."""
    if x1 <= x0:
        return
    tiled = strip.resize((x1 - x0, strip.height), Image.Resampling.NEAREST)
    canvas.paste(tiled, (x0, gy - half_h))


def extend_bleed_edges(
    canvas: Image.Image,
    placed: Image.Image,
    ox: int,
    oy: int,
    *,
    left: bool = False,
    right: bool = False,
    top: bool = False,
    bottom: bool = False,
    inset_px: int = 6,
    band_px: int = 4,
) -> None:
    """Extend edge strips of a placed illustration cleanly to canvas bleed edges."""
    pw, ph = placed.size
    cw, ch = canvas.size

    if top and oy > 0:
        y0 = min(ph - 1, inset_px)
        y1 = min(ph, y0 + band_px)
        top_band = placed.crop((0, y0, pw, y1))
        canvas.paste(top_band.resize((pw, oy + y0 + 1), Image.Resampling.NEAREST), (ox, 0))

    if bottom and oy + ph < ch:
        y1 = max(1, ph - inset_px)
        y0 = max(0, y1 - band_px)
        bot_band = placed.crop((0, y0, pw, y1))
        rem = ch - (oy + y1)
        canvas.paste(bot_band.resize((pw, rem), Image.Resampling.NEAREST), (ox, oy + y1))

    if left and ox > 0:
        x0 = min(pw - 1, inset_px)
        x1 = min(pw, x0 + band_px)
        left_col = placed.crop((x0, 0, x1, ph))
        canvas.paste(left_col.resize((ox + x0, ph), Image.Resampling.NEAREST), (0, oy))

    if right and ox + pw < cw:
        x1 = max(1, pw - inset_px)
        x0 = max(0, x1 - band_px)
        right_col = placed.crop((x0, 0, x1, ph))
        rem = cw - (ox + x1)
        canvas.paste(right_col.resize((rem, ph), Image.Resampling.NEAREST), (ox + x1, oy))


def erase_box(im: Image.Image, box: tuple[int, int, int, int], fill: str | RGB = CREAM_RGB) -> Image.Image:
    """Fill a rectangular box with archival paper color to remove stray art artifacts."""
    out = im.copy()
    ImageDraw.Draw(out).rectangle(box, fill=hex_to_rgb(fill))
    return out
