#!/usr/bin/env python3
"""Compare as-built copper groups with a tscircuit circuit-json netlist: shorts, opens, missing pads, missing paste."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any, Callable

from shapely.affinity import rotate
from shapely.geometry import Point, box
from shapely.geometry.base import BaseGeometry

PAD_PROBE_RADIUS_MM = 0.02
PASTE_CORE_FRACTION = 0.6  # central part of a pad that must carry paste
PASTE_MIN_COVER = 0.05  # share of that core that must be covered
MAX_LISTED = 12


class _UnionFind:
    def __init__(self) -> None:
        self.parent: dict[Any, Any] = {}

    def find(self, x: Any) -> Any:
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: Any, b: Any) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def copper_layer_name(layer: str) -> str | None:
    """Map a circuit-json layer name to the checker's copper layer name."""
    low = (layer or "").lower()
    if low == "top":
        return "F_Cu"
    if low == "bottom":
        return "B_Cu"
    m = re.fullmatch(r"inner(\d+)", low)
    return f"In{m.group(1)}_Cu" if m else None


def load_netlist(path: str) -> dict[str, Any]:
    """Read a tscircuit circuit-json file into pads (with net ids) and the groups joined only inside a component."""
    with open(path, encoding="utf-8") as f:
        circuit = json.load(f)
    if not isinstance(circuit, list) or not all(isinstance(e, dict) for e in circuit):
        raise ValueError(f"{path}: not a circuit-json array of elements")
    by: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in circuit:
        by[str(e.get("type"))].append(e)
    if not by["source_port"] or not (by["pcb_smtpad"] or by["pcb_plated_hole"]):
        raise ValueError(f"{path}: no source ports or PCB pads found — is this a tscircuit circuit-json export?")

    strict = _UnionFind()  # joined by traces and nets: must be joined in copper
    for p in by["source_port"]:
        strict.find(("port", p["source_port_id"]))
        key = p.get("subcircuit_connectivity_map_key")
        if key:
            strict.union(("key", key), ("port", p["source_port_id"]))
    for n in by["source_net"]:
        key = n.get("subcircuit_connectivity_map_key")
        if key:
            strict.union(("key", key), ("net", n["source_net_id"]))
    for t in by["source_trace"]:
        ids = [("port", x) for x in t.get("connected_source_port_ids", [])] + [("net", x) for x in t.get("connected_source_net_ids", [])]
        for other in ids[1:]:
            strict.union(ids[0], other)

    loose = _UnionFind()  # strict plus component-internal connections: may be joined in copper
    internal_sets: list[dict[str, Any]] = []
    for p in by["source_port"]:
        loose.union(("strict", strict.find(("port", p["source_port_id"]))), ("port", p["source_port_id"]))
    for ic in by["source_component_internal_connection"]:
        ids = [("port", x) for x in ic.get("source_port_ids", [])]
        for other in ids[1:]:
            loose.union(ids[0], other)
        internal_sets.append({"source_component_id": ic.get("source_component_id"), "source_port_ids": list(ic.get("source_port_ids", []))})

    net_names: dict[Any, list[str]] = defaultdict(list)
    for n in by["source_net"]:
        net_names[strict.find(("net", n["source_net_id"]))].append(str(n.get("name") or n["source_net_id"]))

    src_port = {p["source_port_id"]: p for p in by["source_port"]}
    src_comp = {c["source_component_id"]: c for c in by["source_component"]}
    pcb_comp = {c["pcb_component_id"]: c for c in by["pcb_component"]}
    pcb_port_src = {p["pcb_port_id"]: p.get("source_port_id") for p in by["pcb_port"]}

    def _component_name(pad: dict[str, Any], port: dict[str, Any] | None) -> str:
        comp = src_comp.get(port.get("source_component_id")) if port else None
        if comp is None:
            pc = pcb_comp.get(pad.get("pcb_component_id"))
            comp = src_comp.get(pc.get("source_component_id")) if pc else None
        return str(comp.get("name")) if comp and comp.get("name") else ""

    pads: list[dict[str, Any]] = []
    for kind in ("pcb_smtpad", "pcb_plated_hole"):
        for e in by[kind]:
            x, y = e.get("x"), e.get("y")
            if (x is None or y is None) and e.get("points"):
                xs = [float(q["x"]) for q in e["points"]]
                ys = [float(q["y"]) for q in e["points"]]
                x, y = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
            if x is None or y is None:
                continue
            spid = pcb_port_src.get(e.get("pcb_port_id"))
            port = src_port.get(spid) if spid else None
            comp_name = _component_name(e, port)
            if port:
                pname = str(port.get("name") or "")
                pin = port.get("pin_number")
                label = f"{comp_name or '?'}.{pname or pin}"
                if pin is not None and str(pin) not in re.findall(r"\d+", pname):
                    label += f"[{pin}]"
            else:
                label = f"{comp_name}." if comp_name else ""
                label += f"unported {e.get('shape') or 'pad'}"
            if kind == "pcb_smtpad":
                layers = [copper_layer_name(str(e.get("layer")))]
                w = float(e.get("width") or 2.0 * float(e.get("radius") or 0.0))
                h = float(e.get("height") or 2.0 * float(e.get("radius") or 0.0))
            else:
                layers = None  # through hole: every copper layer
                w = h = 0.0
            pads.append(
                {
                    "label": label,
                    "kind": "smt" if kind == "pcb_smtpad" else "tht",
                    "x": float(x),
                    "y": float(y),
                    "layers": layers,
                    "width": w,
                    "height": h,
                    "rotation": float(e.get("ccw_rotation") or 0.0),
                    "source_port_id": spid if port else None,
                    "strict": strict.find(("port", spid)) if port else None,
                    "loose": loose.find(("port", spid)) if port else None,
                }
            )

    def _net_label(strict_root: Any) -> str:
        names = net_names.get(strict_root)
        if names:
            return "/".join(sorted(set(names)))
        members = [p["label"] for p in pads if p["strict"] == strict_root]
        shown = ", ".join(members[:2]) + (f", +{len(members) - 2}" if len(members) > 2 else "")
        return f"net({shown})"

    for p in pads:
        p["net"] = _net_label(p["strict"]) if p["strict"] is not None else None
    return {"path": path, "pads": pads, "internal_sets": internal_sets}


