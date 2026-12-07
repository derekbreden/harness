#!/usr/bin/env python3
"""EDA-agnostic independent RS-274X Gerber and Excellon drill geometric verifier."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import zipfile
from dataclasses import dataclass
from typing import Any

from shapely import STRtree
from shapely.affinity import rotate, translate
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points, polygonize, unary_union

MIL_PER_MM = 1000.0 / 25.4
MIN_ISLAND_AREA_MM2 = 1e-5


@dataclass
class Aperture:
    kind: str  # "C", "R", "O", "P", "M"
    geom: BaseGeometry
    diameter_mm: float | None = None


@dataclass
class DrillHit:
    x: float
    y: float
    diameter_mm: float
    plated: bool
    tool: int
    is_slot: bool = False
    x2: float | None = None
    y2: float | None = None
    source_file: str = ""

    def geometry(self) -> BaseGeometry:
        r = max(1e-4, self.diameter_mm / 2.0)
        if self.is_slot and self.x2 is not None and self.y2 is not None:
            return LineString([(self.x, self.y), (self.x2, self.y2)]).buffer(r, cap_style=1, quad_segs=16)
        return Point(self.x, self.y).buffer(r, quad_segs=24)


class _MacroExprParser:
    """Safe recursive-descent arithmetic evaluator for RS-274X aperture macro expressions."""

    def __init__(self, expr: str, params: dict[int, float]) -> None:
        self.params = params
        self.tokens = self._tokenize(expr)
        self.pos = 0

    @staticmethod
    def _tokenize(expr: str) -> list[str]:
        s = expr.strip()
        toks: list[str] = []
        i = 0
        n = len(s)
        while i < n:
            c = s[i]
            if c.isspace():
                i += 1
                continue
            if c == "$":
                j = i + 1
                while j < n and s[j].isdigit():
                    j += 1
                toks.append(s[i:j])
                i = j
                continue
            if c.isdigit() or c == ".":
                j = i
                while j < n and (s[j].isdigit() or s[j] == "."):
                    j += 1
                toks.append(s[i:j])
                i = j
                continue
            if c in "+-*/()":
                toks.append(c)
                i += 1
                continue
            if c in "xX":
                toks.append("*")
                i += 1
                continue
            raise ValueError(f"Unexpected character {c!r} in macro expression {expr!r}")
        return toks

    def parse(self) -> float:
        val = self._parse_add()
        if self.pos != len(self.tokens):
            raise ValueError(f"Trailing macro tokens: {self.tokens[self.pos:]}")
        return val

    def _parse_add(self) -> float:
        val = self._parse_mul()
        while self.pos < len(self.tokens) and self.tokens[self.pos] in ("+", "-"):
            op = self.tokens[self.pos]
            self.pos += 1
            rhs = self._parse_mul()
            val = val + rhs if op == "+" else val - rhs
        return val

    def _parse_mul(self) -> float:
        val = self._parse_unary()
        while self.pos < len(self.tokens) and self.tokens[self.pos] in ("*", "/"):
            op = self.tokens[self.pos]
            self.pos += 1
            rhs = self._parse_unary()
            val = val * rhs if op == "*" else (val / rhs if abs(rhs) > 1e-15 else 0.0)
        return val

    def _parse_unary(self) -> float:
        if self.pos < len(self.tokens) and self.tokens[self.pos] in ("+", "-"):
            op = self.tokens[self.pos]
            self.pos += 1
            v = self._parse_unary()
            return -v if op == "-" else v
        return self._parse_atom()

    def _parse_atom(self) -> float:
        tok = self.tokens[self.pos]
        if tok == "(":
            self.pos += 1
            val = self._parse_add()
            if self.pos >= len(self.tokens) or self.tokens[self.pos] != ")":
                raise ValueError("Unclosed parenthesis in macro expression")
            self.pos += 1
            return val
        self.pos += 1
        if tok.startswith("$"):
            return self.params.get(int(tok[1:]), 0.0)
        return float(tok)


def _eval_macro_expr(expr: str, params: dict[int, float]) -> float:
    return _MacroExprParser(expr, params).parse()


def _build_macro_aperture(body_blocks: list[str], arg_vals: list[float], unit_scale: float) -> BaseGeometry:
    params = {i + 1: v for i, v in enumerate(arg_vals)}
    geom: BaseGeometry | None = None

    for raw in body_blocks:
        # Handle occasional missing '*' after a '0 comment' line by taking the last non-comment subline.
        sublines = [s.strip() for s in raw.splitlines() if s.strip() and not (s.strip() == "0" or s.strip().startswith("0 "))]
        if not sublines:
            continue
        line = " ".join(sublines)
        if line.startswith("$") and "=" in line:
            lhs, rhs = line.split("=", 1)
            params[int(lhs.strip()[1:])] = _eval_macro_expr(rhs, params)
            continue
        parts = [p.strip() for p in line.split(",")]
        prim = int(float(parts[0]))
        if prim == 0:
            continue

        vals = [_eval_macro_expr(p, params) for p in parts[1:]]
        exposure = int(round(vals[0])) if vals else 1
        shape: BaseGeometry | None = None

        if prim == 1:
            # Circle: exp, dia, cx, cy [, rot]
            dia = vals[1] * unit_scale
            cx = vals[2] * unit_scale
            cy = vals[3] * unit_scale
            rot = vals[4] if len(vals) >= 5 else 0.0
            shape = Point(cx, cy).buffer(max(1e-5, dia / 2.0), quad_segs=16)
            if abs(rot) > 1e-9:
                shape = rotate(shape, rot, origin=(0.0, 0.0))
        elif prim == 4:
            # Outline: exp, n_verts, x0, y0, ..., xn, yn, rot
            n_verts = int(round(vals[1]))
            pts = [(vals[2 + 2 * k] * unit_scale, vals[3 + 2 * k] * unit_scale) for k in range(n_verts + 1)]
            rot = vals[2 + 2 * (n_verts + 1)] if len(vals) > 2 + 2 * (n_verts + 1) else 0.0
            if len(pts) >= 3:
                shape = Polygon(pts).buffer(0)
                if abs(rot) > 1e-9:
                    shape = rotate(shape, rot, origin=(0.0, 0.0))
        elif prim == 5:
            # Regular polygon: exp, n_verts, cx, cy, dia, rot
            n_verts = max(3, int(round(vals[1])))
            cx = vals[2] * unit_scale
            cy = vals[3] * unit_scale
            r = vals[4] * unit_scale / 2.0
            rot = vals[5] if len(vals) >= 6 else 0.0
            pts = [
                (cx + r * math.cos(2.0 * math.pi * k / n_verts), cy + r * math.sin(2.0 * math.pi * k / n_verts))
                for k in range(n_verts)
            ]
            shape = Polygon(pts)
            if abs(rot) > 1e-9:
                shape = rotate(shape, rot, origin=(0.0, 0.0))
        elif prim == 20:
            # Vector line: exp, width, x1, y1, x2, y2, rot (flat butt caps)
            w = vals[1] * unit_scale
            x1, y1 = vals[2] * unit_scale, vals[3] * unit_scale
            x2, y2 = vals[4] * unit_scale, vals[5] * unit_scale
            rot = vals[6] if len(vals) >= 7 else 0.0
            dx, dy = x2 - x1, y2 - y1
            length = math.hypot(dx, dy)
            if length > 1e-9 and w > 1e-9:
                ux, uy = -dy / length * (w / 2.0), dx / length * (w / 2.0)
                shape = Polygon(
                    [(x1 + ux, y1 + uy), (x2 + ux, y2 + uy), (x2 - ux, y2 - uy), (x1 - ux, y1 - uy)]
                )
                if abs(rot) > 1e-9:
                    shape = rotate(shape, rot, origin=(0.0, 0.0))
        elif prim == 21:
            # Center line: exp, width, height, cx, cy, rot
            w = vals[1] * unit_scale
            h = vals[2] * unit_scale
            cx = vals[3] * unit_scale
            cy = vals[4] * unit_scale
            rot = vals[5] if len(vals) >= 6 else 0.0
            if w > 1e-9 and h > 1e-9:
                shape = box(cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)
                if abs(rot) > 1e-9:
                    shape = rotate(shape, rot, origin=(0.0, 0.0))
        elif prim == 22:
            # Lower-left line: exp, width, height, llx, lly, rot
            w = vals[1] * unit_scale
            h = vals[2] * unit_scale
            llx = vals[3] * unit_scale
            lly = vals[4] * unit_scale
            rot = vals[5] if len(vals) >= 6 else 0.0
            if w > 1e-9 and h > 1e-9:
                shape = box(llx, lly, llx + w, lly + h)
                if abs(rot) > 1e-9:
                    shape = rotate(shape, rot, origin=(0.0, 0.0))

        if shape is None or shape.is_empty:
            continue
        if exposure == 1:
            geom = shape if geom is None else unary_union([geom, shape])
        elif geom is not None:
            geom = geom.difference(shape)

    return geom if geom is not None else Polygon()


def _build_standard_aperture(shape_type: str, params: list[float], unit_scale: float) -> Aperture:
    s = [p * unit_scale for p in params]
    hole_d = 0.0
    if shape_type == "C":
        dia = s[0] if s else 0.0
        hole_d = s[1] if len(s) >= 2 else 0.0
        g: BaseGeometry = Point(0.0, 0.0).buffer(max(1e-5, dia / 2.0), quad_segs=24)
        if hole_d > 1e-5:
            g = g.difference(Point(0.0, 0.0).buffer(hole_d / 2.0, quad_segs=24))
        return Aperture("C", g, diameter_mm=dia)
    if shape_type == "R":
        w = s[0]
        h = s[1] if len(s) >= 2 else w
        hole_d = s[2] if len(s) >= 3 else 0.0
        g = box(-w / 2.0, -h / 2.0, w / 2.0, h / 2.0)
        if hole_d > 1e-5:
            g = g.difference(Point(0.0, 0.0).buffer(hole_d / 2.0, quad_segs=16))
        return Aperture("R", g)
    if shape_type == "O":
        w = s[0]
        h = s[1] if len(s) >= 2 else w
        hole_d = s[2] if len(s) >= 3 else 0.0
        if abs(w - h) < 1e-6:
            g = Point(0.0, 0.0).buffer(max(1e-5, w / 2.0), quad_segs=16)
        elif w > h:
            half = (w - h) / 2.0
            g = LineString([(-half, 0.0), (half, 0.0)]).buffer(h / 2.0, cap_style=1, quad_segs=16)
        else:
            half = (h - w) / 2.0
            g = LineString([(0.0, -half), (0.0, half)]).buffer(w / 2.0, cap_style=1, quad_segs=16)
        if hole_d > 1e-5:
            g = g.difference(Point(0.0, 0.0).buffer(hole_d / 2.0, quad_segs=16))
        return Aperture("O", g)
    if shape_type == "P":
        outer_d = s[0]
        n_verts = max(3, int(round(params[1]))) if len(params) >= 2 else 6
        rot = params[2] if len(params) >= 3 else 0.0
        hole_d = s[3] if len(s) >= 4 else 0.0
        r = outer_d / 2.0
        pts = [(r * math.cos(2.0 * math.pi * k / n_verts), r * math.sin(2.0 * math.pi * k / n_verts)) for k in range(n_verts)]
        g = Polygon(pts)
        if abs(rot) > 1e-9:
            g = rotate(g, rot, origin=(0.0, 0.0))
        if hole_d > 1e-5:
            g = g.difference(Point(0.0, 0.0).buffer(hole_d / 2.0, quad_segs=16))
        return Aperture("P", g)
    raise ValueError(f"Unsupported standard aperture type {shape_type!r}")


def _decode_gerber_coord(raw: str, int_digits: int, dec_digits: int, zero_omission: str, unit_scale: float) -> float:
    if "." in raw:
        return float(raw) * unit_scale
    sign = -1.0 if raw.startswith("-") else 1.0
    digits = raw.lstrip("+-")
    if zero_omission == "T":
        total = int_digits + dec_digits
        digits = digits.ljust(total, "0")
    val = int(digits) / (10.0**dec_digits)
    return sign * val * unit_scale


def _interpolate_arc(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    iv: float,
    jv: float,
    cw: bool,
    multi_quadrant: bool,
) -> list[tuple[float, float]]:
    if multi_quadrant:
        cx, cy = x0 + iv, y0 + jv
    else:
        # Single-quadrant G74: I, J are unsigned magnitudes; select valid center sweeping <= 90 deg.
        best_c: tuple[float, float] | None = None
        best_err = 1e9
        for sx in (1.0, -1.0):
            for sy in (1.0, -1.0):
                tx, ty = x0 + sx * abs(iv), y0 + sy * abs(jv)
                r0 = math.hypot(x0 - tx, y0 - ty)
                r1 = math.hypot(x1 - tx, y1 - ty)
                err = abs(r0 - r1)
                if r0 < 1e-9:
                    continue
                a0 = math.atan2(y0 - ty, x0 - tx)
                a1 = math.atan2(y1 - ty, x1 - tx)
                da = (a0 - a1) if cw else (a1 - a0)
                while da < -1e-6:
                    da += 2.0 * math.pi
                while da > 2.0 * math.pi:
                    da -= 2.0 * math.pi
                if da <= math.pi / 2.0 + 1e-3 and err < best_err:
                    best_err = err
                    best_c = (tx, ty)
        cx, cy = best_c if best_c is not None else (x0 + iv, y0 + jv)

    r = math.hypot(x0 - cx, y0 - cy)
    if r < 1e-9:
        return [(x1, y1)]
    a0 = math.atan2(y0 - cy, x0 - cx)
    a1 = math.atan2(y1 - cy, x1 - cx)
    same_pt = math.hypot(x1 - x0, y1 - y0) < 1e-6

    if cw:
        if same_pt:
            sweep = -2.0 * math.pi if multi_quadrant else 0.0
        else:
            sweep = a1 - a0
            while sweep >= 0.0:
                sweep -= 2.0 * math.pi
    else:
        if same_pt:
            sweep = 2.0 * math.pi if multi_quadrant else 0.0
        else:
            sweep = a1 - a0
            while sweep <= 0.0:
                sweep += 2.0 * math.pi

    steps = max(4, int(math.ceil(abs(sweep) / (math.pi / 18.0))))
    pts: list[tuple[float, float]] = []
    for k in range(1, steps):
        ang = a0 + sweep * (k / float(steps))
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    pts.append((x1, y1))
    return pts


def parse_gerber(text: str, *, collect_centerlines: bool = False) -> dict[str, Any]:
    """Parse an RS-274X Gerber file into exact dark-minus-clear Shapely geometry (in mm)."""
    unit_scale = 1.0  # mm default
    int_x, dec_x = 4, 6
    int_y, dec_y = 4, 6
    zero_omission = "L"
    incremental = False

    macros: dict[str, list[str]] = {}
    apertures: dict[int, Aperture] = {}
    cur_ap: int | None = None
    polarity = "D"
    interp = "G01"
    multi_quad = True
    in_region = False
    region_contour: list[tuple[float, float]] = []
    region_contours: list[list[tuple[float, float]]] = []

    cx, cy = 0.0, 0.0
    last_op = "D02"

    layer_geom: BaseGeometry | None = None
    batch_polys: list[BaseGeometry] = []
    batch_circle_lines: dict[float, list[list[tuple[float, float]]]] = {}
    raw_centerlines: list[LineString] = []
    file_function = ""

    def _flush_batch(pol: str) -> None:
        nonlocal layer_geom
        geoms: list[BaseGeometry] = list(batch_polys)
        for dia, polylines in batch_circle_lines.items():
            if not polylines:
                continue
            r = max(1e-5, dia / 2.0)
            mls = MultiLineString(polylines)
            geoms.append(mls.buffer(r, cap_style=1, join_style=1, quad_segs=8))
        batch_polys.clear()
        batch_circle_lines.clear()
        if not geoms:
            return
        u = unary_union(geoms)
        if u.is_empty:
            return
        if pol == "D":
            layer_geom = u if layer_geom is None else unary_union([layer_geom, u])
        elif layer_geom is not None:
            layer_geom = layer_geom.difference(u)

    def _emit_stroke(pts: list[tuple[float, float]]) -> None:
        if len(pts) < 2:
            return
        if collect_centerlines:
            raw_centerlines.append(LineString(pts))
        ap = apertures.get(cur_ap) if cur_ap is not None else None
        if ap is None:
            return
        if ap.kind == "C" and ap.diameter_mm is not None:
            key = round(ap.diameter_mm, 6)
            batch_circle_lines.setdefault(key, []).append(pts)
        else:
            for p0, p1 in zip(pts[:-1], pts[1:]):
                s0 = translate(ap.geom, xoff=p0[0], yoff=p0[1])
                s1 = translate(ap.geom, xoff=p1[0], yoff=p1[1])
                batch_polys.append(unary_union([s0, s1]).convex_hull)

    def _close_region_contour() -> None:
        nonlocal region_contour
        if len(region_contour) >= 3:
            region_contours.append(region_contour)
        region_contour = []

    def _flush_region() -> None:
        _close_region_contour()
        for pts in region_contours:
            if len(pts) >= 3:
                poly = Polygon(pts)
                if not poly.is_valid:
                    poly = poly.buffer(0)
                if not poly.is_empty and poly.area > 0:
                    batch_polys.append(poly)
        region_contours.clear()

    # Tokenize extended blocks (%...%) and normal commands (...*)
    token_re = re.compile(r"%([^%]*)%|([^%*]+)\*")
    coord_re = re.compile(r"([XYIJ])([+-]?[\d.]+)")

    for m in token_re.finditer(text):
        ext_blk, std_cmd = m.group(1), m.group(2)
        if ext_blk is not None:
            ext = ext_blk.strip()
            if ext.startswith("AM"):
                parts = [p.strip() for p in ext.split("*") if p.strip()]
                mname = parts[0][2:].strip()
                macros[mname] = parts[1:]
                continue
            for sub in [p.strip() for p in ext.split("*") if p.strip()]:
                if sub.startswith("TF.FileFunction,"):
                    file_function = sub[len("TF.FileFunction,") :]
                elif sub.startswith("MOIN"):
                    unit_scale = 25.4
                elif sub.startswith("MOMM"):
                    unit_scale = 1.0
                elif sub.startswith("FS"):
                    mf = re.match(r"FS([LT])([AI])X(\d)(\d)Y(\d)(\d)", sub)
                    if mf:
                        zero_omission = mf.group(1)
                        incremental = mf.group(2) == "I"
                        int_x, dec_x = int(mf.group(3)), int(mf.group(4))
                        int_y, dec_y = int(mf.group(5)), int(mf.group(6))
                elif sub == "LPD":
                    if polarity != "D":
                        _flush_batch(polarity)
                        polarity = "D"
                elif sub == "LPC":
                    if polarity != "C":
                        _flush_batch(polarity)
                        polarity = "C"
                elif sub.startswith("ADD"):
                    ma = re.match(r"ADD(\d+)([^,]+)(?:,(.*))?$", sub)
                    if ma:
                        dcode = int(ma.group(1))
                        tname = ma.group(2).strip()
                        raw_p = ma.group(3)
                        pvals = [float(x) for x in raw_p.split("X") if x] if raw_p else []
                        if tname in ("C", "R", "O", "P") and tname not in macros:
                            apertures[dcode] = _build_standard_aperture(tname, pvals, unit_scale)
                        elif tname in macros:
                            mg = _build_macro_aperture(macros[tname], pvals, unit_scale)
                            apertures[dcode] = Aperture("M", mg)
            continue

        cmd = std_cmd.strip().replace("\n", "").replace("\r", "")
        if not cmd or cmd.startswith("G04") or cmd in ("M02", "M00", "M01"):
            continue

        # Strip optional G54 aperture prefix
        if cmd.startswith("G54"):
            cmd = cmd[3:]

        # Extract leading G-codes that can appear standalone or prefixed to coordinates
        while True:
            gm = re.match(r"^(G\d{2})", cmd)
            if not gm:
                break
            g = gm.group(1)
            cmd = cmd[3:]
            if g in ("G01", "G02", "G03"):
                interp = g
            elif g == "G36":
                in_region = True
                region_contour = []
                region_contours = []
            elif g == "G37":
                if in_region:
                    _flush_region()
                    in_region = False
            elif g == "G74":
                multi_quad = False
            elif g == "G75":
                multi_quad = True
            elif g == "G70":
                unit_scale = 25.4
            elif g == "G71":
                unit_scale = 1.0
            elif g == "G90":
                incremental = False
            elif g == "G91":
                incremental = True

        if not cmd:
            continue

        # Pure aperture selection D10..D9999
        dm_only = re.fullmatch(r"D(\d+)", cmd)
        if dm_only:
            code = int(dm_only.group(1))
            if code >= 10:
                cur_ap = code
            elif code == 1:
                last_op = "D01"
            elif code == 2:
                last_op = "D02"
            elif code == 3:
                last_op = "D03"
            continue

        # Coordinate command with optional trailing D01/D02/D03
        op = last_op
        dm_tail = re.search(r"D0?([123])$", cmd)
        if dm_tail:
            op = f"D0{dm_tail.group(1)}"
            last_op = op
            cmd = cmd[: dm_tail.start()]

        coords = dict(coord_re.findall(cmd))
        if not coords:
            continue

        nx, ny = cx, cy
        if "X" in coords:
            vx = _decode_gerber_coord(coords["X"], int_x, dec_x, zero_omission, unit_scale)
            nx = (cx + vx) if incremental else vx
        if "Y" in coords:
            vy = _decode_gerber_coord(coords["Y"], int_y, dec_y, zero_omission, unit_scale)
            ny = (cy + vy) if incremental else vy
        iv = _decode_gerber_coord(coords["I"], int_x, dec_x, zero_omission, unit_scale) if "I" in coords else 0.0
        jv = _decode_gerber_coord(coords["J"], int_y, dec_y, zero_omission, unit_scale) if "J" in coords else 0.0

        if in_region:
            if op == "D02":
                _close_region_contour()
                region_contour = [(nx, ny)]
            elif op == "D01":
                if not region_contour:
                    region_contour = [(cx, cy)]
                if interp == "G01":
                    region_contour.append((nx, ny))
                else:
                    region_contour.extend(_interpolate_arc(cx, cy, nx, ny, iv, jv, cw=(interp == "G02"), multi_quadrant=multi_quad))
        else:
            if op == "D01":
                if interp == "G01":
                    _emit_stroke([(cx, cy), (nx, ny)])
                else:
                    arc_pts = [(cx, cy)] + _interpolate_arc(cx, cy, nx, ny, iv, jv, cw=(interp == "G02"), multi_quadrant=multi_quad)
                    _emit_stroke(arc_pts)
            elif op == "D03":
                ap = apertures.get(cur_ap) if cur_ap is not None else None
                if ap is not None and not ap.geom.is_empty:
                    batch_polys.append(translate(ap.geom, xoff=nx, yoff=ny))

        cx, cy = nx, ny

    _flush_batch(polarity)
    final_geom = layer_geom if layer_geom is not None else Polygon()
    if not final_geom.is_empty and not final_geom.is_valid:
        final_geom = final_geom.buffer(0)
    return {
        "geom": final_geom,
        "centerlines": raw_centerlines,
        "file_function": file_function,
        "aperture_count": len(apertures),
    }


def _decode_excellon_coord(raw: str, int_d: int, dec_d: int, zero_mode: str, unit_scale: float) -> float:
    if "." in raw:
        return float(raw) * unit_scale
    sign = -1.0 if raw.startswith("-") else 1.0
    digits = raw.lstrip("+-")
    if zero_mode == "LZ":
        digits = digits.ljust(int_d + dec_d, "0")
    return sign * (int(digits) / (10.0**dec_d)) * unit_scale


def parse_excellon(text: str, *, plated: bool = True, source_file: str = "") -> list[DrillHit]:
    """Parse an Excellon NC drill file supporting METRIC/INCH, TZ/LZ, decimal coords, and G85 slots."""
    unit_scale = 1.0
    int_d, dec_d = 3, 3
    zero_mode = "TZ"
    tools: dict[int, float] = {}
    cur_tool: int | None = None
    cx, cy = 0.0, 0.0
    hits: list[DrillHit] = []

    coord_pair_re = re.compile(r"^(?:X([+-]?[\d.]+))?(?:Y([+-]?[\d.]+))?$")

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith(";"):
            low = line.lower()
            if "nonplated" in low or "npth" in low:
                plated = False
            elif "plated" in low and "nonplated" not in low:
                plated = True
            continue

        upper = line.upper()
        if upper.startswith("METRIC"):
            unit_scale = 1.0
            if "LZ" in upper:
                zero_mode = "LZ"
            elif "TZ" in upper:
                zero_mode = "TZ"
            mf = re.search(r"(0+)\.(0+)", upper)
            if mf:
                int_d, dec_d = len(mf.group(1)), len(mf.group(2))
            else:
                int_d, dec_d = 3, 3
            continue
        if upper.startswith("INCH"):
            unit_scale = 25.4
            if "LZ" in upper:
                zero_mode = "LZ"
            elif "TZ" in upper:
                zero_mode = "TZ"
            mf = re.search(r"(0+)\.(0+)", upper)
            if mf:
                int_d, dec_d = len(mf.group(1)), len(mf.group(2))
            else:
                int_d, dec_d = 2, 4
            continue
        if upper in ("M48", "%", "G90", "G05", "M30", "M00", "G91") or upper.startswith("FMAT"):
            continue

        # Tool definition T10C0.300000 (with optional F/S parameters)
        tm_def = re.match(r"^T0*(\d+)(?:[FS][\d.]+)*C([\d.]+)", upper)
        if tm_def:
            tools[int(tm_def.group(1))] = float(tm_def.group(2)) * unit_scale
            continue

        # Tool selection T10
        tm_sel = re.fullmatch(r"T0*(\d+)", upper)
        if tm_sel:
            t_id = int(tm_sel.group(1))
            cur_tool = None if t_id == 0 else t_id
            continue

        if cur_tool is None or cur_tool not in tools:
            continue
        dia = tools[cur_tool]

        # Slot route: either X1Y1G85X2Y2 on one line, or continuation G85X2Y2 after previous hit
        if "G85" in upper:
            left, right = upper.split("G85", 1)
            if left:
                ml = coord_pair_re.match(left)
                if ml and (ml.group(1) or ml.group(2)):
                    x1 = _decode_excellon_coord(ml.group(1), int_d, dec_d, zero_mode, unit_scale) if ml.group(1) else cx
                    y1 = _decode_excellon_coord(ml.group(2), int_d, dec_d, zero_mode, unit_scale) if ml.group(2) else cy
                else:
                    x1, y1 = cx, cy
            else:
                # Continuation from previous hit: promote prior point hit to slot start!
                if hits and not hits[-1].is_slot and hits[-1].tool == cur_tool:
                    prev = hits.pop()
                    x1, y1 = prev.x, prev.y
                else:
                    x1, y1 = cx, cy
            mr = coord_pair_re.match(right)
            if mr and (mr.group(1) or mr.group(2)):
                x2 = _decode_excellon_coord(mr.group(1), int_d, dec_d, zero_mode, unit_scale) if mr.group(1) else x1
                y2 = _decode_excellon_coord(mr.group(2), int_d, dec_d, zero_mode, unit_scale) if mr.group(2) else y1
                hits.append(DrillHit(x=x1, y=y1, x2=x2, y2=y2, diameter_mm=dia, plated=plated, tool=cur_tool, is_slot=True, source_file=source_file))
                cx, cy = x2, y2
            continue

        mc = coord_pair_re.match(upper)
        if mc and (mc.group(1) or mc.group(2)):
            nx = _decode_excellon_coord(mc.group(1), int_d, dec_d, zero_mode, unit_scale) if mc.group(1) else cx
            ny = _decode_excellon_coord(mc.group(2), int_d, dec_d, zero_mode, unit_scale) if mc.group(2) else cy
            hits.append(DrillHit(x=nx, y=ny, diameter_mm=dia, plated=plated, tool=cur_tool, is_slot=False, source_file=source_file))
            cx, cy = nx, ny

    return hits


def _classify_layer(filename: str, content: str) -> tuple[str, str] | None:
    """Return (category, canonical_layer_name) for a Gerber or Excellon file, or None to skip."""
    base = os.path.basename(filename)
    low = base.lower()
    if low.endswith((".csv", ".json", ".md", ".png", ".svg", ".pdf", ".ds_store")) or base.startswith("."):
        return None

    # Check Excellon drill files
    head = content[:2000]
    is_drill_ext = low.endswith((".drl", ".xln", ".exc"))
    is_drill_txt = low.endswith(".txt") and ("M48" in head or bool(re.search(r"^T\d+C[\d.]+", head, re.M)))
    if is_drill_ext or is_drill_txt:
        is_npth = "npth" in low or "nonplated" in head.lower() or "non_plated" in low
        return ("drill", "NPTH" if is_npth else "PTH")

    # Check Gerber X2 %TF.FileFunction attribute first
    m_ff = re.search(r"%TF\.FileFunction,([^%*]+)\*%", head)
    if m_ff:
        ff = m_ff.group(1).strip()
        parts = [p.strip() for p in ff.split(",")]
        kind = parts[0].lower()
        if kind == "copper":
            pos = parts[2].lower() if len(parts) >= 3 else ""
            lnum = parts[1].upper() if len(parts) >= 2 else ""
            if pos == "top" or lnum == "L1":
                return ("copper", "F_Cu")
            if pos == "bot":
                return ("copper", "B_Cu")
            m_l = re.match(r"L(\d+)", lnum)
            idx = (int(m_l.group(1)) - 1) if m_l else 1
            return ("copper", f"In{idx}_Cu")
        if kind == "profile":
            return ("outline", "Edge_Cuts")
        if kind == "soldermask":
            side = parts[1].lower() if len(parts) >= 2 else "top"
            return ("mask", "F_Mask" if side == "top" else "B_Mask")
        if kind == "paste":
            side = parts[1].lower() if len(parts) >= 2 else "top"
            return ("paste", "F_Paste" if side == "top" else "B_Paste")
        if kind == "legend":
            side = parts[1].lower() if len(parts) >= 2 else "top"
            return ("silk", "F_Silk" if side == "top" else "B_Silk")

    # Filename convention fallback (KiCad, Altium, Eagle, Protel, tscircuit)
    if any(k in low for k in ("edge_cuts", "edge.cuts", "outline", "profile")) or low.endswith((".gko", ".gm1")):
        return ("outline", "Edge_Cuts")
    if any(k in low for k in ("f_cu", "f.cu", "top_cu", "top.gbr")) or low.endswith(".gtl"):
        return ("copper", "F_Cu")
    if any(k in low for k in ("b_cu", "b.cu", "bot_cu", "bottom.gbr")) or low.endswith(".gbl"):
        return ("copper", "B_Cu")
    for k in range(1, 7):
        if any(p in low for p in (f"in{k}_cu", f"in{k}.cu", f"inner{k}")) or low.endswith((f".g{k}", f".gl{k + 1}")):
            return ("copper", f"In{k}_Cu")
    if any(k in low for k in ("f_mask", "f.mask", "top_mask")) or low.endswith(".gts"):
        return ("mask", "F_Mask")
    if any(k in low for k in ("b_mask", "b.mask", "bot_mask")) or low.endswith(".gbs"):
        return ("mask", "B_Mask")
    if any(k in low for k in ("f_paste", "f.paste", "top_paste")) or low.endswith(".gtp"):
        return ("paste", "F_Paste")
    if any(k in low for k in ("b_paste", "b.paste", "bot_paste")) or low.endswith(".gbp"):
        return ("paste", "B_Paste")
    if any(k in low for k in ("f_silk", "f.silk", "top_silk")) or low.endswith(".gto"):
        return ("silk", "F_Silk")
    if any(k in low for k in ("b_silk", "b.silk", "bot_silk")) or low.endswith(".gbo"):
        return ("silk", "B_Silk")
    return None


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


def _reconstruct_outline(parsed: dict[str, Any]) -> Polygon | None:
    lines = parsed.get("centerlines", [])
    polys = list(polygonize(lines)) if lines else []
    if not polys and lines:
        # Fallback: close a single loop if endpoints nearly meet
        merged = unary_union(lines)
        polys = list(polygonize(merged))
    if not polys:
        polys = _extract_polygons(parsed.get("geom", Polygon()), min_area=0.1)
    if not polys:
        if lines:
            minx, miny, maxx, maxy = MultiLineString(lines).bounds
            if maxx > minx and maxy > miny:
                return box(minx, miny, maxx, maxy)
        return None
    polys.sort(key=lambda p: p.area, reverse=True)
    outer = polys[0]
    for inner in polys[1:]:
        if outer.contains(inner):
            outer = outer.difference(inner)
    if isinstance(outer, MultiPolygon):
        outer = max(outer.geoms, key=lambda p: p.area)
    return outer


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
        for fn in sorted(os.listdir(path)):
            fp = os.path.join(path, fn)
            if os.path.isfile(fp):
                with open(fp, encoding="utf-8", errors="replace") as f:
                    files.append((fn, f.read()))
    else:
        raise FileNotFoundError(f"Expected a .zip archive or directory of Gerber/Excellon files: {path}")
    return files


def _render_overview(
    out_path: str,
    outline: Polygon | None,
    copper_islands: dict[str, list[Polygon]],
    drills: list[DrillHit],
    hotspots: list[dict[str, Any]],
) -> None:
    """Render an overview PNG or SVG of board outline, copper stackup, drills, and tightest clearance hotspots."""
    all_geoms: list[BaseGeometry] = []
    if outline is not None:
        all_geoms.append(outline)
    for polys in copper_islands.values():
        all_geoms.extend(polys)
    if not all_geoms:
        return

    bounds = unary_union([box(*g.bounds) for g in all_geoms]).bounds
    minx, miny, maxx, maxy = bounds
    bw = max(1e-3, maxx - minx)
    bh = max(1e-3, maxy - miny)

    layer_hex = {
        "F_Cu": "#d94e4e",
        "B_Cu": "#3a78c9",
        "In1_Cu": "#3ca374",
        "In2_Cu": "#d99a38",
        "In3_Cu": "#9b59b6",
        "In4_Cu": "#1abc9c",
    }

    if out_path.lower().endswith(".svg"):
        pad = max(bw, bh) * 0.06
        vb = f"{minx - pad:.3f} {-(maxy + pad):.3f} {bw + 2 * pad:.3f} {bh + 2 * pad:.3f}"
        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vb}" width="1200" height="{int(1200 * (bh + 2 * pad) / (bw + 2 * pad))}">',
            '<rect x="-10000" y="-10000" width="20000" height="20000" fill="#121824"/>',
        ]
        if outline is not None:
            pts = " ".join(f"{x:.3f},{-y:.3f}" for x, y in outline.exterior.coords)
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
            hx, hy = hs["x_mm"], hs["y_mm"]
            col = "#ff3b5c" if hs.get("fail") else "#ffe066"
            parts.append(
                f'<circle cx="{hx:.3f}" cy="{-hy:.3f}" r="{r_mark:.3f}" fill="none" stroke="{col}" stroke-width="{r_mark * 0.25:.3f}"/>'
            )
        parts.append("</svg>")
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write("\n".join(parts))
        return

    from PIL import Image, ImageDraw

    W = 1400
    pad_px = 60
    scale = (W - 2 * pad_px) / bw
    H = max(500, int(round(bh * scale)) + 2 * pad_px + 60)
    if H > 1800:
        scale = (1800 - 2 * pad_px - 60) / bh
        W = max(600, int(round(bw * scale)) + 2 * pad_px)
        H = 1800

    base = Image.new("RGBA", (W, H), (18, 24, 36, 255))

    def _to_px(x: float, y: float) -> tuple[float, float]:
        return (pad_px + (x - minx) * scale, pad_px + 40 + (maxy - y) * scale)

    if outline is not None:
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d_ov = ImageDraw.Draw(ov)
        d_ov.polygon([_to_px(x, y) for x, y in outline.exterior.coords], fill=(28, 38, 56, 255), outline=(240, 194, 75, 255))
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
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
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
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    base.convert("RGB").save(out_path)


def check_gerbers(
    path: str,
    *,
    min_clearance_mm: float = 0.127,
    min_edge_clearance_mm: float = 0.25,
    min_annular_ring_mm: float = 0.10,
    min_npth_clearance_mm: float = 0.20,
    min_drill_mm: float = 0.15,
    render_path: str | None = None,
) -> dict[str, Any]:
    """Run independent RS-274X + Excellon geometric verification on a Gerber zip or directory."""
    raw_files = _load_bundle(path)

    inventory: dict[str, list[str]] = {"copper": [], "mask": [], "paste": [], "silk": [], "outline": [], "drill": []}
    copper_geoms: dict[str, BaseGeometry] = {}
    paste_geoms: dict[str, BaseGeometry] = {}
    outline_poly: Polygon | None = None
    drills: list[DrillHit] = []

    for fname, content in raw_files:
        cls = _classify_layer(fname, content)
        if cls is None:
            continue
        cat, lname = cls
        inventory[cat].append(os.path.basename(fname))

        if cat == "drill":
            drills.extend(parse_excellon(content, plated=(lname == "PTH"), source_file=os.path.basename(fname)))
        elif cat == "copper":
            parsed = parse_gerber(content)
            copper_geoms[lname] = parsed["geom"]
        elif cat == "paste":
            parsed = parse_gerber(content)
            paste_geoms[lname] = parsed["geom"]
        elif cat == "outline":
            parsed = parse_gerber(content, collect_centerlines=True)
            outline_poly = _reconstruct_outline(parsed)

    copper_layers = sorted(copper_geoms.keys(), key=_layer_sort_key)
    copper_islands: dict[str, list[Polygon]] = {ln: _extract_polygons(copper_geoms[ln]) for ln in copper_layers}

    # Assign DSU node ids for every copper island across all layers
    node_id: dict[tuple[str, int], int] = {}
    total_nodes = 0
    for ln in copper_layers:
        for idx in range(len(copper_islands[ln])):
            node_id[(ln, idx)] = total_nodes
            total_nodes += 1
    dsu = _DSU(total_nodes)

    trees: dict[str, STRtree] = {ln: STRtree(copper_islands[ln]) for ln in copper_layers if copper_islands[ln]}

    # Connect copper islands across layers via plated drills & measure annular rings
    pth_drills = [d for d in drills if d.plated]
    npth_drills = [d for d in drills if not d.plated]

    min_annular_mm: float | None = None
    min_annular_loc: dict[str, Any] | None = None
    annular_breakouts: list[dict[str, Any]] = []
    unpadded_pth_count = 0

    for d in pth_drills:
        hgeom = d.geometry()
        hquery = hgeom.buffer(1e-4)
        touched_nodes: list[int] = []
        for ln in copper_layers:
            if ln not in trees:
                continue
            cand_idxs = trees[ln].query(hquery, predicate="intersects")
            for idx in cand_idxs:
                isl = copper_islands[ln][int(idx)]
                if isl.intersects(hquery):
                    touched_nodes.append(node_id[(ln, int(idx))])
                    # Check annular ring on outer layers (and inner layers where copper pad encloses hole)
                    if not isl.buffer(1e-3).contains(hgeom):
                        # Only flag breakout when drill mostly overlaps copper (pad breakout) vs tangent kiss
                        ov = hgeom.intersection(isl).area / max(1e-9, hgeom.area)
                        if ov > 0.15:
                            annular_breakouts.append(
                                {
                                    "layer": ln,
                                    "x_mm": round(d.x, 4),
                                    "y_mm": round(d.y, 4),
                                    "drill_mm": round(d.diameter_mm, 4),
                                    "is_slot": d.is_slot,
                                    "overlap_ratio": round(ov, 3),
                                }
                            )
                            min_annular_mm = 0.0
                            min_annular_loc = {"layer": ln, "x_mm": round(d.x, 4), "y_mm": round(d.y, 4), "drill_mm": round(d.diameter_mm, 4)}
                    else:
                        ring = float(hgeom.boundary.distance(isl.boundary))
                        if min_annular_mm is None or ring < min_annular_mm:
                            min_annular_mm = ring
                            min_annular_loc = {
                                "layer": ln,
                                "x_mm": round(d.x, 4),
                                "y_mm": round(d.y, 4),
                                "drill_mm": round(d.diameter_mm, 4),
                                "annular_mm": round(ring, 4),
                            }
        if not touched_nodes:
            unpadded_pth_count += 1
        for k in range(1, len(touched_nodes)):
            dsu.union(touched_nodes[0], touched_nodes[k])

    net_roots = {dsu.find(i) for i in range(total_nodes)}
    connected_net_count = len(net_roots)

    # Minimum inter-island copper-to-copper clearance per layer
    layer_clearances: dict[str, dict[str, Any]] = {}
    all_violations: list[dict[str, Any]] = []
    hotspots: list[dict[str, Any]] = []
    global_min_inter_net_mm: float | None = None
    global_min_any_mm: float | None = None

    search_rad = max(min_clearance_mm * 3.0, 0.5)

    for ln in copper_layers:
        islands = copper_islands[ln]
        n_isl = len(islands)
        if n_isl < 2:
            layer_clearances[ln] = {
                "island_count": n_isl,
                "min_inter_net_mm": None,
                "min_inter_net_mil": None,
                "min_any_island_mm": None,
                "min_any_island_mil": None,
                "tightest_point_mm": None,
                "violations": [],
            }
            continue

        tree = trees[ln]
        best_inter_net: tuple[float, int, int] | None = None
        best_any: tuple[float, int, int] | None = None
        violations: list[dict[str, Any]] = []

        # Fast spatial candidate pairs within search_rad
        pair_indices = tree.query(islands, predicate="dwithin", distance=search_rad)
        seen_pairs: set[tuple[int, int]] = set()
        for a, b in zip(pair_indices[0].tolist(), pair_indices[1].tolist()):
            if a >= b:
                continue
            seen_pairs.add((a, b))

        # If sparse board has no close pairs within search_rad, query exact nearest neighbors
        if not seen_pairs:
            nn_idx, _ = tree.query_nearest(islands, exclusive=True, return_distance=True)
            for a, b in zip(nn_idx[0].tolist(), nn_idx[1].tolist()):
                lo, hi = (a, b) if a < b else (b, a)
                if lo != hi:
                    seen_pairs.add((lo, hi))

        for a, b in seen_pairs:
            dist = float(islands[a].distance(islands[b]))
            same_net = dsu.find(node_id[(ln, a)]) == dsu.find(node_id[(ln, b)])
            if best_any is None or dist < best_any[0]:
                best_any = (dist, a, b)
            if not same_net and (best_inter_net is None or dist < best_inter_net[0]):
                best_inter_net = (dist, a, b)
            if dist < min_clearance_mm - 1e-6:
                p1, p2 = nearest_points(islands[a], islands[b])
                mx, my = 0.5 * (p1.x + p2.x), 0.5 * (p1.y + p2.y)
                vrec = {
                    "layer": ln,
                    "clearance_mm": round(dist, 4),
                    "clearance_mil": round(dist * MIL_PER_MM, 2),
                    "same_net": same_net,
                    "x_mm": round(mx, 4),
                    "y_mm": round(my, 4),
                    "p1_mm": [round(p1.x, 4), round(p1.y, 4)],
                    "p2_mm": [round(p2.x, 4), round(p2.y, 4)],
                }
                violations.append(vrec)
                if not same_net:
                    all_violations.append(vrec)

        # Fallback if all close pairs were same-net on this layer: find nearest inter-net pair
        if best_inter_net is None and connected_net_count >= 2:
            # Group by net on this layer
            by_net: dict[int, list[Polygon]] = {}
            for idx, isl in enumerate(islands):
                by_net.setdefault(dsu.find(node_id[(ln, idx)]), []).append(isl)
            if len(by_net) >= 2:
                net_keys = list(by_net.keys())
                net_geoms = [unary_union(by_net[k]) for k in net_keys]
                ntree = STRtree(net_geoms)
                nn_idx, nn_d = ntree.query_nearest(net_geoms, exclusive=True, return_distance=True)
                if len(nn_d) > 0:
                    kmin = int(min(range(len(nn_d)), key=lambda i: nn_d[i]))
                    ia, ib = int(nn_idx[0][kmin]), int(nn_idx[1][kmin])
                    ga, gb = net_geoms[ia], net_geoms[ib]
                    dist = float(ga.distance(gb))
                    p1, p2 = nearest_points(ga, gb)
                    mx, my = 0.5 * (p1.x + p2.x), 0.5 * (p1.y + p2.y)
                    tight_pt = {
                        "x_mm": round(mx, 4),
                        "y_mm": round(my, 4),
                        "p1_mm": [round(p1.x, 4), round(p1.y, 4)],
                        "p2_mm": [round(p2.x, 4), round(p2.y, 4)],
                    }
                    best_inter_net_mm = dist
                    if dist < min_clearance_mm - 1e-6:
                        vrec = {
                            "layer": ln,
                            "clearance_mm": round(dist, 4),
                            "clearance_mil": round(dist * MIL_PER_MM, 2),
                            "same_net": False,
                            **tight_pt,
                        }
                        violations.append(vrec)
                        all_violations.append(vrec)
                else:
                    best_inter_net_mm = None
                    tight_pt = None
            else:
                best_inter_net_mm = None
                tight_pt = None
        elif best_inter_net is not None:
            dist, a, b = best_inter_net
            best_inter_net_mm = dist
            p1, p2 = nearest_points(islands[a], islands[b])
            mx, my = 0.5 * (p1.x + p2.x), 0.5 * (p1.y + p2.y)
            tight_pt = {
                "x_mm": round(mx, 4),
                "y_mm": round(my, 4),
                "p1_mm": [round(p1.x, 4), round(p1.y, 4)],
                "p2_mm": [round(p2.x, 4), round(p2.y, 4)],
            }
        else:
            best_inter_net_mm = None
            tight_pt = None

        best_any_mm = best_any[0] if best_any is not None else best_inter_net_mm
        if best_inter_net_mm is not None:
            if global_min_inter_net_mm is None or best_inter_net_mm < global_min_inter_net_mm:
                global_min_inter_net_mm = best_inter_net_mm
            if tight_pt is not None:
                hotspots.append(
                    {
                        "x_mm": tight_pt["x_mm"],
                        "y_mm": tight_pt["y_mm"],
                        "fail": best_inter_net_mm < min_clearance_mm - 1e-6,
                        "label": f"{ln}: {best_inter_net_mm:.3f}mm ({best_inter_net_mm * MIL_PER_MM:.1f}mil)",
                    }
                )
        if best_any_mm is not None and (global_min_any_mm is None or best_any_mm < global_min_any_mm):
            global_min_any_mm = best_any_mm

        violations.sort(key=lambda v: v["clearance_mm"])
        layer_clearances[ln] = {
            "island_count": n_isl,
            "min_inter_net_mm": round(best_inter_net_mm, 4) if best_inter_net_mm is not None else None,
            "min_inter_net_mil": round(best_inter_net_mm * MIL_PER_MM, 2) if best_inter_net_mm is not None else None,
            "min_any_island_mm": round(best_any_mm, 4) if best_any_mm is not None else None,
            "min_any_island_mil": round(best_any_mm * MIL_PER_MM, 2) if best_any_mm is not None else None,
            "tightest_point_mm": tight_pt,
            "violation_count": len([v for v in violations if not v["same_net"]]),
            "violations": violations[:10],
        }

    # NPTH-to-copper clearance
    min_npth_cu_mm: float | None = None
    npth_violations: list[dict[str, Any]] = []
    for d in npth_drills:
        hgeom = d.geometry()
        for ln in copper_layers:
            if ln not in trees:
                continue
            cands = trees[ln].query(hgeom, predicate="dwithin", distance=max(min_npth_clearance_mm * 2.0, 1.0))
            if len(cands) == 0:
                nn = trees[ln].nearest(hgeom)
                cands = [int(nn)] if nn is not None else []
            for idx in cands:
                dist = float(hgeom.distance(copper_islands[ln][int(idx)]))
                if min_npth_cu_mm is None or dist < min_npth_cu_mm:
                    min_npth_cu_mm = dist
                if dist < min_npth_clearance_mm - 1e-6:
                    npth_violations.append(
                        {
                            "layer": ln,
                            "x_mm": round(d.x, 4),
                            "y_mm": round(d.y, 4),
                            "drill_mm": round(d.diameter_mm, 4),
                            "clearance_mm": round(dist, 4),
                        }
                    )

    # Board outline dimensions & edge-to-copper / drill-to-edge clearance
    board_info: dict[str, Any] = {"detected": outline_poly is not None}
    min_edge_cu_mm: float | None = None
    min_edge_cu_loc: dict[str, Any] | None = None
    min_edge_drill_mm: float | None = None

    if outline_poly is not None:
        minx, miny, maxx, maxy = outline_poly.bounds
        board_info.update(
            {
                "width_mm": round(maxx - minx, 3),
                "height_mm": round(maxy - miny, 3),
                "area_mm2": round(outline_poly.area, 2),
                "bounds_mm": [round(minx, 3), round(miny, 3), round(maxx, 3), round(maxy, 3)],
            }
        )
        edge_bnd = outline_poly.boundary
        for ln in copper_layers:
            for isl in copper_islands[ln]:
                d_edge = float(isl.distance(edge_bnd))
                if min_edge_cu_mm is None or d_edge < min_edge_cu_mm:
                    p1, _ = nearest_points(isl, edge_bnd)
                    min_edge_cu_mm = d_edge
                    min_edge_cu_loc = {"layer": ln, "x_mm": round(p1.x, 4), "y_mm": round(p1.y, 4), "clearance_mm": round(d_edge, 4)}
        for d in drills:
            d_edge = float(d.geometry().distance(edge_bnd))
            if min_edge_drill_mm is None or d_edge < min_edge_drill_mm:
                min_edge_drill_mm = d_edge

    # Paste-to-pad sanity (F_Paste vs F_Cu, B_Paste vs B_Cu)
    paste_report: dict[str, Any] = {}
    paste_outside_total = 0
    for paste_name, cu_name in (("F_Paste", "F_Cu"), ("B_Paste", "B_Cu")):
        if paste_name not in paste_geoms:
            continue
        p_polys = _extract_polygons(paste_geoms[paste_name])
        cu_tree = trees.get(cu_name)
        outside: list[dict[str, Any]] = []
        for pp in p_polys:
            if cu_tree is None:
                ov = 0.0
            else:
                hits_idx = cu_tree.query(pp, predicate="intersects")
                ov_area = sum(pp.intersection(copper_islands[cu_name][int(i)]).area for i in hits_idx)
                ov = ov_area / max(1e-9, pp.area)
            if ov < 0.85:
                c = pp.centroid
                outside.append({"x_mm": round(c.x, 4), "y_mm": round(c.y, 4), "copper_overlap_pct": round(ov * 100.0, 1)})
        paste_outside_total += len(outside)
        paste_report[paste_name] = {
            "aperture_count": len(p_polys),
            "outside_copper_count": len(outside),
            "outside_samples": outside[:10],
        }

    # Assemble structured PASS / WARN / FAIL gates
    gates: dict[str, dict[str, Any]] = {}

    if global_min_inter_net_mm is None:
        gates["copper_clearance"] = {
            "status": "WARN",
            "value_mm": None,
            "threshold_mm": min_clearance_mm,
            "detail": "Fewer than 2 distinct electrical nets found",
        }
    else:
        ok_clr = global_min_inter_net_mm >= min_clearance_mm - 1e-6
        gates["copper_clearance"] = {
            "status": "PASS" if ok_clr else "FAIL",
            "value_mm": round(global_min_inter_net_mm, 4),
            "value_mil": round(global_min_inter_net_mm * MIL_PER_MM, 2),
            "threshold_mm": min_clearance_mm,
            "detail": f"min inter-net {global_min_inter_net_mm:.4f} mm ({global_min_inter_net_mm * MIL_PER_MM:.2f} mil), {len(all_violations)} violation(s)",
        }

    min_d_mm = min((d.diameter_mm for d in drills), default=None)
    if min_d_mm is not None:
        gates["min_drill_diameter"] = {
            "status": "PASS" if min_d_mm >= min_drill_mm - 1e-6 else "FAIL",
            "value_mm": round(min_d_mm, 4),
            "threshold_mm": min_drill_mm,
            "detail": f"min drill {min_d_mm:.3f} mm across {len(drills)} hits ({len(pth_drills)} PTH, {len(npth_drills)} NPTH)",
        }

    if min_annular_mm is not None:
        tol = 1e-3  # 1 micron polygon chord tolerance
        ar_status = "FAIL" if (annular_breakouts or min_annular_mm + tol < min_annular_ring_mm * 0.75) else (
            "WARN" if min_annular_mm + tol < min_annular_ring_mm else "PASS"
        )
        gates["annular_ring"] = {
            "status": ar_status,
            "value_mm": round(min_annular_mm, 4),
            "threshold_mm": min_annular_ring_mm,
            "detail": f"min annular ring {min_annular_mm:.4f} mm, {len(annular_breakouts)} breakout(s)",
        }

    if npth_drills:
        npth_fail = any(v["clearance_mm"] <= 1e-5 for v in npth_violations)
        npth_status = "FAIL" if npth_fail else ("WARN" if npth_violations else "PASS")
        gates["npth_clearance"] = {
            "status": npth_status,
            "value_mm": round(min_npth_cu_mm, 4) if min_npth_cu_mm is not None else None,
            "threshold_mm": min_npth_clearance_mm,
            "detail": f"min NPTH-to-copper {min_npth_cu_mm:.4f} mm" if min_npth_cu_mm is not None else "no copper",
        }

    if min_edge_cu_mm is not None:
        edge_status = "FAIL" if min_edge_cu_mm <= 1e-5 else ("WARN" if min_edge_cu_mm < min_edge_clearance_mm else "PASS")
        gates["edge_clearance"] = {
            "status": edge_status,
            "value_mm": round(min_edge_cu_mm, 4),
            "threshold_mm": min_edge_clearance_mm,
            "detail": f"min edge-to-copper {min_edge_cu_mm:.4f} mm at {min_edge_cu_loc['layer']} ({min_edge_cu_loc['x_mm']}, {min_edge_cu_loc['y_mm']})",
        }

    if paste_report:
        gates["paste_to_pad"] = {
            "status": "PASS" if paste_outside_total == 0 else "WARN",
            "value": paste_outside_total,
            "threshold": "0 paste apertures outside copper",
            "detail": "all paste apertures land on copper pads" if paste_outside_total == 0 else f"{paste_outside_total} paste polygon(s) outside copper",
        }

    statuses = {g["status"] for g in gates.values()}
    overall = "FAIL" if "FAIL" in statuses else ("WARN" if "WARN" in statuses else "PASS")

    if render_path:
        _render_overview(render_path, outline_poly, copper_islands, drills, hotspots)

    return {
        "input": os.path.abspath(path),
        "overall_status": overall,
        "board": board_info,
        "layers": inventory,
        "copper_layers": copper_layers,
        "connected_nets": connected_net_count,
        "total_copper_islands": total_nodes,
        "drills": {
            "total": len(drills),
            "pth": len(pth_drills),
            "npth": len(npth_drills),
            "slots": sum(1 for d in drills if d.is_slot),
            "unpadded_pth": unpadded_pth_count,
            "min_diameter_mm": round(min_d_mm, 4) if min_d_mm is not None else None,
            "min_annular_ring_mm": round(min_annular_mm, 4) if min_annular_mm is not None else None,
            "min_annular_location": min_annular_loc,
            "annular_breakouts": annular_breakouts[:10],
            "min_npth_copper_clearance_mm": round(min_npth_cu_mm, 4) if min_npth_cu_mm is not None else None,
            "min_drill_edge_clearance_mm": round(min_edge_drill_mm, 4) if min_edge_drill_mm is not None else None,
        },
        "clearances": {
            "min_inter_net_mm": round(global_min_inter_net_mm, 4) if global_min_inter_net_mm is not None else None,
            "min_inter_net_mil": round(global_min_inter_net_mm * MIL_PER_MM, 2) if global_min_inter_net_mm is not None else None,
            "min_any_island_mm": round(global_min_any_mm, 4) if global_min_any_mm is not None else None,
            "min_edge_copper_mm": round(min_edge_cu_mm, 4) if min_edge_cu_mm is not None else None,
            "min_edge_copper_location": min_edge_cu_loc,
            "per_layer": layer_clearances,
        },
        "paste": paste_report,
        "gates": gates,
        "render_path": os.path.abspath(render_path) if render_path else None,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="gerber-check", description="Independent RS-274X + Excellon PCB Gerber verifier.")
    ap.add_argument("input", help="Path to a .gerbers.zip archive or directory of Gerber/Excellon files.")
    ap.add_argument("--min-clearance-mm", type=float, default=0.127, help="Minimum inter-net copper clearance in mm (default 0.127 = 5 mil).")
    ap.add_argument("--min-edge-mm", type=float, default=0.25, help="Edge-to-copper warning clearance in mm (default 0.25).")
    ap.add_argument("--min-annular-mm", type=float, default=0.10, help="Minimum PTH annular ring in mm (default 0.10).")
    ap.add_argument("--min-npth-mm", type=float, default=0.20, help="Minimum NPTH-to-copper clearance in mm (default 0.20).")
    ap.add_argument("--min-drill-mm", type=float, default=0.15, help="Minimum drill diameter in mm (default 0.15).")
    ap.add_argument("--render", help="Optional overview image path (.png or .svg).")
    ap.add_argument("--json", action="store_true", help="Emit full JSON report to stdout.")
    ap.add_argument("--fail-on-warn", action="store_true", help="Exit 1 on WARN as well as FAIL.")
    args = ap.parse_args(argv)

    rep = check_gerbers(
        args.input,
        min_clearance_mm=args.min_clearance_mm,
        min_edge_clearance_mm=args.min_edge_mm,
        min_annular_ring_mm=args.min_annular_mm,
        min_npth_clearance_mm=args.min_npth_mm,
        min_drill_mm=args.min_drill_mm,
        render_path=args.render,
    )

    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        b = rep["board"]
        dim_str = f"{b['width_mm']:.2f} x {b['height_mm']:.2f} mm" if b.get("detected") else "outline not found"
        print(f"=== PCB GERBER CHECK: {rep['overall_status']} ({os.path.basename(args.input)}) ===")
        print(
            f"  Board: {dim_str}  |  Copper layers: {', '.join(rep['copper_layers'])}  |  "
            f"Connected nets: {rep['connected_nets']} ({rep['total_copper_islands']} islands)"
        )
        dr = rep["drills"]
        print(
            f"  Drills: {dr['total']} ({dr['pth']} PTH, {dr['npth']} NPTH, {dr['slots']} slots)  |  "
            f"Min drill: {dr['min_diameter_mm']} mm  |  Min annular: {dr['min_annular_ring_mm']} mm"
        )
        print("  Per-layer inter-net clearance:")
        for ln, lc in rep["clearances"]["per_layer"].items():
            if lc["min_inter_net_mm"] is not None:
                tp = lc["tightest_point_mm"]
                loc = f"@ ({tp['x_mm']:.2f}, {tp['y_mm']:.2f}) mm" if tp else ""
                print(
                    f"    {ln:8s} islands={lc['island_count']:4d}  min={lc['min_inter_net_mm']:.4f} mm ({lc['min_inter_net_mil']:.2f} mil) {loc}"
                )
            else:
                print(f"    {ln:8s} islands={lc['island_count']:4d}  min=N/A")
        print("  Gates:")
        for gname, g in rep["gates"].items():
            print(f"    [{g['status']:4s}] {gname:20s} {g['detail']}")
        if rep["render_path"]:
            print(f"  Overview render: {rep['render_path']}")

    if rep["overall_status"] == "FAIL":
        return 1
    if args.fail_on_warn and rep["overall_status"] == "WARN":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
