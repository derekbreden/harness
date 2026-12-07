#!/usr/bin/env python3
"""RS-274X Gerber parser: dark-minus-clear Shapely geometry in mm, plus every construct it could not interpret."""

from __future__ import annotations

import bisect
import math
import re
from dataclasses import dataclass
from typing import Any

from shapely.affinity import rotate, translate
from shapely.geometry import LineString, MultiLineString, Point, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

# Largest distance allowed between a drawn curve (arc, circle, round cap) and its polygon approximation.
CHORD_TOL_MM = 0.0005
MAX_REPORTED_ISSUES = 40
MAX_SR_COPIES = 10000
ARC_ENDPOINT_TOL_MM = 0.05


def quad_segs_for(radius_mm: float, floor: int = 8) -> int:
    """Segments per quarter circle that keep a polygon within CHORD_TOL_MM of a circle of this radius."""
    if radius_mm <= CHORD_TOL_MM:
        return floor
    step = 2.0 * math.acos(1.0 - CHORD_TOL_MM / radius_mm)
    return max(floor, min(512, int(math.ceil((math.pi / 2.0) / step))))


def arc_steps(radius_mm: float, sweep_rad: float) -> int:
    """Chord count for an arc so no chord strays more than CHORD_TOL_MM from the true arc."""
    if radius_mm <= CHORD_TOL_MM:
        return 4
    step = 2.0 * math.acos(1.0 - CHORD_TOL_MM / radius_mm)
    return max(4, min(4096, int(math.ceil(abs(sweep_rad) / step))))


def circle_polygon(cx: float, cy: float, radius_mm: float) -> BaseGeometry:
    return Point(cx, cy).buffer(max(1e-5, radius_mm), quad_segs=quad_segs_for(radius_mm, floor=24))


@dataclass
class Aperture:
    kind: str  # "C", "R", "O", "P", "M"
    geom: BaseGeometry
    diameter_mm: float | None = None
    has_hole: bool = False
    problem: str | None = None

    @property
    def convex(self) -> bool:
        return self.geom.is_empty or abs(self.geom.convex_hull.area - self.geom.area) <= 1e-9 + 1e-9 * self.geom.area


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
            raise ValueError(f"unexpected character {c!r} in macro expression {expr!r}")
        return toks

    def parse(self) -> float:
        if not self.tokens:
            raise ValueError("empty macro expression")
        val = self._parse_add()
        if self.pos != len(self.tokens):
            raise ValueError(f"trailing macro tokens: {self.tokens[self.pos:]}")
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
            if op == "*":
                val = val * rhs
            else:
                if abs(rhs) < 1e-15:
                    raise ValueError("division by zero in macro expression")
                val = val / rhs
        return val

    def _parse_unary(self) -> float:
        if self.pos < len(self.tokens) and self.tokens[self.pos] in ("+", "-"):
            op = self.tokens[self.pos]
            self.pos += 1
            v = self._parse_unary()
            return -v if op == "-" else v
        return self._parse_atom()

    def _parse_atom(self) -> float:
        if self.pos >= len(self.tokens):
            raise ValueError("macro expression ends early")
        tok = self.tokens[self.pos]
        if tok == "(":
            self.pos += 1
            val = self._parse_add()
            if self.pos >= len(self.tokens) or self.tokens[self.pos] != ")":
                raise ValueError("unclosed parenthesis in macro expression")
            self.pos += 1
            return val
        self.pos += 1
        if tok.startswith("$"):
            return self.params.get(int(tok[1:]), 0.0)
        return float(tok)


def _eval_macro_expr(expr: str, params: dict[int, float]) -> float:
    return _MacroExprParser(expr, params).parse()


def _vector_line(vals: list[float], unit_scale: float) -> BaseGeometry | None:
    # exp, width, x1, y1, x2, y2, rot (flat butt caps)
    w = vals[1] * unit_scale
    x1, y1 = vals[2] * unit_scale, vals[3] * unit_scale
    x2, y2 = vals[4] * unit_scale, vals[5] * unit_scale
    rot = vals[6] if len(vals) >= 7 else 0.0
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy)
    if length <= 1e-9 or w <= 1e-9:
        return None
    ux, uy = -dy / length * (w / 2.0), dx / length * (w / 2.0)
    shape: BaseGeometry = Polygon([(x1 + ux, y1 + uy), (x2 + ux, y2 + uy), (x2 - ux, y2 - uy), (x1 - ux, y1 - uy)])
    return rotate(shape, rot, origin=(0.0, 0.0)) if abs(rot) > 1e-9 else shape


