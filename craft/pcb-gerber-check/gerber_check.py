#!/usr/bin/env python3
"""Independent RS-274X Gerber + Excellon fab-bundle verifier that fails on anything it cannot read or check."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import zipfile
from typing import Any

from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points, polygonize_full, unary_union

from excellon_parse import DrillHit, parse_drill_format, parse_excellon
from gerber_parse import CHORD_TOL_MM, MAX_REPORTED_ISSUES, parse_gerber
from netlist_check import compare_netlist, load_netlist

MIL_PER_MM = 1000.0 / 25.4
MIN_ISLAND_AREA_MM2 = 1e-5
# Slack allowed when a measured value is compared with a threshold (polygon chords plus exporter rounding).
COMPARE_TOL_MM = 0.001
MAX_LISTED = 10
EXIT_NOT_FULLY_CHECKED = 3

NOT_CHECKED = [
    "solder mask and silkscreen layers (inventoried only)",
    "minimum trace width",
    "blind or buried vias (every plated hit is treated as a through hole)",
]

_GERBER_SNIFF = re.compile(r"%FS[A-Z]|%MO(?:IN|MM)\*|%ADD\d+|%AM[A-Za-z_.$]|%LP[DC]\*|^G0?4[ \t]|D0?[123]\*", re.M)
_EXCELLON_SNIFF = re.compile(r"^\s*M48\s*$|^\s*T\d+[A-Z0-9.+-]*C[\d.]+", re.M)
_DRILL_EXT = (".drl", ".xln", ".exc", ".drd", ".nc", ".ncd", ".tap")
_EXT_LAYERS = {
    ".gtl": ("copper", "F_Cu"),
    ".gbl": ("copper", "B_Cu"),
    ".gts": ("mask", "F_Mask"),
    ".gbs": ("mask", "B_Mask"),
    ".gtp": ("paste", "F_Paste"),
    ".gbp": ("paste", "B_Paste"),
    ".gto": ("silk", "F_Silk"),
    ".gbo": ("silk", "B_Silk"),
    ".gko": ("outline", "Edge_Cuts"),
    ".gm1": ("outline", "Edge_Cuts"),
    ".cmp": ("copper", "F_Cu"),
    ".sol": ("copper", "B_Cu"),
    ".stc": ("mask", "F_Mask"),
    ".sts": ("mask", "B_Mask"),
    ".crc": ("paste", "F_Paste"),
    ".crs": ("paste", "B_Paste"),
    ".plc": ("silk", "F_Silk"),
    ".pls": ("silk", "B_Silk"),
}
# X2 file functions that describe documentation or process layers this tool does not check.
_X2_UNCHECKED = {
    "assemblydrawing", "arraydrawing", "fabricationdrawing", "otherdrawing", "drillmap", "vcutmap", "other", "glue",
    "carbonmask", "goldmask", "heatsinkmask", "peelablemask", "silvermask", "tinmask", "component", "pads",
    "viatenting", "viafill", "depthrout", "vcut",
}  # fmt: skip
_SIDE_WORDS = r"(?:solder|paste|mask|silk(?:screen)?|legend|overlay|cream|stop)"


def _side(stem: str) -> str | None:
    if re.search(r"(?:^|[^a-z])b[_.](?:mask|paste|silk)", stem):
        return "B"
    if re.search(r"(?:^|[^a-z])f[_.](?:mask|paste|silk)", stem):
        return "F"
    if re.search(rf"(?:bottom|bot|back)[_.-]?{_SIDE_WORDS}|{_SIDE_WORDS}[_.-]?(?:layer)?[_.-]?(?:bottom|bot|back)|bstop|bcream", stem):
        return "B"
    if re.search(rf"(?:top|front)[_.-]?{_SIDE_WORDS}|{_SIDE_WORDS}[_.-]?(?:layer)?[_.-]?(?:top|front)|tstop|tcream", stem):
        return "F"
    return None


def classify_file(filename: str, content: str) -> dict[str, Any]:
    """Decide what a bundle file is.

    Returns `category` (copper, mask, paste, silk, outline, drill, ignored, or None when the file holds Gerber or
    Excellon data this tool cannot place), `layer`, `reason`, and `problem` (set when the file is placed but
    something about it contradicts itself).
    """
    base = os.path.basename(filename)
    low = base.lower()
    ext = os.path.splitext(low)[1]
    head = content[:8000]

    def out(category: str | None, layer: str | None = None, reason: str = "", problem: str | None = None) -> dict[str, Any]:
        return {"category": category, "layer": layer, "reason": reason, "problem": problem}

    if base.startswith("."):
        return out("ignored", reason="hidden file")
    is_gerber = bool(_GERBER_SNIFF.search(head))
    if not is_gerber and (_EXCELLON_SNIFF.search(head) or ext in _DRILL_EXT):
        name_npth = bool(re.search(r"npth|non[-_ ]?plated|unplated", low))
        name_pth = not name_npth and bool(re.search(r"(?<![a-z])pth(?![a-z])|plated", low))
        m_ff = re.search(r"TF\.FileFunction,(NonPlated|Plated)", head, re.I)
        m_type = re.search(r"TYPE\s*=\s*(NON[_\- ]?PLATED|PLATED)", head, re.I)
        head_says = [m.group(1).upper().startswith("NON") for m in (m_ff, m_type) if m]
        head_npth = bool(head_says) and all(head_says)
        head_pth = bool(head_says) and not any(head_says)
        problem = None
        if head_says and not (head_npth or head_pth):
            problem = "header comments disagree about plating"
        elif (name_npth and head_pth) or (name_pth and head_npth):
            problem = "file name and header disagree about plating"
        npth = head_npth or (name_npth and not head_pth)
        source = "header" if head_says else ("file name" if (name_npth or name_pth) else "default")
        return out("drill", "NPTH" if npth else "PTH", reason=f"Excellon drill file, plating from {source}", problem=problem)
    if not is_gerber:
        return out("ignored", reason="not Gerber or Excellon data")

    m_x2 = re.search(r"(?:%|G0?4\s*#@!\s*)TF\.FileFunction,([^%*\r\n]+)\*", head)
    if m_x2:
        parts = [p.strip() for p in m_x2.group(1).split(",")]
        kind = parts[0].lower()
        why = f"X2 file function {m_x2.group(1).strip()}"
        if kind == "copper":
            pos = parts[2].lower() if len(parts) >= 3 else ""
            m_l = re.fullmatch(r"L(\d+)", parts[1].upper()) if len(parts) >= 2 else None
            if pos == "top":
                return out("copper", "F_Cu", why)
            if pos == "bot":
                return out("copper", "B_Cu", why)
            if pos == "inr" and m_l and int(m_l.group(1)) >= 2:
                return out("copper", f"In{int(m_l.group(1)) - 1}_Cu", why)
            return out(None, reason=f"{why}: copper layer without a usable position")
        if kind == "profile":
            return out("outline", "Edge_Cuts", why)
        if kind in ("soldermask", "paste", "legend"):
            side = {"top": "F", "bot": "B"}.get(parts[1].lower() if len(parts) >= 2 else "")
            if side is None:
                return out(None, reason=f"{why}: no top/bot side")
            cat, suffix = {"soldermask": ("mask", "Mask"), "paste": ("paste", "Paste"), "legend": ("silk", "Silk")}[kind]
            return out(cat, f"{side}_{suffix}", why)
        if kind in ("plated", "nonplated"):
            return out(None, reason=f"{why}: Gerber-format drill layers are not read — export Excellon drill files")
        if kind in _X2_UNCHECKED:
            return out("ignored", reason=f"{why} (not a checked layer)")
        return out(None, reason=f"{why}: unknown file function")

    if ext in _EXT_LAYERS:
        return out(*_EXT_LAYERS[ext], reason=f"extension {ext}")
    m_in = re.search(r"(?:^|[^a-z])in(\d+)[_.]cu", low) or re.search(r"inner(?:layer)?[_.-]?(\d+)", low)
    if m_in and int(m_in.group(1)) >= 1:
        return out("copper", f"In{int(m_in.group(1))}_Cu", "file name")
    m_ext = re.fullmatch(r"\.g(\d+)", ext)
    if m_ext and int(m_ext.group(1)) >= 1:
        return out("copper", f"In{int(m_ext.group(1))}_Cu", f"extension {ext}")
    m_ext = re.fullmatch(r"\.gl(\d+)", ext)
    if m_ext and int(m_ext.group(1)) >= 2:
        return out("copper", f"In{int(m_ext.group(1)) - 1}_Cu", f"extension {ext}")
    if re.fullmatch(r"\.gp\d+", ext):
        return out(None, reason=f"extension {ext}: internal plane layers are negative images, which are not read")
    if re.fullmatch(r"\.gm\d+|\.gd\d+|\.gg\d+|\.gpt|\.gpb", ext):
        return out("ignored", reason=f"extension {ext} (mechanical or drawing layer, not checked)")

    if re.search(r"edge[_.]?cuts|outline|profile", low):
        return out("outline", "Edge_Cuts", "file name")
    for words, cat, suffix in ((r"paste|cream", "paste", "Paste"), (r"mask|[tb]stop", "mask", "Mask"), (r"silk|legend|overlay", "silk", "Silk")):
        if re.search(words, low):
            side = _side(low)
            if side is None:
                return out(None, reason=f"{cat} layer but the file name does not say top or bottom")
            return out(cat, f"{side}_{suffix}", "file name")
    if re.search(r"(?:^|[^a-z])f[_.]cu|top[_.]cu|copper[_.-]?top|top[_.-]?copper|toplayer|(?:^|[-_. ])top\.[a-z0-9]+$", low):
        return out("copper", "F_Cu", "file name")
    if re.search(
        r"(?:^|[^a-z])b[_.]cu|bot(?:tom)?[_.]cu|copper[_.-]?bot(?:tom)?|bot(?:tom)?[_.-]?copper|bottomlayer|(?:^|[-_. ])(?:bottom|bot)\.[a-z0-9]+$",
        low,
    ):
        return out("copper", "B_Cu", "file name")
    return out(None, reason="Gerber data, but neither an X2 file function nor the file name says which layer it is")


def _extract_polygons(geom: BaseGeometry, min_area: float = MIN_ISLAND_AREA_MM2) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    polys: list[Polygon] = []

    def _walk(g: BaseGeometry) -> None:
        if isinstance(g, Polygon):
            if g.area >= min_area:
                polys.append(g)
        elif hasattr(g, "geoms"):
            for sub in g.geoms:
                _walk(sub)

    _walk(geom)
    return polys


def reconstruct_outline(parsed: dict[str, Any]) -> tuple[BaseGeometry | None, str | None]:
    """Return (board area, problem). The board is every closed loop at even nesting depth, so cut-outs are holes.

    A problem can come with a board: strokes that close no loop (a slot drawn as a single line, a gap) leave part
    of the outline unread even when the rest forms a board.
    """
    lines = []
    for ln in parsed.get("centerlines", []):
        pts = [(round(x, 4), round(y, 4)) for x, y in ln.coords]
        if len(set(pts)) >= 2:
            lines.append(LineString(pts))
    faces: list[Polygon] = []
    loose_mm = 0.0
    if lines:
        polys, dangles, cuts, invalid = polygonize_full(unary_union(lines))
        faces = [p for p in polys.geoms if p.area > 1e-6]
        loose_mm = dangles.length + cuts.length + invalid.length
    if not faces:
        regions = [g for g in parsed.get("regions", []) if g.area > 1e-6]
        if regions:
            board = unary_union(regions)
            return (board, None) if not board.is_empty else (None, "outline regions are empty")
        return None, ("outline strokes do not form a closed loop" if lines else "outline file draws nothing")
    shells = [Polygon(f.exterior) for f in faces]
    kept = []
    for i, face in enumerate(faces):
        pt = face.representative_point()
        depth = sum(1 for j, shell in enumerate(shells) if j != i and shell.contains(pt))
        if depth % 2 == 0:
            kept.append(face)
    board = unary_union(kept)
    if board.is_empty:
        return None, "outline loops enclose no area"
    if loose_mm > 1e-3:
        return board, f"{loose_mm:.3f} mm of outline strokes are not part of any closed loop"
    return board, None


class _DSU:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _layer_sort_key(name: str) -> tuple[int, str]:
    if name == "F_Cu":
        return (0, name)
    m = re.match(r"In(\d+)_Cu$", name)
    if m:
        return (int(m.group(1)), name)
    if name == "B_Cu":
        return (99, name)
    return (50, name)


def _load_bundle(path: str) -> list[tuple[str, str]]:
    files: list[tuple[str, str]] = []
    if os.path.isfile(path) and zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                if info.is_dir() or "__MACOSX" in info.filename:
                    continue
                files.append((info.filename, zf.read(info).decode("utf-8", errors="replace")))
    elif os.path.isdir(path):
        for root, dirs, names in os.walk(path):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "__MACOSX")
            for fn in sorted(names):
                fp = os.path.join(root, fn)
                with open(fp, encoding="utf-8", errors="replace") as f:
                    files.append((os.path.relpath(fp, path), f.read()))
    else:
        raise FileNotFoundError(f"expected a .zip archive or a directory of Gerber/Excellon files: {path}")
    return files


def _polygons(geom: BaseGeometry | None) -> list[Polygon]:
    return _extract_polygons(geom, min_area=0.0) if geom is not None else []


def _render_overview(
    out_path: str,
    outline: BaseGeometry | None,
    copper_islands: dict[str, list[Polygon]],
    drills: list[DrillHit],
    hotspots: list[dict[str, Any]],
) -> None:
    """Render an overview PNG or SVG of board outline, copper stackup, drills, and flagged locations."""
    outline_polys = _polygons(outline)
    all_geoms: list[BaseGeometry] = list(outline_polys)
    for polys in copper_islands.values():
        all_geoms.extend(polys)
    if not all_geoms:
        return

    minx = min(g.bounds[0] for g in all_geoms)
    miny = min(g.bounds[1] for g in all_geoms)
    maxx = max(g.bounds[2] for g in all_geoms)
    maxy = max(g.bounds[3] for g in all_geoms)
    bw = max(1e-3, maxx - minx)
    bh = max(1e-3, maxy - miny)

    layer_hex = {"F_Cu": "#d94e4e", "B_Cu": "#3a78c9", "In1_Cu": "#3ca374", "In2_Cu": "#d99a38", "In3_Cu": "#9b59b6", "In4_Cu": "#1abc9c"}
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)

    if out_path.lower().endswith(".svg"):
        pad = max(bw, bh) * 0.06
        vb = f"{minx - pad:.3f} {-(maxy + pad):.3f} {bw + 2 * pad:.3f} {bh + 2 * pad:.3f}"
        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vb}" width="1200" height="{int(1200 * (bh + 2 * pad) / (bw + 2 * pad))}">',
            '<rect x="-10000" y="-10000" width="20000" height="20000" fill="#121824"/>',
        ]
        for poly in outline_polys:
            pts = " ".join(f"{x:.3f},{-y:.3f}" for x, y in poly.exterior.coords)
            parts.append(f'<polygon points="{pts}" fill="#1b2638" stroke="#f0c24b" stroke-width="{max(bw, bh) * 0.004:.3f}"/>')
        for lname in sorted(copper_islands.keys(), key=_layer_sort_key, reverse=True):
            col = layer_hex.get(lname, "#aaaaaa")
            for poly in copper_islands[lname]:
                pts = " ".join(f"{x:.3f},{-y:.3f}" for x, y in poly.exterior.coords)
                parts.append(f'<polygon points="{pts}" fill="{col}" fill-opacity="0.45" stroke="none"/>')
        for d in drills:
            col = "#ffffff" if d.plated else "#999999"
            parts.append(f'<circle cx="{d.x:.3f}" cy="{-d.y:.3f}" r="{d.diameter_mm / 2.0:.3f}" fill="{col}" fill-opacity="0.85"/>')
        r_mark = max(bw, bh) * 0.025
        for hs in hotspots:
            col = "#ff3b5c" if hs.get("fail") else "#ffe066"
            parts.append(
                f'<circle cx="{hs["x_mm"]:.3f}" cy="{-hs["y_mm"]:.3f}" r="{r_mark:.3f}" fill="none" stroke="{col}" stroke-width="{r_mark * 0.25:.3f}"/>'
            )
        parts.append("</svg>")
        with open(out_path, "w", encoding="utf-8") as f:
            f.write("\n".join(parts))
        return

    from PIL import Image, ImageDraw

    width = 1400
    pad_px = 60
    scale = (width - 2 * pad_px) / bw
    height = max(500, int(round(bh * scale)) + 2 * pad_px + 60)
    if height > 1800:
        scale = (1800 - 2 * pad_px - 60) / bh
        width = max(600, int(round(bw * scale)) + 2 * pad_px)
        height = 1800

    base = Image.new("RGBA", (width, height), (18, 24, 36, 255))

    def _to_px(x: float, y: float) -> tuple[float, float]:
        return (pad_px + (x - minx) * scale, pad_px + 40 + (maxy - y) * scale)

    if outline_polys:
        ov = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        d_ov = ImageDraw.Draw(ov)
        for poly in outline_polys:
            d_ov.polygon([_to_px(x, y) for x, y in poly.exterior.coords], fill=(28, 38, 56, 255), outline=(240, 194, 75, 255))
            for hole in poly.interiors:
                d_ov.polygon([_to_px(x, y) for x, y in hole.coords], fill=(18, 24, 36, 255), outline=(240, 194, 75, 255))
        base = Image.alpha_composite(base, ov)

    layer_rgba = {
        "F_Cu": (217, 78, 78, 125),
        "B_Cu": (58, 120, 201, 125),
        "In1_Cu": (60, 163, 116, 105),
        "In2_Cu": (217, 154, 56, 105),
        "In3_Cu": (155, 89, 182, 105),
        "In4_Cu": (26, 188, 156, 105),
    }
    for lname in sorted(copper_islands.keys(), key=_layer_sort_key, reverse=True):
        ov = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        d_ov = ImageDraw.Draw(ov)
        fill = layer_rgba.get(lname, (180, 180, 180, 110))
        for poly in copper_islands[lname]:
            d_ov.polygon([_to_px(x, y) for x, y in poly.exterior.coords], fill=fill)
            for hole in poly.interiors:
                d_ov.polygon([_to_px(x, y) for x, y in hole.coords], fill=(28, 38, 56, 180))
        base = Image.alpha_composite(base, ov)

    draw = ImageDraw.Draw(base)
    for d in drills:
        px, py = _to_px(d.x, d.y)
        r = max(1.5, (d.diameter_mm / 2.0) * scale)
        col = (245, 248, 255, 230) if d.plated else (140, 148, 162, 230)
        if d.is_slot and d.x2 is not None and d.y2 is not None:
            px2, py2 = _to_px(d.x2, d.y2)
            draw.line([(px, py), (px2, py2)], fill=col, width=max(2, int(round(2 * r))))
        else:
            draw.ellipse([px - r, py - r, px + r, py + r], fill=col)

    for hs in hotspots:
        px, py = _to_px(hs["x_mm"], hs["y_mm"])
        col = (255, 65, 95, 255) if hs.get("fail") else (255, 224, 102, 255)
        rr = 16
        draw.ellipse([px - rr, py - rr, px + rr, py + rr], outline=col, width=3)
        draw.line([(px - rr - 6, py), (px + rr + 6, py)], fill=col, width=2)
        draw.line([(px, py - rr - 6), (px, py + rr + 6)], fill=col, width=2)
        draw.text((px + rr + 6, py - 8), hs.get("label", ""), fill=col)

    draw.text((20, 14), f"PCB GERBER CHECK - {bw:.2f} x {bh:.2f} mm | Copper: {', '.join(sorted(copper_islands, key=_layer_sort_key))}", fill=(242, 193, 78, 255))
    base.convert("RGB").save(out_path)


def _below(value: float, threshold: float) -> bool:
    return value < threshold - COMPARE_TOL_MM


def check_gerbers(
    path: str,
    *,
    min_clearance_mm: float = 0.127,
    min_edge_clearance_mm: float = 0.25,
    min_via_annular_mm: float = 0.10,
    min_pth_annular_mm: float = 0.13,
    via_max_drill_mm: float = 0.45,
    min_npth_clearance_mm: float = 0.20,
    min_drill_mm: float = 0.15,
    netlist_path: str | None = None,
    drill_format: tuple[int, int, str | None] | None = None,
    check_paste_coverage: bool = True,
    render_path: str | None = None,
) -> dict[str, Any]:
    """Verify a Gerber zip or directory. Every file, command, and check that could not be completed is a FAIL gate."""
    raw_files = _load_bundle(path)

    inventory: dict[str, list[str]] = {"copper": [], "mask": [], "paste": [], "silk": [], "outline": [], "drill": [], "ignored": []}
    unclassified: list[dict[str, str]] = []
    duplicates: list[dict[str, Any]] = []
    file_problems: list[dict[str, str]] = []
    unsupported: list[dict[str, Any]] = []
    unsupported_total = 0
    copper_geoms: dict[str, BaseGeometry] = {}
    paste_geoms: dict[str, BaseGeometry] = {}
    outline_geom: BaseGeometry | None = None
    outline_problem: str | None = None
    drills: list[DrillHit] = []
    layer_files: dict[str, str] = {}

    for fname, content in raw_files:
        base = os.path.basename(fname)
        info = classify_file(fname, content)
        cat, layer = info["category"], info["layer"]
        if cat == "ignored":
            inventory["ignored"].append(base)
            continue
        if cat is None:
            unclassified.append({"file": base, "reason": info["reason"]})
            continue
        if info["problem"]:
            file_problems.append({"file": base, "reason": info["problem"]})
        if cat != "drill":
            if layer in layer_files:
                duplicates.append({"layer": layer, "files": [layer_files[layer], base]})
                continue
            layer_files[layer] = base
        inventory[cat].append(base)

        parsed: dict[str, Any] | None = None
        if cat == "drill":
            parsed = parse_excellon(content, plated=(layer == "PTH"), source_file=base, drill_format=drill_format)
            drills.extend(parsed["hits"])
        elif cat == "copper":
            parsed = parse_gerber(content)
            copper_geoms[layer] = parsed["geom"]
        elif cat == "paste":
            parsed = parse_gerber(content)
            paste_geoms[layer] = parsed["geom"]
        elif cat == "outline":
            parsed = parse_gerber(content, collect_centerlines=True)
            outline_geom, outline_problem = reconstruct_outline(parsed)
        if parsed is not None:
            unsupported_total += parsed["unsupported_count"]
            for u in parsed["unsupported"]:
                if len(unsupported) < MAX_REPORTED_ISSUES:
                    unsupported.append({"file": base, **u})

    copper_layers = sorted(copper_geoms.keys(), key=_layer_sort_key)
    copper_islands: dict[str, list[Polygon]] = {ln: _extract_polygons(copper_geoms[ln]) for ln in copper_layers}

    node_id: dict[tuple[str, int], int] = {}
    node_at: list[tuple[str, int]] = []
    for ln in copper_layers:
        for idx in range(len(copper_islands[ln])):
            node_id[(ln, idx)] = len(node_at)
            node_at.append((ln, idx))
    total_nodes = len(node_at)
    dsu = _DSU(total_nodes)
    trees: dict[str, STRtree] = {ln: STRtree(copper_islands[ln]) for ln in copper_layers if copper_islands[ln]}

    # Plated hits join the copper they touch on every layer; measure the ring left around each one.
    pth_drills = [d for d in drills if d.plated]
    npth_drills = [d for d in drills if not d.plated]
    is_via = [d.function == "ViaDrill" or (not d.is_slot and d.diameter_mm <= via_max_drill_mm + 1e-9) for d in pth_drills]
    ring_min: dict[str, dict[str, Any] | None] = {"via": None, "pth": None}
    breakouts: list[dict[str, Any]] = []
    unpadded: list[dict[str, Any]] = []
    hit_nodes: list[list[int]] = []

    for d, via in zip(pth_drills, is_via):
        hgeom = d.geometry()
        hquery = hgeom.buffer(1e-4)
        touched: list[int] = []
        for ln in copper_layers:
            tree = trees.get(ln)
            if tree is None:
                continue
            containing = set(tree.query(hgeom, predicate="within").tolist())
            for idx in tree.query(hquery, predicate="intersects").tolist():
                isl = copper_islands[ln][idx]
                touched.append(node_id[(ln, idx)])
                if idx in containing:
                    ring = float(hgeom.boundary.distance(isl.boundary))
                else:
                    # Copper inside the drilled cylinder does not matter; copper must surround it.
                    ring = float(hgeom.boundary.distance(isl.union(hgeom).boundary))
                loc = {"layer": ln, "x_mm": round(d.x, 4), "y_mm": round(d.y, 4), "drill_mm": round(d.diameter_mm, 4), "is_slot": d.is_slot}
                if ring <= COMPARE_TOL_MM:
                    ring = 0.0
                    breakouts.append({**loc, "copper_overlap_pct": round(100.0 * hgeom.intersection(isl).area / max(1e-9, hgeom.area), 1)})
                key = "via" if via else "pth"
                if ring_min[key] is None or ring < ring_min[key]["annular_mm"]:
                    ring_min[key] = {**loc, "annular_mm": round(ring, 4)}
        if not touched:
            unpadded.append({"x_mm": round(d.x, 4), "y_mm": round(d.y, 4), "drill_mm": round(d.diameter_mm, 4), "file": d.source_file})
        for other in touched[1:]:
            dsu.union(touched[0], other)
        hit_nodes.append(touched)

    group_of = [dsu.find(i) for i in range(total_nodes)]
    connected_group_count = len(set(group_of))

    # A plated barrel must also clear copper it is not connected to (layers where the via has no pad).
    barrel_min: dict[str, Any] | None = None
    barrel_violations: list[dict[str, Any]] = []
    barrel_reach = max(min_clearance_mm, 0.5)
    for d, touched in zip(pth_drills, hit_nodes):
        hgeom = d.geometry()
        own = {dsu.find(n) for n in touched}
        for ln in copper_layers:
            tree = trees.get(ln)
            if tree is None:
                continue
            for idx in tree.query(hgeom, predicate="dwithin", distance=barrel_reach).tolist():
                if group_of[node_id[(ln, idx)]] in own:
                    continue
                dist = float(hgeom.distance(copper_islands[ln][idx]))
                rec = {"layer": ln, "x_mm": round(d.x, 4), "y_mm": round(d.y, 4), "drill_mm": round(d.diameter_mm, 4), "clearance_mm": round(dist, 4)}
                if barrel_min is None or dist < barrel_min["clearance_mm"]:
                    barrel_min = rec
                if _below(dist, min_clearance_mm):
                    barrel_violations.append(rec)

    # Minimum copper-to-copper clearance between different connected copper groups, per layer.
    layer_clearances: dict[str, dict[str, Any]] = {}
    all_violations: list[dict[str, Any]] = []
    hotspots: list[dict[str, Any]] = []
    global_min_inter_group_mm: float | None = None
    global_min_any_mm: float | None = None
    search_rad = max(min_clearance_mm * 3.0, 0.5)

    for ln in copper_layers:
        islands = copper_islands[ln]
        n_isl = len(islands)
        if n_isl < 2:
            layer_clearances[ln] = {
                "island_count": n_isl,
                "min_inter_group_mm": None,
                "min_inter_group_mil": None,
                "min_any_island_mm": None,
                "min_any_island_mil": None,
                "tightest_point_mm": None,
                "violation_count": 0,
                "violations": [],
            }
            continue

        tree = trees[ln]
        best_inter: tuple[float, int, int] | None = None
        best_any: tuple[float, int, int] | None = None
        violations: list[dict[str, Any]] = []

        pair_indices = tree.query(islands, predicate="dwithin", distance=search_rad)
        seen_pairs: set[tuple[int, int]] = set()
        for a, b in zip(pair_indices[0].tolist(), pair_indices[1].tolist()):
            if a < b:
                seen_pairs.add((a, b))
        if not seen_pairs:
            nn_idx, _ = tree.query_nearest(islands, exclusive=True, return_distance=True)
            for a, b in zip(nn_idx[0].tolist(), nn_idx[1].tolist()):
                lo, hi = (a, b) if a < b else (b, a)
                if lo != hi:
                    seen_pairs.add((lo, hi))

        for a, b in sorted(seen_pairs):
            dist = float(islands[a].distance(islands[b]))
            same_group = group_of[node_id[(ln, a)]] == group_of[node_id[(ln, b)]]
            if best_any is None or dist < best_any[0]:
                best_any = (dist, a, b)
            if not same_group and (best_inter is None or dist < best_inter[0]):
                best_inter = (dist, a, b)
            if _below(dist, min_clearance_mm):
                p1, p2 = nearest_points(islands[a], islands[b])
                vrec = {
                    "layer": ln,
                    "clearance_mm": round(dist, 4),
                    "clearance_mil": round(dist * MIL_PER_MM, 2),
                    "same_group": same_group,
                    "x_mm": round(0.5 * (p1.x + p2.x), 4),
                    "y_mm": round(0.5 * (p1.y + p2.y), 4),
                    "p1_mm": [round(p1.x, 4), round(p1.y, 4)],
                    "p2_mm": [round(p2.x, 4), round(p2.y, 4)],
                }
                violations.append(vrec)
                if not same_group:
                    all_violations.append(vrec)

        best_inter_mm: float | None = None
        tight_pt: dict[str, Any] | None = None
        pair_geoms: tuple[BaseGeometry, BaseGeometry] | None = None
        if best_inter is not None:
            best_inter_mm = best_inter[0]
            pair_geoms = (islands[best_inter[1]], islands[best_inter[2]])
        else:
            # Every close pair shared a group: fall back to the nearest pair of different groups on this layer.
            by_group: dict[int, list[Polygon]] = {}
            for idx, isl in enumerate(islands):
                by_group.setdefault(group_of[node_id[(ln, idx)]], []).append(isl)
            if len(by_group) >= 2:
                group_geoms = [unary_union(v) for v in by_group.values()]
                gtree = STRtree(group_geoms)
                nn_idx, nn_d = gtree.query_nearest(group_geoms, exclusive=True, return_distance=True)
                if len(nn_d) > 0:
                    kmin = int(min(range(len(nn_d)), key=lambda i: nn_d[i]))
                    pair_geoms = (group_geoms[int(nn_idx[0][kmin])], group_geoms[int(nn_idx[1][kmin])])
                    best_inter_mm = float(pair_geoms[0].distance(pair_geoms[1]))
        if pair_geoms is not None and best_inter_mm is not None:
            p1, p2 = nearest_points(*pair_geoms)
            tight_pt = {
                "x_mm": round(0.5 * (p1.x + p2.x), 4),
                "y_mm": round(0.5 * (p1.y + p2.y), 4),
                "p1_mm": [round(p1.x, 4), round(p1.y, 4)],
                "p2_mm": [round(p2.x, 4), round(p2.y, 4)],
            }
            failing = _below(best_inter_mm, min_clearance_mm)
            if failing and not any(not v["same_group"] for v in violations):
                vrec = {"layer": ln, "clearance_mm": round(best_inter_mm, 4), "clearance_mil": round(best_inter_mm * MIL_PER_MM, 2), "same_group": False, **tight_pt}
                violations.append(vrec)
                all_violations.append(vrec)
            if global_min_inter_group_mm is None or best_inter_mm < global_min_inter_group_mm:
                global_min_inter_group_mm = best_inter_mm
            hotspots.append(
                {
                    "x_mm": tight_pt["x_mm"],
                    "y_mm": tight_pt["y_mm"],
                    "fail": failing,
                    "label": f"{ln}: {best_inter_mm:.3f}mm ({best_inter_mm * MIL_PER_MM:.1f}mil)",
                }
            )

        best_any_mm = best_any[0] if best_any is not None else best_inter_mm
        if best_any_mm is not None and (global_min_any_mm is None or best_any_mm < global_min_any_mm):
            global_min_any_mm = best_any_mm
        violations.sort(key=lambda v: v["clearance_mm"])
        layer_clearances[ln] = {
            "island_count": n_isl,
            "min_inter_group_mm": round(best_inter_mm, 4) if best_inter_mm is not None else None,
            "min_inter_group_mil": round(best_inter_mm * MIL_PER_MM, 2) if best_inter_mm is not None else None,
            "min_any_island_mm": round(best_any_mm, 4) if best_any_mm is not None else None,
            "min_any_island_mil": round(best_any_mm * MIL_PER_MM, 2) if best_any_mm is not None else None,
            "tightest_point_mm": tight_pt,
            "violation_count": len([v for v in violations if not v["same_group"]]),
            "violations": violations[:MAX_LISTED],
        }

    # NPTH holes must stay clear of all copper.
    npth_min: dict[str, Any] | None = None
    npth_violations: list[dict[str, Any]] = []
    for d in npth_drills:
        hgeom = d.geometry()
        for ln in copper_layers:
            tree = trees.get(ln)
            if tree is None:
                continue
            cands = tree.query(hgeom, predicate="dwithin", distance=max(min_npth_clearance_mm * 2.0, 1.0)).tolist()
            if not cands:
                cands = [int(tree.nearest(hgeom))]
            for idx in cands:
                isl = copper_islands[ln][idx]
                dist = float(hgeom.distance(isl))
                _, cu_pt = nearest_points(hgeom, isl)
                rec = {
                    "layer": ln,
                    "x_mm": round(d.x, 4),
                    "y_mm": round(d.y, 4),
                    "drill_mm": round(d.diameter_mm, 4),
                    "clearance_mm": round(dist, 4),
                    "copper_point_mm": [round(cu_pt.x, 4), round(cu_pt.y, 4)],
                }
                if npth_min is None or dist < npth_min["clearance_mm"]:
                    npth_min = rec
                if _below(dist, min_npth_clearance_mm):
                    npth_violations.append(rec)
    npth_violations.sort(key=lambda v: v["clearance_mm"])

    # Board outline: size, copper and drills inside it, pull-back from the edge.
    board_info: dict[str, Any] = {"detected": outline_geom is not None}
    edge_min: dict[str, Any] | None = None
    edge_violations: list[dict[str, Any]] = []
    copper_outside: list[dict[str, Any]] = []
    drills_outside: list[dict[str, Any]] = []
    min_edge_drill_mm: float | None = None
    if outline_geom is not None:
        minx, miny, maxx, maxy = outline_geom.bounds
        board_info.update(
            {
                "width_mm": round(maxx - minx, 3),
                "height_mm": round(maxy - miny, 3),
                "area_mm2": round(outline_geom.area, 2),
                "bounds_mm": [round(minx, 3), round(miny, 3), round(maxx, 3), round(maxy, 3)],
                "cutouts": sum(len(p.interiors) for p in _polygons(outline_geom)),
            }
        )
        edge_bnd = outline_geom.boundary
        inside = outline_geom.buffer(COMPARE_TOL_MM)
        for ln in copper_layers:
            for isl in copper_islands[ln]:
                d_edge = float(isl.distance(edge_bnd))
                if not inside.covers(isl):
                    stray = isl.difference(outline_geom)
                    if stray.area > 1e-6:
                        pt = stray.representative_point()
                        copper_outside.append({"layer": ln, "x_mm": round(pt.x, 4), "y_mm": round(pt.y, 4), "area_outside_mm2": round(stray.area, 4)})
                if edge_min is None or d_edge < edge_min["clearance_mm"] or _below(d_edge, min_edge_clearance_mm):
                    p1, _ = nearest_points(isl, edge_bnd)
                    rec = {"layer": ln, "x_mm": round(p1.x, 4), "y_mm": round(p1.y, 4), "clearance_mm": round(d_edge, 4)}
                    if edge_min is None or d_edge < edge_min["clearance_mm"]:
                        edge_min = rec
                    if _below(d_edge, min_edge_clearance_mm):
                        edge_violations.append(rec)
        for d in drills:
            if not outline_geom.covers(Point(d.x, d.y)):
                drills_outside.append({"x_mm": round(d.x, 4), "y_mm": round(d.y, 4), "drill_mm": round(d.diameter_mm, 4), "plated": d.plated, "file": d.source_file})
            d_edge = float(d.geometry().distance(edge_bnd))
            if min_edge_drill_mm is None or d_edge < min_edge_drill_mm:
                min_edge_drill_mm = d_edge
        edge_violations.sort(key=lambda v: v["clearance_mm"])

    # Paste must sit on copper.
    paste_report: dict[str, Any] = {}
    paste_outside_total = 0
    for paste_name, cu_name in (("F_Paste", "F_Cu"), ("B_Paste", "B_Cu")):
        if paste_name not in paste_geoms:
            continue
        p_polys = _extract_polygons(paste_geoms[paste_name])
        cu_tree = trees.get(cu_name)
        outside: list[dict[str, Any]] = []
        for pp in p_polys:
            ov = 0.0
            if cu_tree is not None:
                hits_idx = cu_tree.query(pp, predicate="intersects").tolist()
                ov = sum(pp.intersection(copper_islands[cu_name][i]).area for i in hits_idx) / max(1e-9, pp.area)
            if ov < 0.85:
                c = pp.centroid
                outside.append({"layer": paste_name, "x_mm": round(c.x, 4), "y_mm": round(c.y, 4), "copper_overlap_pct": round(ov * 100.0, 1)})
        paste_outside_total += len(outside)
        paste_report[paste_name] = {"aperture_count": len(p_polys), "outside_copper_count": len(outside), "outside_samples": outside[:MAX_LISTED]}

    # Netlist comparison (shorts, opens, pads without copper or paste).
    netlist_report: dict[str, Any] | None = None
    netlist_error: str | None = None
    if netlist_path:
        try:
            netlist = load_netlist(netlist_path)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            netlist_error = f"{type(exc).__name__}: {exc}"
        else:
            group_summary: dict[int, dict[str, Any]] = {}
            for nid, (ln, idx) in enumerate(node_at):
                isl = copper_islands[ln][idx]
                entry = group_summary.setdefault(group_of[nid], {"area_mm2": 0.0, "islands": 0})
                entry["area_mm2"] += isl.area
                entry["islands"] += 1
                if "layer" not in entry:
                    pt = isl.representative_point()
                    entry.update({"layer": ln, "x_mm": round(pt.x, 4), "y_mm": round(pt.y, 4)})
            for entry in group_summary.values():
                entry["area_mm2"] = round(entry["area_mm2"], 4)

            def _groups_at(layer: str, geom: BaseGeometry) -> set[int]:
                tree = trees.get(layer)
                if tree is None:
                    return set()
                return {group_of[node_id[(layer, i)]] for i in tree.query(geom, predicate="intersects").tolist()}

            netlist_report = compare_netlist(
                netlist,
                copper_layers=copper_layers,
                groups_at=_groups_at,
                group_summary=group_summary,
                paste_geoms=paste_geoms,
                check_paste=check_paste_coverage,
            )

    # Gates. Anything unread, unplaced, or unmeasured is a FAIL; WARN is reserved for checks that were not run.
    gates: dict[str, dict[str, Any]] = {}

    def gate(name: str, status: str, detail: str, items: list[str] | None = None, **extra: Any) -> None:
        gates[name] = {"status": status, "detail": detail, **extra}
        if items:
            gates[name]["items"] = items[:MAX_LISTED]

    file_items = (
        [f"{u['file']}: {u['reason']}" for u in unclassified]
        + [f"{d['files'][1]}: second file for layer {d['layer']} (first was {d['files'][0]})" for d in duplicates]
        + [f"{p['file']}: {p['reason']}" for p in file_problems]
    )
    gate(
        "files",
        "FAIL" if file_items else "PASS",
        f"{len(unclassified)} unplaced, {len(duplicates)} duplicate-layer, {len(file_problems)} self-contradicting file(s)"
        if file_items
        else f"{sum(len(v) for k, v in inventory.items() if k != 'ignored')} layer file(s) placed, {len(inventory['ignored'])} non-fab file(s) ignored",
        file_items,
    )
    gate(
        "parse",
        "FAIL" if unsupported_total else "PASS",
        f"{unsupported_total} construct(s) not understood" if unsupported_total else "every command in the parsed layers was understood",
        [f"{u['file']}:{u['line']}: {u['command']} — {u['reason']}" for u in unsupported],
    )
    gate(
        "copper_layers",
        "PASS" if copper_layers else "FAIL",
        ", ".join(copper_layers) if copper_layers else "no copper layer was recognised",
    )
    if outline_geom is None:
        gate("outline", "FAIL", outline_problem or "no board outline file was recognised")
    else:
        size = f"{board_info['width_mm']:.2f} x {board_info['height_mm']:.2f} mm, {board_info['cutouts']} cut-out(s)"
        gate("outline", "FAIL" if outline_problem else "PASS", f"{size}; {outline_problem}" if outline_problem else size)

    if copper_layers:
        if outline_geom is not None:
            gate(
                "copper_inside_outline",
                "FAIL" if copper_outside else "PASS",
                f"{len(copper_outside)} copper island(s) reach outside the board" if copper_outside else "all copper lies inside the board outline",
                [f"{c['layer']} ({c['x_mm']}, {c['y_mm']}): {c['area_outside_mm2']} mm2 outside" for c in copper_outside],
            )
        if global_min_inter_group_mm is None:
            gate("copper_clearance", "PASS", "one connected copper group per layer at most; no clearance to measure", threshold_mm=min_clearance_mm)
        else:
            gate(
                "copper_clearance",
                "FAIL" if all_violations else "PASS",
                f"min {global_min_inter_group_mm:.4f} mm ({global_min_inter_group_mm * MIL_PER_MM:.2f} mil) between copper groups, {len(all_violations)} violation(s)",
                [f"{v['layer']} ({v['x_mm']}, {v['y_mm']}): {v['clearance_mm']} mm" for v in sorted(all_violations, key=lambda v: v["clearance_mm"])],
                value_mm=round(global_min_inter_group_mm, 4),
                threshold_mm=min_clearance_mm,
            )

    if len(copper_layers) >= 2:
        gate(
            "plated_drills",
            "PASS" if pth_drills else "FAIL",
            f"{len(pth_drills)} plated hit(s) across {len(inventory['drill'])} drill file(s)"
            if pth_drills
            else f"{len(copper_layers)} copper layers but no plated drill hit: nothing connects them (drill file missing or unread?)",
        )
    min_d_mm = min((d.diameter_mm for d in drills), default=None)
    if drills:
        gate(
            "min_drill_diameter",
            "FAIL" if _below(min_d_mm, min_drill_mm) else "PASS",
            f"min drill {min_d_mm:.3f} mm across {len(drills)} hit(s) ({len(pth_drills)} PTH, {len(npth_drills)} NPTH)",
            value_mm=round(min_d_mm, 4),
            threshold_mm=min_drill_mm,
        )
        if outline_geom is not None:
            gate(
                "drills_inside_outline",
                "FAIL" if drills_outside else "PASS",
                f"{len(drills_outside)} drill hit(s) centred off the board" if drills_outside else "every drill hit is on the board",
                [f"({d['x_mm']}, {d['y_mm']}) {d['drill_mm']} mm in {d['file']}" for d in drills_outside],
            )
    if pth_drills:
        gate(
            "unpadded_pth",
            "FAIL" if unpadded else "PASS",
            f"{len(unpadded)} plated hit(s) touch no copper on any layer" if unpadded else "every plated hit lands on copper",
            [f"({u['x_mm']}, {u['y_mm']}) {u['drill_mm']} mm in {u['file']}" for u in unpadded],
        )
        gate(
            "drill_breakout",
            "FAIL" if breakouts else "PASS",
            f"{len(breakouts)} plated hit(s) cut through the edge of copper" if breakouts else "no plated hit breaks out of its copper",
            [f"{b['layer']} ({b['x_mm']}, {b['y_mm']}) {b['drill_mm']} mm drill, {b['copper_overlap_pct']}% on copper" for b in breakouts],
        )
        for key, name, threshold, label in (
            ("via", "via_annular_ring", min_via_annular_mm, f"vias (plated, <= {via_max_drill_mm:g} mm drill or tagged ViaDrill)"),
            ("pth", "pth_annular_ring", min_pth_annular_mm, "component holes and slots"),
        ):
            worst = ring_min[key]
            if worst is None:
                continue
            gate(
                name,
                "FAIL" if _below(worst["annular_mm"], threshold) else "PASS",
                f"min ring {worst['annular_mm']:.4f} mm on {label}, at {worst['layer']} ({worst['x_mm']}, {worst['y_mm']})",
                value_mm=worst["annular_mm"],
                threshold_mm=threshold,
            )
        if copper_layers:
            gate(
                "pth_barrel_clearance",
                "FAIL" if barrel_violations else "PASS",
                (
                    f"min {barrel_min['clearance_mm']:.4f} mm from a plated barrel to unconnected copper, at {barrel_min['layer']} ({barrel_min['x_mm']}, {barrel_min['y_mm']})"
                    if barrel_min
                    else f"no unconnected copper within {barrel_reach:g} mm of any plated barrel"
                ),
                [f"{v['layer']} ({v['x_mm']}, {v['y_mm']}): {v['clearance_mm']} mm" for v in sorted(barrel_violations, key=lambda v: v["clearance_mm"])],
                value_mm=barrel_min["clearance_mm"] if barrel_min else None,
                threshold_mm=min_clearance_mm,
            )
    if npth_drills and npth_min is not None:
        gate(
            "npth_clearance",
            "FAIL" if npth_violations else "PASS",
            f"min NPTH-to-copper {npth_min['clearance_mm']:.4f} mm, hole ({npth_min['x_mm']}, {npth_min['y_mm']}) on {npth_min['layer']}; {len(npth_violations)} hole/layer pair(s) below threshold",
            [f"{v['layer']} hole ({v['x_mm']}, {v['y_mm']}) {v['drill_mm']} mm: {v['clearance_mm']} mm to copper at ({v['copper_point_mm'][0]}, {v['copper_point_mm'][1]})" for v in npth_violations],
            value_mm=npth_min["clearance_mm"],
            threshold_mm=min_npth_clearance_mm,
        )
    if edge_min is not None:
        gate(
            "edge_clearance",
            "FAIL" if edge_violations else "PASS",
            f"min edge-to-copper {edge_min['clearance_mm']:.4f} mm at {edge_min['layer']} ({edge_min['x_mm']}, {edge_min['y_mm']}); {len(edge_violations)} island(s) below threshold",
            [f"{v['layer']} ({v['x_mm']}, {v['y_mm']}): {v['clearance_mm']} mm" for v in edge_violations],
            value_mm=edge_min["clearance_mm"],
            threshold_mm=min_edge_clearance_mm,
        )
    if paste_report:
        samples = [s for rep in paste_report.values() for s in rep["outside_samples"]]
        gate(
            "paste_to_pad",
            "FAIL" if paste_outside_total else "PASS",
            f"{paste_outside_total} paste aperture(s) less than 85% on copper" if paste_outside_total else "every paste aperture lands on copper",
            [f"{s['layer']} ({s['x_mm']}, {s['y_mm']}): {s['copper_overlap_pct']}% on copper" for s in samples],
        )

    if netlist_error is not None:
        gate("netlist", "FAIL", f"netlist could not be read: {netlist_error}")
    elif netlist_report is None:
        gate("netlist", "WARN", "shorts, opens, and pads without paste were NOT CHECKED — pass --netlist <board>.circuit.json")
    else:
        nr = netlist_report
        bad = len(nr["shorts"]) + len(nr["opens"]) + len(nr["pads_without_copper"]) + len(nr["pads_on_unknown_layer"]) + len(nr["pads_straddling_groups"])
        items: list[str] = []
        for s in nr["shorts"]:
            sides = " <-> ".join(f"{n['net']} ({n['pads'][0]['pad']} at {n['pads'][0]['x_mm']}, {n['pads'][0]['y_mm']})" for n in s["nets"])
            items.append(f"SHORT {sides}")
        for o in nr["opens"]:
            sides = " | ".join(f"{p['pads'][0]['pad']} at ({p['pads'][0]['x_mm']}, {p['pads'][0]['y_mm']}) +{p['pad_count'] - 1}" for p in o["pieces"])
            items.append(f"OPEN {o['net']}: {len(o['pieces'])} separate copper pieces: {sides}")
        items += [f"NO COPPER under {p['pad']} at ({p['x_mm']}, {p['y_mm']})" for p in nr["pads_without_copper"]]
        items += [f"UNKNOWN LAYER {p.get('layer')} for {p['pad']}" for p in nr["pads_on_unknown_layer"]]
        items += [f"PAD SPANS {p['copper_groups']} copper groups: {p['pad']} at ({p['x_mm']}, {p['y_mm']})" for p in nr["pads_straddling_groups"]]
        extra = ""
        if nr["joined_only_inside_component"]:
            extra += f"; {sum(j['pad_count'] for j in nr['joined_only_inside_component'])} pad(s) joined to their net only inside a component"
        if nr["floating_copper_groups"]:
            extra += f"; {nr['floating_copper_groups']} copper group(s) with no pad"
        gate(
            "netlist",
            "FAIL" if bad else "PASS",
            f"{nr['pads']} pads on {nr['nets']} nets (+{nr['single_pad_nets']} single-pad, {nr['unported_pads']} unported): "
            f"{len(nr['shorts'])} short(s), {len(nr['opens'])} open(s), {len(nr['pads_without_copper'])} pad(s) without copper{extra}",
            items,
        )
        if not check_paste_coverage:
            gate("paste_coverage", "WARN", "SMD pads without paste were NOT CHECKED (--skip-paste-coverage)")
        else:
            gate(
                "paste_coverage",
                "FAIL" if nr["paste_missing"] else "PASS",
                f"{len(nr['paste_missing'])} of {nr['paste_checked_pads']} SMD component pad(s) have no paste" if nr["paste_missing"] else f"all {nr['paste_checked_pads']} SMD component pads carry paste",
                [f"{p['pad']} at ({p['x_mm']}, {p['y_mm']}) on {p.get('layer')}: {p['paste_cover_pct']}% covered" for p in nr["paste_missing"]],
            )

    statuses = {g["status"] for g in gates.values()}
    overall = "FAIL" if "FAIL" in statuses else ("WARN" if "WARN" in statuses else "PASS")

    if render_path:
        marks = list(hotspots)
        marks += [{"x_mm": v["x_mm"], "y_mm": v["y_mm"], "fail": True, "label": f"NPTH {v['clearance_mm']}mm"} for v in npth_violations[:MAX_LISTED]]
        marks += [{"x_mm": v["x_mm"], "y_mm": v["y_mm"], "fail": True, "label": f"edge {v['clearance_mm']}mm"} for v in edge_violations[:MAX_LISTED]]
        _render_overview(render_path, outline_geom, copper_islands, drills, marks)

    return {
        "input": os.path.abspath(path),
        "overall_status": overall,
        "shorts_opens_checked": netlist_report is not None,
        "board": board_info,
        "layers": inventory,
        "unclassified_files": unclassified,
        "duplicate_layers": duplicates,
        "file_problems": file_problems,
        "unsupported": unsupported,
        "unsupported_total": unsupported_total,
        "copper_layers": copper_layers,
        "connected_copper_groups": connected_group_count,
        "total_copper_islands": total_nodes,
        "drills": {
            "total": len(drills),
            "pth": len(pth_drills),
            "npth": len(npth_drills),
            "vias": sum(1 for v in is_via if v),
            "component_holes": sum(1 for v in is_via if not v),
            "slots": sum(1 for d in drills if d.is_slot),
            "min_diameter_mm": round(min_d_mm, 4) if min_d_mm is not None else None,
            "unpadded_pth": unpadded[:MAX_LISTED],
            "unpadded_pth_count": len(unpadded),
            "breakouts": breakouts[:MAX_LISTED],
            "breakout_count": len(breakouts),
            "min_via_annular": ring_min["via"],
            "min_pth_annular": ring_min["pth"],
            "min_pth_barrel_clearance": barrel_min,
            "pth_barrel_violations": barrel_violations[:MAX_LISTED],
            "min_npth_copper_clearance": npth_min,
            "npth_violations": npth_violations[:MAX_LISTED],
            "outside_outline": drills_outside[:MAX_LISTED],
            "min_drill_edge_clearance_mm": round(min_edge_drill_mm, 4) if min_edge_drill_mm is not None else None,
        },
        "clearances": {
            "min_inter_group_mm": round(global_min_inter_group_mm, 4) if global_min_inter_group_mm is not None else None,
            "min_inter_group_mil": round(global_min_inter_group_mm * MIL_PER_MM, 2) if global_min_inter_group_mm is not None else None,
            "min_any_island_mm": round(global_min_any_mm, 4) if global_min_any_mm is not None else None,
            "min_edge_copper": edge_min,
            "edge_violations": edge_violations[:MAX_LISTED],
            "copper_outside_outline": copper_outside[:MAX_LISTED],
            "per_layer": layer_clearances,
        },
        "paste": paste_report,
        "netlist": netlist_report,
        "gates": gates,
        "not_checked": NOT_CHECKED + ([] if netlist_report is not None else ["shorts and opens (no --netlist)", "SMD pads without paste (no --netlist)"]),
        "thresholds_mm": {
            "min_clearance": min_clearance_mm,
            "min_edge_clearance": min_edge_clearance_mm,
            "min_via_annular": min_via_annular_mm,
            "min_pth_annular": min_pth_annular_mm,
            "via_max_drill": via_max_drill_mm,
            "min_npth_clearance": min_npth_clearance_mm,
            "min_drill": min_drill_mm,
        },
        "tolerances_mm": {"curve_chord": CHORD_TOL_MM, "threshold_compare": COMPARE_TOL_MM},
        "render_path": os.path.abspath(render_path) if render_path else None,
    }


def format_text(rep: dict[str, Any]) -> str:
    b = rep["board"]
    dim = f"{b['width_mm']:.2f} x {b['height_mm']:.2f} mm" if b.get("detected") else "outline not found"
    dr = rep["drills"]
    lines = [
        f"=== PCB GERBER CHECK: {rep['overall_status']} ({os.path.basename(rep['input'])}) ===",
        f"  Board: {dim}  |  Copper layers: {', '.join(rep['copper_layers']) or 'none'}  |  "
        f"Connected copper groups: {rep['connected_copper_groups']} ({rep['total_copper_islands']} islands)",
        f"  Drills: {dr['total']} ({dr['vias']} vias, {dr['component_holes']} component holes, {dr['npth']} NPTH, {dr['slots']} slots)  |  "
        f"Min drill: {dr['min_diameter_mm']} mm",
    ]
    if rep["netlist"] is None and rep["gates"]["netlist"]["status"] == "WARN":
        lines.append("  Shorts and opens: NOT CHECKED (copper groups are counted, not compared with a netlist)")
    per_layer = rep["clearances"]["per_layer"]
    if per_layer:
        lines.append("  Per-layer clearance between copper groups:")
        for ln, lc in per_layer.items():
            if lc["min_inter_group_mm"] is not None:
                tp = lc["tightest_point_mm"]
                loc = f"@ ({tp['x_mm']:.2f}, {tp['y_mm']:.2f}) mm" if tp else ""
                lines.append(f"    {ln:8s} islands={lc['island_count']:4d}  min={lc['min_inter_group_mm']:.4f} mm ({lc['min_inter_group_mil']:.2f} mil) {loc}")
            else:
                lines.append(f"    {ln:8s} islands={lc['island_count']:4d}  min=N/A")
    lines.append("  Gates:")
    for name, g in rep["gates"].items():
        lines.append(f"    [{g['status']:4s}] {name:22s} {g['detail']}")
        if g["status"] != "PASS":
            for item in g.get("items", []):
                lines.append(f"             - {item}")
    lines.append(f"  Not checked: {'; '.join(rep['not_checked'])}")
    if rep["render_path"]:
        lines.append(f"  Overview render: {rep['render_path']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="gerber-check",
        description="Independent RS-274X + Excellon PCB fab-bundle verifier. Exit 0 = every check ran and passed; exit 1 = a gate "
        "failed; exit 2 = the input could not be read; exit 3 = nothing failed but a check was not run (WARN).",
        epilog="Thresholds are generic defaults, not any fab's capability: pass your fab's or your project's own numbers. "
        "The two annular-ring defaults are homesodamachine's gates 9 and 10 (hardware/pcb/pcba/requirements.md).",
    )
    ap.add_argument("input", help="Path to a .gerbers.zip archive or a directory of Gerber/Excellon files.")
    ap.add_argument("--netlist", help="tscircuit <board>.circuit.json: report shorts, opens, pads without copper, and SMD pads without paste.")
    ap.add_argument("--min-clearance-mm", type=float, default=0.127, help="Minimum clearance between copper groups, and from a plated barrel to unconnected copper (default 0.127).")
    ap.add_argument("--min-edge-mm", type=float, default=0.25, help="Minimum copper pull-back from the board edge and cut-outs (default 0.25).")
    ap.add_argument("--min-via-annular-mm", type=float, default=0.10, help="Minimum annular ring on vias (default 0.10).")
    ap.add_argument("--min-pth-annular-mm", type=float, default=0.13, help="Minimum annular ring on component holes and slots (default 0.13).")
    ap.add_argument("--via-max-drill-mm", type=float, default=0.45, help="Plated round hits up to this drill size count as vias (default 0.45).")
    ap.add_argument("--min-npth-mm", type=float, default=0.20, help="Minimum NPTH-to-copper clearance (default 0.20).")
    ap.add_argument("--min-drill-mm", type=float, default=0.15, help="Minimum drill diameter (default 0.15).")
    ap.add_argument("--drill-format", help="Digit format for integer drill coordinates when the file does not declare it: I:D or I:D:LZ|TZ (e.g. 2:4:TZ).")
    ap.add_argument("--skip-paste-coverage", action="store_true", help="With --netlist: do not require paste on every SMD component pad (reported as WARN).")
    ap.add_argument("--render", help="Optional overview image path (.png or .svg).")
    ap.add_argument("--json", action="store_true", help="Emit the full JSON report to stdout.")
    ap.add_argument("--fail-on-warn", action="store_true", help="Exit 1 instead of 3 when a check was not run.")
    args = ap.parse_args(argv)

    try:
        drill_format = parse_drill_format(args.drill_format) if args.drill_format else None
        rep = check_gerbers(
            args.input,
            min_clearance_mm=args.min_clearance_mm,
            min_edge_clearance_mm=args.min_edge_mm,
            min_via_annular_mm=args.min_via_annular_mm,
            min_pth_annular_mm=args.min_pth_annular_mm,
            via_max_drill_mm=args.via_max_drill_mm,
            min_npth_clearance_mm=args.min_npth_mm,
            min_drill_mm=args.min_drill_mm,
            netlist_path=args.netlist,
            drill_format=drill_format,
            check_paste_coverage=not args.skip_paste_coverage,
            render_path=args.render,
        )
    except (FileNotFoundError, zipfile.BadZipFile, ValueError) as exc:
        print(f"gerber-check: cannot check {args.input}: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(rep, indent=2) if args.json else format_text(rep))
    if rep["overall_status"] == "FAIL":
        return 1
    if rep["overall_status"] == "WARN":
        return 1 if args.fail_on_warn else EXIT_NOT_FULLY_CHECKED
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
