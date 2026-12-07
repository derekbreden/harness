"""Lulu Press hardcover casewrap raster wrap-extender and cosine-feathered spine composer."""

from __future__ import annotations

import base64
import io
import math
import os
from collections.abc import Sequence

from PIL import Image

from .specs import BookSpec, LULU_85X85_CW_32

RGB = tuple[int, int, int]


def _render_vertical_gradient(
    width: int,
    height: int,
    stops: Sequence[tuple[float, RGB]],
) -> Image.Image:
    if len(stops) < 2:
        raise ValueError("bg_stops requires at least 2 (position, rgb) entries")
    ordered = sorted(stops, key=lambda item: item[0])
    img = Image.new("RGB", (width, height))
    px = img.load()

    # Convert fractional stops to exact integer Y rows matching the canonical builder.
    row_stops: list[tuple[int, RGB]] = []
    for idx, (pos, color) in enumerate(ordered):
        if idx == 0:
            y_pos = 0
        elif idx == len(ordered) - 1:
            y_pos = height - 1
        else:
            y_pos = int(height * pos)
        row_stops.append((y_pos, color))

    seg = 0
    for y in range(height):
        while seg + 1 < len(row_stops) - 1 and y > row_stops[seg + 1][0]:
            seg += 1
        y0, c0 = row_stops[seg]
        y1, c1 = row_stops[seg + 1]
        t = (y - y0) / max(1, y1 - y0)
        col = (
            int(round(c0[0] * (1.0 - t) + c1[0] * t)),
            int(round(c0[1] * (1.0 - t) + c1[1] * t)),
            int(round(c0[2] * (1.0 - t) + c1[2] * t)),
        )
        for x in range(width):
            px[x, y] = col
    return img


def compose_casewrap_image(
    front_image: str | os.PathLike[str] | Image.Image,
    *,
    bg_stops: Sequence[tuple[float, RGB]],
    spec: BookSpec = LULU_85X85_CW_32,
    dpi: int = 200,
    top_color: RGB | None = None,
    bottom_color: RGB | None = None,
    vertical_feather_px: int | None = None,
    spine_feather_px: int | None = None,
    right_mirror_px: int | None = None,
) -> Image.Image:
    """Compose a full-bleed casewrap cover raster with feathered top/bottom wrap and spine."""
    width = int(round(spec.cover_w_in * dpi))
    height = int(round(spec.cover_h_in * dpi))
    front_w = int(round(spec.interior_w_in * dpi))
    front_h = int(round(spec.interior_h_in * dpi))
    front_x = int(round(spec.cover_panel_x_front_in * dpi))
    front_y = int(round(spec.cover_panel_y_in * dpi))

    scale = dpi / 200.0
    v_feather = vertical_feather_px if vertical_feather_px is not None else max(2, int(round(28 * scale)))
    s_feather = spine_feather_px if spine_feather_px is not None else max(2, int(round(160 * scale)))
    r_mirror = right_mirror_px if right_mirror_px is not None else max(0, width - (front_x + front_w))

    bg = _render_vertical_gradient(width, height, bg_stops)
    bg_px = bg.load()

    if isinstance(front_image, Image.Image):
        raw = front_image.convert("RGB")
    else:
        raw = Image.open(front_image).convert("RGB")
    front_sq = raw.resize((front_w, front_h), Image.Resampling.LANCZOS)

    sq_px = front_sq.load()
    sample_x = front_w // 2
    sample_inset = max(1, int(round(4 * scale)))
    top_col = top_color if top_color is not None else sq_px[sample_x, min(front_h - 1, sample_inset)]
    bot_col = bottom_color if bottom_color is not None else sq_px[sample_x, max(0, front_h - 1 - sample_inset)]

    front_tall = Image.new("RGB", (front_w, height))
    front_tall.paste(front_sq, (0, front_y))
    if front_y > 0:
        front_tall.paste(Image.new("RGB", (front_w, front_y), top_col), (0, 0))
    bottom_start = front_y + front_h
    if bottom_start < height:
        front_tall.paste(Image.new("RGB", (front_w, height - bottom_start), bot_col), (0, bottom_start))

    ft_px = front_tall.load()
    if v_feather >= 2:
        denom = float(v_feather - 1)
        for dy in range(v_feather):
            t = 0.5 - 0.5 * math.cos(math.pi * (dy / denom))
            yt = front_y + dy
            yb = bottom_start - 1 - dy
            for x in range(front_w):
                if 0 <= yt < height:
                    rt, gt, bt = ft_px[x, yt]
                    ft_px[x, yt] = (
                        int(round(top_col[0] * (1.0 - t) + rt * t)),
                        int(round(top_col[1] * (1.0 - t) + gt * t)),
                        int(round(top_col[2] * (1.0 - t) + bt * t)),
                    )
                if 0 <= yb < height:
                    rb, gb, bb = ft_px[x, yb]
                    ft_px[x, yb] = (
                        int(round(bot_col[0] * (1.0 - t) + rb * t)),
                        int(round(bot_col[1] * (1.0 - t) + gb * t)),
                        int(round(bot_col[2] * (1.0 - t) + bb * t)),
                    )

    bg.paste(front_tall, (front_x, 0))

    if r_mirror > 0 and front_x + front_w < width:
        mirror_src_w = min(r_mirror, front_w)
        right_wrap = front_tall.crop((front_w - mirror_src_w, 0, front_w, height)).transpose(
            Image.Transpose.FLIP_LEFT_RIGHT
        )
        if right_wrap.width < width - (front_x + front_w):
            right_wrap = right_wrap.resize((width - (front_x + front_w), height), Image.Resampling.LANCZOS)
        bg.paste(right_wrap, (front_x + front_w, 0))

    feather_w = min(s_feather, front_x, front_w)
    if feather_w >= 2:
        left_mirror = front_tall.crop((0, 0, feather_w, height)).transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        lm_px = left_mirror.load()
        denom = float(feather_w - 1)
        for dx in range(feather_w):
            t = 0.5 - 0.5 * math.cos(math.pi * (dx / denom))
            x = front_x - feather_w + dx
            for y in range(height):
                r0, g0, b0 = bg_px[x, y]
                r1, g1, b1 = lm_px[dx, y]
                bg_px[x, y] = (
                    int(round(r0 * (1.0 - t) + r1 * t)),
                    int(round(g0 * (1.0 - t) + g1 * t)),
                    int(round(b0 * (1.0 - t) + b1 * t)),
                )

    return bg


def casewrap_data_uri(
    front_image: str | os.PathLike[str] | Image.Image,
    *,
    bg_stops: Sequence[tuple[float, RGB]],
    spec: BookSpec = LULU_85X85_CW_32,
    dpi: int = 200,
    top_color: RGB | None = None,
    bottom_color: RGB | None = None,
    vertical_feather_px: int | None = None,
    spine_feather_px: int | None = None,
    right_mirror_px: int | None = None,
    jpeg_quality: int = 93,
    subsampling: int = 0,
) -> str:
    """Compose a casewrap raster and encode it as an inline JPEG data URI for WeasyPrint."""
    img = compose_casewrap_image(
        front_image,
        bg_stops=bg_stops,
        spec=spec,
        dpi=dpi,
        top_color=top_color,
        bottom_color=bottom_color,
        vertical_feather_px=vertical_feather_px,
        spine_feather_px=spine_feather_px,
        right_mirror_px=right_mirror_px,
    )
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=jpeg_quality, subsampling=subsampling)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