def build_macro_aperture(body_blocks: list[str], arg_vals: list[float], unit_scale: float) -> tuple[BaseGeometry, list[str]]:
    """Return (geometry, problems). Any primitive that is not implemented is named in problems."""
    params = {i + 1: v for i, v in enumerate(arg_vals)}
    geom: BaseGeometry | None = None
    problems: list[str] = []

    for raw in body_blocks:
        # tscircuit omits '*' after some '0 comment' lines; drop every comment subline of the block.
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
            shape = circle_polygon(cx, cy, dia / 2.0)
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
        elif prim == 7:
            # Thermal: cx, cy, outer dia, inner dia, gap, rot (always exposed)
            cx, cy = vals[0] * unit_scale, vals[1] * unit_scale
            outer, inner, gap = vals[2] * unit_scale, vals[3] * unit_scale, vals[4] * unit_scale
            rot = vals[5] if len(vals) >= 6 else 0.0
            ring = circle_polygon(cx, cy, outer / 2.0).difference(circle_polygon(cx, cy, inner / 2.0))
            bars = box(cx - outer, cy - gap / 2.0, cx + outer, cy + gap / 2.0).union(
                box(cx - gap / 2.0, cy - outer, cx + gap / 2.0, cy + outer)
            )
            shape = ring.difference(bars)
            if abs(rot) > 1e-9:
                shape = rotate(shape, rot, origin=(0.0, 0.0))
            exposure = 1
        elif prim in (2, 20):
            # Vector line (2 is the deprecated spelling of 20)
            shape = _vector_line(vals, unit_scale)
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
        else:
            problems.append(f"macro primitive {prim} is not implemented")
            continue

        if shape is None or shape.is_empty:
            continue
        if exposure == 1:
            geom = shape if geom is None else unary_union([geom, shape])
        elif geom is not None:
            geom = geom.difference(shape)

    return (geom if geom is not None else Polygon()), problems


def build_standard_aperture(shape_type: str, params: list[float], unit_scale: float) -> Aperture:
    s = [p * unit_scale for p in params]
    needed = {"C": 1, "R": 2, "O": 2, "P": 2}[shape_type]
    if len(params) < needed:
        return Aperture(shape_type, Polygon(), problem=f"standard aperture {shape_type} needs {needed} parameter(s), got {len(params)}")
    round_hole_at = {"C": 1, "R": 2, "O": 2, "P": 3}[shape_type]
    problem = None
    if len(params) > round_hole_at + 1:
        problem = "rectangular aperture hole (deprecated) is not implemented"
    hole_d = s[round_hole_at] if len(s) > round_hole_at else 0.0
    dia: float | None = None

    if shape_type == "C":
        dia = s[0]
        g: BaseGeometry = circle_polygon(0.0, 0.0, dia / 2.0) if dia > 1e-9 else Polygon()
    elif shape_type == "R":
        g = box(-s[0] / 2.0, -s[1] / 2.0, s[0] / 2.0, s[1] / 2.0)
    elif shape_type == "O":
        w, h = s[0], s[1]
        if abs(w - h) < 1e-6:
            g = circle_polygon(0.0, 0.0, w / 2.0)
        elif w > h:
            half = (w - h) / 2.0
            g = LineString([(-half, 0.0), (half, 0.0)]).buffer(h / 2.0, cap_style=1, quad_segs=quad_segs_for(h / 2.0, floor=16))
        else:
            half = (h - w) / 2.0
            g = LineString([(0.0, -half), (0.0, half)]).buffer(w / 2.0, cap_style=1, quad_segs=quad_segs_for(w / 2.0, floor=16))
    else:  # "P"
        n_verts = max(3, int(round(params[1])))
        rot = params[2] if len(params) >= 3 else 0.0
        r = s[0] / 2.0
        g = Polygon([(r * math.cos(2.0 * math.pi * k / n_verts), r * math.sin(2.0 * math.pi * k / n_verts)) for k in range(n_verts)])
        if abs(rot) > 1e-9:
            g = rotate(g, rot, origin=(0.0, 0.0))

    has_hole = hole_d > 1e-5
    if has_hole:
        g = g.difference(circle_polygon(0.0, 0.0, hole_d / 2.0))
    return Aperture(shape_type, g, diameter_mm=dia, has_hole=has_hole, problem=problem)