def _pad_ref(pad: dict[str, Any], layer: str | None = None) -> dict[str, Any]:
    ref = {"pad": pad["label"], "x_mm": round(pad["x"], 4), "y_mm": round(pad["y"], 4)}
    layer = layer or (pad["layers"][0] if pad["layers"] else None)
    if layer:
        ref["layer"] = layer
    return ref


def compare_netlist(
    netlist: dict[str, Any],
    *,
    copper_layers: list[str],
    groups_at: Callable[[str, BaseGeometry], set[int]],
    group_summary: dict[int, dict[str, Any]],
    paste_geoms: dict[str, BaseGeometry],
    check_paste: bool = True,
) -> dict[str, Any]:
    """Return shorts, opens, pads without copper, floating copper, and SMD pads without paste.

    `groups_at(layer, geom)` returns the connected-copper-group ids of all copper on `layer` touching `geom`;
    `group_summary[id]` holds `area_mm2`, `layer`, `x_mm`, `y_mm` for reporting.
    """
    pads = netlist["pads"]
    pad_groups: list[set[int]] = []
    without_copper: list[dict[str, Any]] = []
    straddling: list[dict[str, Any]] = []
    unknown_layers: list[dict[str, Any]] = []

    for pad in pads:
        probe = Point(pad["x"], pad["y"]).buffer(PAD_PROBE_RADIUS_MM)
        found: set[int] = set()
        layer_known = True
        if pad["layers"] is None:
            for ln in copper_layers:
                found |= groups_at(ln, probe)
        else:
            ln = pad["layers"][0]
            if ln is None or ln not in copper_layers:
                layer_known = False
                unknown_layers.append(_pad_ref(pad, ln or "?"))
            else:
                found |= groups_at(ln, probe)
        pad_groups.append(found)
        if not found:
            if layer_known:
                without_copper.append(_pad_ref(pad))
        elif len(found) > 1:
            straddling.append({**_pad_ref(pad), "copper_groups": len(found)})

    group_pads: dict[int, list[int]] = defaultdict(list)
    for i, found in enumerate(pad_groups):
        for g in found:
            group_pads[g].append(i)

    def _refs(indices: list[int]) -> list[dict[str, Any]]:
        return [_pad_ref(pads[i]) for i in indices[:MAX_LISTED]]

    shorts: list[dict[str, Any]] = []
    for g, members in sorted(group_pads.items()):
        by_loose: dict[Any, list[int]] = defaultdict(list)
        for i in members:
            if pads[i]["loose"] is not None:
                by_loose[pads[i]["loose"]].append(i)
        if len(by_loose) > 1:
            nets = [
                {"net": pads[idx[0]]["net"], "pad_count": len(idx), "pads": _refs(idx)}
                for idx in sorted(by_loose.values(), key=lambda v: -len(v))
            ]
            shorts.append({"copper_group": g, "nets": nets})

    net_groups: dict[Any, dict[int, list[int]]] = defaultdict(lambda: defaultdict(list))
    for i, found in enumerate(pad_groups):
        if pads[i]["strict"] is None:
            continue
        for g in found:
            net_groups[pads[i]["strict"]][g].append(i)
    opens: list[dict[str, Any]] = []
    for pieces in net_groups.values():
        if len(pieces) > 1:
            first = next(iter(pieces.values()))[0]
            opens.append(
                {
                    "net": pads[first]["net"],
                    "pieces": [{"pad_count": len(idx), "pads": _refs(idx)} for idx in sorted(pieces.values(), key=lambda v: -len(v))],
                }
            )

    # Pads tied to the rest of their net only through a component's internal connection.
    internal_only: list[dict[str, Any]] = []
    port_pad: dict[str, list[int]] = defaultdict(list)
    for i, pad in enumerate(pads):
        if pad["source_port_id"]:
            port_pad[pad["source_port_id"]].append(i)
    for s in netlist["internal_sets"]:
        by_group: dict[frozenset[int], list[int]] = defaultdict(list)
        for spid in s["source_port_ids"]:
            for i in port_pad.get(spid, []):
                by_group[frozenset(pad_groups[i])].append(i)
        if len(by_group) > 1:
            ordered = sorted(by_group.values(), key=lambda v: -max(len(group_pads[g]) for g in pad_groups[v[0]]) if pad_groups[v[0]] else 0)
            lone = [i for idx in ordered[1:] for i in idx]
            internal_only.append({"joined_to": pads[ordered[0][0]]["net"] or pads[ordered[0][0]]["label"], "pad_count": len(lone), "pads": _refs(lone)})

    padless = [g for g in group_summary if g not in group_pads]
    floating = sorted((group_summary[g] for g in padless), key=lambda s: -s["area_mm2"])

    paste_missing: list[dict[str, Any]] = []
    paste_checked = 0
    if check_paste:
        for pad in pads:
            if pad["kind"] != "smt" or pad["source_port_id"] is None or pad["layers"][0] not in ("F_Cu", "B_Cu"):
                continue
            if pad["width"] <= 0 or pad["height"] <= 0:
                continue
            paste_checked += 1
            hw, hh = pad["width"] * PASTE_CORE_FRACTION / 2.0, pad["height"] * PASTE_CORE_FRACTION / 2.0
            core: BaseGeometry = box(pad["x"] - hw, pad["y"] - hh, pad["x"] + hw, pad["y"] + hh)
            if abs(pad["rotation"]) > 1e-9:
                core = rotate(core, pad["rotation"], origin=(pad["x"], pad["y"]))
            paste = paste_geoms.get("F_Paste" if pad["layers"][0] == "F_Cu" else "B_Paste")
            covered = paste.intersection(core).area / core.area if paste is not None and not paste.is_empty else 0.0
            if covered < PASTE_MIN_COVER:
                paste_missing.append({**_pad_ref(pad), "paste_cover_pct": round(covered * 100.0, 1)})

    pads_per_net: dict[Any, int] = defaultdict(int)
    for p in pads:
        if p["strict"] is not None:
            pads_per_net[p["strict"]] += 1
    return {
        "source": netlist["path"],
        "pads": len(pads),
        "nets": sum(1 for n in pads_per_net.values() if n >= 2),
        "single_pad_nets": sum(1 for n in pads_per_net.values() if n == 1),
        "unported_pads": sum(1 for p in pads if p["strict"] is None),
        "shorts": shorts,
        "opens": opens,
        "pads_without_copper": without_copper,
        "pads_on_unknown_layer": unknown_layers,
        "pads_straddling_groups": straddling,
        "joined_only_inside_component": internal_only,
        "floating_copper_groups": len(floating),
        "floating_copper": floating[:MAX_LISTED],
        "paste_checked_pads": paste_checked,
        "paste_missing": paste_missing,
    }
