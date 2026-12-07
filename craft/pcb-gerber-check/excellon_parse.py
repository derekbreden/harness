#!/usr/bin/env python3
"""Excellon NC drill parser: drill hits and slots in mm with per-tool plating, plus every line it could not interpret."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from shapely.geometry import LineString
from shapely.geometry.base import BaseGeometry

from gerber_parse import MAX_REPORTED_ISSUES, circle_polygon, quad_segs_for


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
    function: str = ""  # X2 aperture function of the tool, e.g. "ViaDrill", "ComponentDrill"

    def geometry(self) -> BaseGeometry:
        r = max(1e-4, self.diameter_mm / 2.0)
        if self.is_slot and self.x2 is not None and self.y2 is not None:
            return LineString([(self.x, self.y), (self.x2, self.y2)]).buffer(r, cap_style=1, quad_segs=quad_segs_for(r, floor=16))
        return circle_polygon(self.x, self.y, r)


_COORD = r"[+-]?(?:\d+\.?\d*|\.\d+)"
_XY_RE = re.compile(rf"(?:X({_COORD}))?(?:Y({_COORD}))?")
_ROUT_RE = re.compile(rf"G0?([0-3])(?:X({_COORD}))?(?:Y({_COORD}))?")
_TOOL_RE = re.compile(rf"T(\d+)((?:[CFSBHZ]{_COORD})*)")  # diameter, feed, speed, retract, hit limit, depth
_UNIT_RE = re.compile(r"(METRIC|INCH|M71|M72)((?:,[A-Z0-9.]+)*)")
_HARMLESS_RE = re.compile(r"FMAT,2|VER,\d+|DETECT,(?:ON|OFF)|ATC,(?:ON|OFF)|TCST,(?:ON|OFF)|ICI,OFF|G90|G40|M47.*")
DRILL_FORMAT_RE = re.compile(r"(\d+):(\d+)(?::(LZ|TZ))?")


def parse_drill_format(spec: str) -> tuple[int, int, str | None]:
    """Parse an `I:D` or `I:D:LZ|TZ` drill format given on the command line."""
    m = DRILL_FORMAT_RE.fullmatch(spec.strip().upper())
    if not m:
        raise ValueError(f"drill format must look like 2:4 or 2:4:TZ, got {spec!r}")
    return int(m.group(1)), int(m.group(2)), m.group(3)


def parse_excellon(
    text: str,
    *,
    plated: bool = True,
    source_file: str = "",
    drill_format: tuple[int, int, str | None] | None = None,
) -> dict[str, Any]:
    """Parse one Excellon file.

    `plated` is the file-level default; structured header comments (`TF.FileFunction`, `TYPE=`) replace it and
    `TA.AperFunction` comments set plating per tool. Returns `hits` and `unsupported` (every line that was not
    understood, with its line number).

    Zero suppression follows Excellon naming: LZ keeps leading zeros (trailing ones are dropped), TZ keeps
    trailing zeros (leading ones are dropped).
    """
    unit_scale = 1.0
    units_declared = False
    int_d, dec_d = 3, 3
    digits_declared = False
    zero_mode = "TZ"
    zero_declared = False
    user_format = drill_format is not None
    if drill_format is not None:
        int_d, dec_d = drill_format[0], drill_format[1]
        digits_declared = True
        if drill_format[2]:
            zero_mode, zero_declared = drill_format[2], True

    file_plated = plated
    pending_plated: bool | None = None
    pending_function = ""
    tools: dict[int, float] = {}
    tool_plated: dict[int, bool] = {}
    tool_function: dict[int, str] = {}
    cur_tool: int | None = None
    cx, cy = 0.0, 0.0
    incremental = False
    in_header = False
    rout_mode = False
    tool_down = False
    rout_cut = False
    saw_end = False
    hits: list[DrillHit] = []

    issues: list[dict[str, Any]] = []
    issue_count = 0
    flagged_once: set[str] = set()

    def _flag(lineno: int, command: str, reason: str, once_key: str | None = None) -> None:
        nonlocal issue_count
        if once_key is not None:
            if once_key in flagged_once:
                return
            flagged_once.add(once_key)
        issue_count += 1
        if len(issues) < MAX_REPORTED_ISSUES:
            issues.append({"line": lineno, "command": command[:80], "reason": reason})

    def _coord(raw: str, lineno: int, line: str) -> float:
        if not units_declared:
            _flag(lineno, line, "coordinates before any METRIC/INCH unit declaration (assumed mm)", once_key="no-units")
        if "." in raw:
            return float(raw) * unit_scale
        if not (digits_declared and zero_declared):
            missing = "digit format" if not digits_declared else "zero suppression (LZ/TZ)"
            _flag(
                lineno,
                line,
                f"integer coordinates but the file declares no {missing}; assumed {int_d}:{dec_d} {zero_mode} — pass --drill-format I:D:LZ|TZ to confirm",
                once_key="format",
            )
        sign = -1.0 if raw.startswith("-") else 1.0
        digits = raw.lstrip("+-")
        if len(digits) > int_d + dec_d:
            _flag(lineno, line, f"coordinate has more digits than the {int_d}:{dec_d} format allows")
        if zero_mode == "LZ":
            digits = digits.ljust(int_d + dec_d, "0")
        return sign * (int(digits) / (10.0**dec_d)) * unit_scale

    def _target(x_raw: str | None, y_raw: str | None, lineno: int, line: str) -> tuple[float, float]:
        nx, ny = cx, cy
        if x_raw is not None:
            v = _coord(x_raw, lineno, line)
            nx = cx + v if incremental else v
        if y_raw is not None:
            v = _coord(y_raw, lineno, line)
            ny = cy + v if incremental else v
        return nx, ny

    def _tool(lineno: int, line: str) -> tuple[int, float] | None:
        if cur_tool is None:
            _flag(lineno, line, "hit with no tool selected")
            return None
        return cur_tool, tools[cur_tool]

    def _hit(tool: int, dia: float, x: float, y: float, x2: float | None = None, y2: float | None = None) -> None:
        hits.append(
            DrillHit(
                x=x,
                y=y,
                x2=x2,
                y2=y2,
                diameter_mm=dia,
                plated=tool_plated[tool],
                tool=tool,
                is_slot=x2 is not None,
                source_file=source_file,
                function=tool_function.get(tool, ""),
            )
        )

    lines = text.splitlines()
    for lineno, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line:
            continue

        if line.startswith(";"):
            comment = line[1:]
            mfmt = re.search(r"FILE_FORMAT\s*=\s*(\d+)\s*:\s*(\d+)", comment, re.I) or re.search(
                r"FORMAT\s*=\s*\{\s*(\d+)\s*:\s*(\d+)", comment, re.I
            )
            if mfmt and not user_format:
                int_d, dec_d, digits_declared = int(mfmt.group(1)), int(mfmt.group(2)), True
            low = comment.lower()
            if "format" in low and not (user_format and zero_declared):
                if "suppress leading zero" in low:
                    zero_mode, zero_declared = "TZ", True
                elif "suppress trailing zero" in low:
                    zero_mode, zero_declared = "LZ", True
                elif "keep zeros" in low:
                    zero_declared = True
            mtype = re.search(r"TYPE\s*=\s*(NON[_\- ]?PLATED|PLATED)", comment, re.I)
            if mtype:
                file_plated = not mtype.group(1).upper().startswith("NON")
            mfile = re.search(r"TF\.FileFunction,(NonPlated|Plated)", comment, re.I)
            if mfile:
                file_plated = mfile.group(1).lower() == "plated"
            mtool = re.search(r"TA\.AperFunction,(NonPlated|Plated)((?:,[A-Za-z]+)*)", comment, re.I)
            if mtool:
                pending_plated = mtool.group(1).lower() == "plated"
                fields = [f for f in mtool.group(2).split(",") if f]
                pending_function = fields[-1] if fields else ""
            continue

        upper = re.sub(r"\s+", "", line.upper())
        if upper == "M48":
            in_header = True
            continue
        if upper in ("%", "M95"):
            in_header = False
            continue
        if upper in ("M30", "M00"):
            saw_end = True
            break

        mu = _UNIT_RE.fullmatch(upper)
        if mu:
            metric = mu.group(1) in ("METRIC", "M71")
            unit_scale, units_declared = (1.0 if metric else 25.4), True
            if not digits_declared:
                int_d, dec_d = (3, 3) if metric else (2, 4)
            for tok in [t for t in mu.group(2).split(",") if t]:
                if tok in ("LZ", "TZ"):
                    if not (user_format and zero_declared):
                        zero_mode, zero_declared = tok, True
                elif re.fullmatch(r"0+\.0+", tok):
                    if not user_format:
                        int_d, dec_d, digits_declared = len(tok.split(".")[0]), len(tok.split(".")[1]), True
                else:
                    _flag(lineno, line, f"unknown unit option {tok!r}")
            continue

        if _HARMLESS_RE.fullmatch(upper):
            continue
        if upper in ("ICI,ON", "G91"):
            incremental = True
            continue
        if upper in ("G05", "G81"):
            rout_mode = tool_down = False
            continue
        if upper == "M15":
            tool_down, rout_cut = True, False
            continue
        if upper in ("M16", "M17"):
            if tool_down and not rout_cut:
                sel = _tool(lineno, line)
                if sel:
                    _hit(sel[0], sel[1], cx, cy)
            tool_down = False
            continue

        mt = _TOOL_RE.fullmatch(upper)
        if mt:
            n = int(mt.group(1))
            params = dict(re.findall(rf"([A-Z])({_COORD})", mt.group(2)))
            if "C" in params:
                if not units_declared:
                    _flag(lineno, line, "tool diameter before any METRIC/INCH unit declaration (assumed mm)", once_key="no-units")
                dia = float(params["C"]) * unit_scale
                if dia <= 0:
                    _flag(lineno, line, f"tool T{n} has no usable diameter")
                    continue
                tools[n] = dia
                tool_plated[n] = file_plated if pending_plated is None else pending_plated
                tool_function[n] = pending_function
                pending_plated, pending_function = None, ""
                if not in_header:
                    cur_tool = n
            elif in_header:
                _flag(lineno, line, f"tool T{n} is listed in the header without a diameter")
            elif n == 0:
                cur_tool = None
            elif n not in tools:
                _flag(lineno, line, f"tool T{n} is selected but was never given a diameter")
                cur_tool = None
            else:
                cur_tool = n
            continue

        if "G85" in upper:
            left, right = upper.split("G85", 1)
            ml, mr = _XY_RE.fullmatch(left), _XY_RE.fullmatch(right)
            if ml is None or mr is None or not (mr.group(1) or mr.group(2)):
                _flag(lineno, line, "malformed G85 slot")
                continue
            sel = _tool(lineno, line)
            if left:
                x1, y1 = _target(ml.group(1), ml.group(2), lineno, line)
            elif hits and not hits[-1].is_slot and sel and hits[-1].tool == sel[0]:
                prev = hits.pop()
                x1, y1 = prev.x, prev.y
            else:
                x1, y1 = cx, cy
            cx, cy = x1, y1
            x2, y2 = _target(mr.group(1), mr.group(2), lineno, line)
            if sel:
                _hit(sel[0], sel[1], x1, y1, x2, y2)
            cx, cy = x2, y2
            continue

        mg = _ROUT_RE.fullmatch(upper)
        if mg and upper.startswith("G"):
            mode = int(mg.group(1))
            if mode in (2, 3):
                _flag(lineno, line, "routed arcs (G02/G03) are not implemented")
                continue
            nx, ny = _target(mg.group(2), mg.group(3), lineno, line)
            if mode == 0:
                rout_mode, tool_down = True, False
            elif tool_down:
                sel = _tool(lineno, line)
                if sel:
                    _hit(sel[0], sel[1], cx, cy, nx, ny)
                rout_cut = True
            rout_mode = True
            cx, cy = nx, ny
            continue

        mc = _XY_RE.fullmatch(upper)
        if mc and (mc.group(1) or mc.group(2)):
            nx, ny = _target(mc.group(1), mc.group(2), lineno, line)
            if rout_mode:
                if tool_down:
                    sel = _tool(lineno, line)
                    if sel:
                        _hit(sel[0], sel[1], cx, cy, nx, ny)
                    rout_cut = True
            else:
                sel = _tool(lineno, line)
                if sel:
                    _hit(sel[0], sel[1], nx, ny)
            cx, cy = nx, ny
            continue

        _flag(lineno, line, "unrecognised Excellon line")

    if not saw_end:
        _flag(len(lines), "(end of file)", "no M30 end-of-program (file truncated?)")
    if tool_down:
        _flag(len(lines), "(end of file)", "routing tool is still down at end of file")

    return {
        "hits": hits,
        "unsupported": issues,
        "unsupported_count": issue_count,
        "tools": dict(tools),
        "tool_plated": dict(tool_plated),
    }