def _decode_gerber_coord(raw: str, int_digits: int, dec_digits: int, zero_omission: str, unit_scale: float) -> float:
    if "." in raw:
        return float(raw) * unit_scale
    sign = -1.0 if raw.startswith("-") else 1.0
    digits = raw.lstrip("+-")
    if zero_omission == "T":
        digits = digits.ljust(int_digits + dec_digits, "0")
    return sign * (int(digits) / (10.0**dec_digits)) * unit_scale


def interpolate_arc(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    iv: float,
    jv: float,
    cw: bool,
    multi_quadrant: bool,
) -> tuple[list[tuple[float, float]], str | None]:
    """Return (points after the start point, problem). The last point is always the exact end point."""
    if multi_quadrant:
        cx, cy = x0 + iv, y0 + jv
    else:
        # Single-quadrant G74: I, J are unsigned magnitudes; pick the centre whose sweep is <= 90 degrees.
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
    same_pt = math.hypot(x1 - x0, y1 - y0) < 1e-6
    if r < 1e-9:
        return [(x1, y1)], (None if same_pt else "arc with zero radius (no I/J offset)")
    problem = None
    deviation = abs(r - math.hypot(x1 - cx, y1 - cy))
    if deviation > max(ARC_ENDPOINT_TOL_MM, 0.02 * r):
        problem = f"arc end point is {deviation:.3f} mm off the circle its centre defines"
    a0 = math.atan2(y0 - cy, x0 - cx)
    a1 = math.atan2(y1 - cy, x1 - cx)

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

    steps = arc_steps(r, sweep)
    pts: list[tuple[float, float]] = []
    for k in range(1, steps):
        ang = a0 + sweep * (k / float(steps))
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    pts.append((x1, y1))
    return pts, problem


_TOKEN_RE = re.compile(r"%([^%]*)%|([^%*]+)\*")
_FS_RE = re.compile(r"FS([LT])([AI])X(\d)(\d)Y(\d)(\d)")
_AD_RE = re.compile(r"ADD(\d+)([A-Za-z_.$][A-Za-z0-9_.$]*)(?:,(.*))?")
_NUM = r"[+-]?(?:\d+\.?\d*|\.\d+)"
_SR_RE = re.compile(rf"SR(?:X(\d+)Y(\d+)I({_NUM})J({_NUM}))?")
_STD_RE = re.compile(rf"(?:X({_NUM}))?(?:Y({_NUM}))?(?:I({_NUM}))?(?:J({_NUM}))?(?:D0*(\d+))?")
_AB_VALUES_RE = re.compile(rf"[AB]({_NUM})")


def parse_gerber(text: str, *, collect_centerlines: bool = False) -> dict[str, Any]:
    """Parse one RS-274X file.

    Returns geometry in mm and `unsupported`: every command, primitive, aperture reference, or structural
    problem the parser could not honour, each with its line number. Callers must treat a non-empty list as
    "this layer was not fully understood".
    """
    unit_scale = 1.0
    int_x, dec_x = 4, 6
    int_y, dec_y = 4, 6
    zero_omission = "L"
    incremental = False
    saw_fs = False
    saw_units = False
    saw_end = False

    macros: dict[str, list[str]] = {}
    apertures: dict[int, Aperture] = {}
    cur_ap: int | None = None
    polarity = "D"
    interp = 1
    multi_quad = True
    in_region = False
    region_contour: list[tuple[float, float]] = []
    region_start_pos = 0
    region_contours: list[tuple[int, list[tuple[float, float]]]] = []

    cx, cy = 0.0, 0.0
    last_op: str | None = None

    layer_geom: BaseGeometry | None = None
    batch_polys: list[BaseGeometry] = []
    batch_circle_lines: dict[float, list[list[tuple[float, float]]]] = {}
    raw_centerlines: list[LineString] = []
    raw_regions: list[BaseGeometry] = []
    file_function = ""
    sr: dict[str, Any] | None = None

    issues: list[dict[str, Any]] = []
    issue_count = 0
    flagged_once: set[str] = set()
    line_starts = [0] + [m.end() for m in re.finditer(r"\n", text)]

    def _flag(pos: int, command: str, reason: str, once_key: str | None = None) -> None:
        nonlocal issue_count
        if once_key is not None:
            if once_key in flagged_once:
                return
            flagged_once.add(once_key)
        issue_count += 1
        if len(issues) < MAX_REPORTED_ISSUES:
            issues.append(
                {
                    "line": bisect.bisect_right(line_starts, max(0, min(pos, len(text)))),
                    "command": " ".join(command.split())[:80],
                    "reason": reason,
                }
            )

    def _apply(pol: str, geom: BaseGeometry) -> None:
        nonlocal layer_geom
        if pol == "D":
            layer_geom = geom if layer_geom is None else unary_union([layer_geom, geom])
        elif layer_geom is not None:
            layer_geom = layer_geom.difference(geom)

    def _flush_batch(pol: str) -> None:
        geoms: list[BaseGeometry] = list(batch_polys)
        for dia, polylines in batch_circle_lines.items():
            if not polylines:
                continue
            r = max(1e-5, dia / 2.0)
            geoms.append(MultiLineString(polylines).buffer(r, cap_style=1, join_style=1, quad_segs=quad_segs_for(r)))
        batch_polys.clear()
        batch_circle_lines.clear()
        if not geoms:
            return
        u = unary_union(geoms)
        if u.is_empty:
            return
        if sr is not None:
            sr["ops"].append((pol, u))
        else:
            _apply(pol, u)

    def _close_sr() -> None:
        nonlocal sr
        if sr is None:
            return
        _flush_batch(polarity)
        block, sr = sr, None
        for ix in range(block["nx"]):
            for iy in range(block["ny"]):
                for pol, g in block["ops"]:
                    moved = g if (ix == 0 and iy == 0) else translate(g, xoff=ix * block["di"], yoff=iy * block["dj"])
                    _apply(pol, moved)

    def _aperture(pos: int, cmd: str) -> Aperture | None:
        if cur_ap is None:
            _flag(pos, cmd, "draw or flash with no aperture selected")
            return None
        ap = apertures.get(cur_ap)
        if ap is None:
            _flag(pos, cmd, f"aperture D{cur_ap} is used but never defined", once_key=f"undefined-{cur_ap}")
            return None
        if ap.problem:
            _flag(pos, cmd, f"aperture D{cur_ap}: {ap.problem}", once_key=f"problem-{cur_ap}")
        return ap

    def _emit_stroke(pos: int, cmd: str, pts: list[tuple[float, float]]) -> None:
        if len(pts) < 2:
            return
        if collect_centerlines:
            raw_centerlines.append(LineString(pts))
        ap = _aperture(pos, cmd)
        if ap is None or ap.geom.is_empty:
            return
        if ap.has_hole:
            _flag(pos, cmd, f"draw with holed aperture D{cur_ap} is not implemented", once_key=f"holed-draw-{cur_ap}")
        if ap.kind == "C" and ap.diameter_mm is not None:
            if ap.diameter_mm > 1e-6:
                batch_circle_lines.setdefault(round(ap.diameter_mm, 6), []).append(pts)
            return
        if not ap.convex:
            _flag(pos, cmd, f"draw with non-convex aperture D{cur_ap} is not implemented", once_key=f"concave-draw-{cur_ap}")
        for p0, p1 in zip(pts[:-1], pts[1:]):
            s0 = translate(ap.geom, xoff=p0[0], yoff=p0[1])
            s1 = translate(ap.geom, xoff=p1[0], yoff=p1[1])
            batch_polys.append(unary_union([s0, s1]).convex_hull)

    def _close_region_contour() -> None:
        nonlocal region_contour
        if len(region_contour) >= 3:
            region_contours.append((region_start_pos, region_contour))
        elif len(region_contour) == 2:
            _flag(region_start_pos, "G36", "region contour with fewer than 3 points")
        region_contour = []

    def _flush_region() -> None:
        _close_region_contour()
        for cpos, pts in region_contours:
            if math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) > 1e-4:
                _flag(cpos, "G36", "region contour is not closed")
            closed = pts + [pts[0]]
            shoelace = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(closed[:-1], closed[1:]))) / 2.0
            poly: BaseGeometry = Polygon(pts)
            if not poly.is_valid:
                poly = poly.buffer(0)
            if abs(poly.area - shoelace) > 1e-6 + 1e-6 * shoelace:
                _flag(cpos, "G36", "self-intersecting region contour (area is ambiguous)")
            if not poly.is_empty and poly.area > 0:
                batch_polys.append(poly)
                if collect_centerlines:
                    raw_regions.append(poly)
        region_contours.clear()

    last_end = 0
    for m in _TOKEN_RE.finditer(text):
        gap = text[last_end : m.start()]
        if gap.strip():
            _flag(last_end + len(gap) - len(gap.lstrip()), gap.strip(), "text outside any command")
        last_end = m.end()
        pos = m.start()
        ext_blk, std_cmd = m.group(1), m.group(2)

        if ext_blk is not None:
            ext = ext_blk.strip()
            if ext.startswith("AM"):
                parts = [p.strip() for p in ext.split("*") if p.strip()]
                macros[parts[0][2:].strip()] = parts[1:]
                continue
            for sub in [p.strip() for p in ext.split("*") if p.strip()]:
                code = sub[:2]
                if code in ("TF", "TA", "TO", "TD"):
                    if sub.startswith("TF.FileFunction,"):
                        file_function = sub[len("TF.FileFunction,") :]
                    elif sub.startswith("TF.FilePolarity,") and "negative" in sub.lower():
                        _flag(pos, sub, "negative-polarity layer is not implemented")
                elif code == "MO":
                    if sub == "MOIN":
                        unit_scale, saw_units = 25.4, True
                    elif sub == "MOMM":
                        unit_scale, saw_units = 1.0, True
                    else:
                        _flag(pos, sub, "unknown unit statement")
                elif code == "FS":
                    mf = _FS_RE.fullmatch(sub)
                    if mf:
                        saw_fs = True
                        zero_omission = mf.group(1)
                        incremental = mf.group(2) == "I"
                        int_x, dec_x = int(mf.group(3)), int(mf.group(4))
                        int_y, dec_y = int(mf.group(5)), int(mf.group(6))
                    else:
                        _flag(pos, sub, "format statement is not in the %FS[LT][AI]XnnYnn% form")
                elif code == "LP":
                    if sub in ("LPD", "LPC"):
                        if polarity != sub[2]:
                            _flush_batch(polarity)
                            polarity = sub[2]
                    else:
                        _flag(pos, sub, "unknown polarity statement")
                elif code == "AD":
                    ma = _AD_RE.fullmatch(sub)
                    if not ma or int(ma.group(1)) < 10:
                        _flag(pos, sub, "malformed aperture definition")
                        continue
                    if not saw_units:
                        _flag(pos, sub, "aperture defined before any unit statement (assumed mm)", once_key="no-units")
                    dcode = int(ma.group(1))
                    tname = ma.group(2).strip()
                    try:
                        pvals = [float(x) for x in ma.group(3).split("X") if x] if ma.group(3) else []
                    except ValueError:
                        _flag(pos, sub, "aperture parameters are not numbers")
                        apertures[dcode] = Aperture("?", Polygon(), problem="unreadable aperture parameters")
                        continue
                    if tname in macros:
                        try:
                            mg, problems = build_macro_aperture(macros[tname], pvals, unit_scale)
                        except (ValueError, IndexError) as exc:
                            mg, problems = Polygon(), [f"macro {tname} could not be evaluated ({exc})"]
                        apertures[dcode] = Aperture("M", mg, problem="; ".join(problems) or None)
                    elif tname in ("C", "R", "O", "P"):
                        apertures[dcode] = build_standard_aperture(tname, pvals, unit_scale)
                    else:
                        _flag(pos, sub, f"aperture D{dcode} names undefined macro {tname!r}")
                        apertures[dcode] = Aperture("?", Polygon(), problem=f"undefined macro {tname!r}")
                elif code == "SR":
                    ms = _SR_RE.fullmatch(sub)
                    if not ms:
                        _flag(pos, sub, "malformed step-and-repeat statement")
                        continue
                    _close_sr()
                    if ms.group(1) is not None:
                        nx, ny = int(ms.group(1)), int(ms.group(2))
                        if nx < 1 or ny < 1 or nx * ny > MAX_SR_COPIES:
                            _flag(pos, sub, "step-and-repeat count out of range")
                        elif nx * ny > 1:
                            _flush_batch(polarity)
                            sr = {"nx": nx, "ny": ny, "di": float(ms.group(3)) * unit_scale, "dj": float(ms.group(4)) * unit_scale, "ops": []}
                elif code in ("LN", "IN"):
                    pass
                elif code == "IP":
                    if sub != "IPPOS":
                        _flag(pos, sub, "negative image polarity is not implemented")
                elif code == "LM":
                    if sub != "LMN":
                        _flag(pos, sub, "load mirroring is not implemented")
                elif code in ("LR", "LS"):
                    try:
                        neutral = float(sub[2:]) == (0.0 if code == "LR" else 1.0)
                    except ValueError:
                        neutral = False
                    if not neutral:
                        _flag(pos, sub, "load rotation is not implemented" if code == "LR" else "load scaling is not implemented")
                elif code == "AS":
                    if sub != "ASAXBY":
                        _flag(pos, sub, "axis swap is not implemented")
                elif code in ("IR", "MI", "OF", "SF"):
                    neutral_value = 1.0 if code == "SF" else 0.0
                    vals = [float(v) for v in _AB_VALUES_RE.findall(sub[2:])] if code != "IR" else None
                    try:
                        neutral = (float(sub[2:]) == 0.0) if code == "IR" else all(v == neutral_value for v in vals or [])
                    except ValueError:
                        neutral = False
                    if not neutral:
                        _flag(pos, sub, f"deprecated image transform %{code}% is not implemented")
                elif code == "AB":
                    _flag(pos, sub, "block apertures are not implemented")
                else:
                    _flag(pos, sub, "unknown extended command")
            continue

        cmd_raw = std_cmd.strip()
        if not cmd_raw or re.match(r"G0*4(?!\d)", cmd_raw):
            continue
        cmd = re.sub(r"\s+", "", cmd_raw)
        if cmd in ("M02", "M2", "M00", "M0"):
            saw_end = True
            break
        if cmd in ("M01", "M1"):
            continue

        while True:
            gm = re.match(r"G(\d{1,2})", cmd)
            if not gm:
                break
            g = int(gm.group(1))
            cmd = cmd[gm.end() :]
            if g in (1, 2, 3):
                interp = g
            elif g == 36:
                if in_region:
                    _flag(pos, cmd_raw, "G36 inside an open region")
                in_region = True
                region_contour = []
                region_contours = []
                region_start_pos = pos
            elif g == 37:
                if in_region:
                    _flush_region()
                    in_region = False
                else:
                    _flag(pos, cmd_raw, "G37 without an open region")
            elif g == 74:
                multi_quad = False
            elif g == 75:
                multi_quad = True
            elif g == 70:
                unit_scale, saw_units = 25.4, True
            elif g == 71:
                unit_scale, saw_units = 1.0, True
            elif g == 90:
                incremental = False
            elif g == 91:
                incremental = True
            elif g in (54, 55):
                pass
            else:
                _flag(pos, cmd_raw, f"G{g:02d} is not implemented")

        if not cmd:
            continue
        mo = _STD_RE.fullmatch(cmd)
        if not mo:
            _flag(pos, cmd_raw, "unrecognised command")
            continue
        x_raw, y_raw, i_raw, j_raw, d_raw = mo.groups()
        has_coords = any(v is not None for v in (x_raw, y_raw, i_raw, j_raw))
        if d_raw is not None:
            dcode = int(d_raw)
            if dcode >= 10:
                if has_coords:
                    _flag(pos, cmd_raw, "coordinates on an aperture-select command")
                cur_ap = dcode
                continue
            if dcode not in (1, 2, 3):
                _flag(pos, cmd_raw, f"D{dcode:02d} is not an operation code")
                continue
            op = f"D0{dcode}"
            last_op = op
        else:
            if last_op is None:
                _flag(pos, cmd_raw, "coordinates with no operation code")
                continue
            op = last_op

        if has_coords:
            if not saw_fs:
                _flag(pos, cmd_raw, "coordinates before any %FS% format statement (assumed 4.6)", once_key="no-fs")
            if not saw_units:
                _flag(pos, cmd_raw, "coordinates before any unit statement (assumed mm)", once_key="no-units")
        for raw, limit in ((x_raw, int_x + dec_x), (y_raw, int_y + dec_y), (i_raw, int_x + dec_x), (j_raw, int_y + dec_y)):
            if raw is not None and "." not in raw and len(raw.lstrip("+-")) > limit:
                _flag(pos, cmd_raw, f"coordinate has more than the {limit} digits the format statement allows")
        nx, ny = cx, cy
        if x_raw is not None:
            vx = _decode_gerber_coord(x_raw, int_x, dec_x, zero_omission, unit_scale)
            nx = (cx + vx) if incremental else vx
        if y_raw is not None:
            vy = _decode_gerber_coord(y_raw, int_y, dec_y, zero_omission, unit_scale)
            ny = (cy + vy) if incremental else vy
        iv = _decode_gerber_coord(i_raw, int_x, dec_x, zero_omission, unit_scale) if i_raw is not None else 0.0
        jv = _decode_gerber_coord(j_raw, int_y, dec_y, zero_omission, unit_scale) if j_raw is not None else 0.0

        segment: list[tuple[float, float]] | None = None
        if op == "D01":
            if interp == 1:
                if i_raw is not None or j_raw is not None:
                    _flag(pos, cmd_raw, "I/J offsets on a linear move")
                segment = [(nx, ny)]
            else:
                segment, arc_problem = interpolate_arc(cx, cy, nx, ny, iv, jv, cw=(interp == 2), multi_quadrant=multi_quad)
                if arc_problem:
                    _flag(pos, cmd_raw, arc_problem)

        if in_region:
            if op == "D02":
                _close_region_contour()
                region_contour = [(nx, ny)]
                region_start_pos = pos
            elif op == "D01":
                if not region_contour:
                    region_contour = [(cx, cy)]
                    region_start_pos = pos
                region_contour.extend(segment or [])
            else:
                _flag(pos, cmd_raw, "flash inside a region")
        else:
            if op == "D01":
                _emit_stroke(pos, cmd_raw, [(cx, cy)] + (segment or []))
            elif op == "D03":
                ap = _aperture(pos, cmd_raw)
                if ap is not None and not ap.geom.is_empty:
                    batch_polys.append(translate(ap.geom, xoff=nx, yoff=ny))

        cx, cy = nx, ny

    tail = text[last_end:]
    if saw_end:
        if re.sub(r"M0*[02]\*|\s+", "", tail):  # a second M00/M02 after the first is harmless
            _flag(last_end, tail.strip(), "data after the M02 end-of-file command")
    else:
        if tail.strip():
            _flag(last_end, tail.strip(), "incomplete command at end of file")
        _flag(len(text), "(end of file)", "no M02 end-of-file command (file truncated?)")
    if in_region:
        _flag(region_start_pos, "G36", "region is never closed with G37")
        _flush_region()
    _close_sr()
    _flush_batch(polarity)

    final_geom = layer_geom if layer_geom is not None else Polygon()
    if not final_geom.is_empty and not final_geom.is_valid:
        final_geom = final_geom.buffer(0)
    return {
        "geom": final_geom,
        "centerlines": raw_centerlines,
        "regions": raw_regions,
        "file_function": file_function,
        "aperture_count": len(apertures),
        "unsupported": issues,
        "unsupported_count": issue_count,
    }
