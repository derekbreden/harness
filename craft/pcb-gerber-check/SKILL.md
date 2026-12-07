---
name: pcb-gerber-check
description: Use before ordering a PCB or PCBA to verify the fab's Gerber/Excellon bundle (clearances, drills, edge, paste, and shorts/opens against a tscircuit netlist) and walk a 7-section pre-order checklist.
---

# PCB Gerber Verification & Pre-Order PCBA Review (`pcb-gerber-check`)

`gerber-check` (`~/Developer/harness/craft/pcb-gerber-check/`) rebuilds copper, paste, outline, and drills from the exact RS-274X + Excellon bundle going to the fab and measures them with Shapely, independently of the EDA tool's own DRC. It fails on anything it cannot read, place on a layer, or measure.

## Setup

Bootstrap the Shapely/Pillow venv (`~/.local/share/harness/gerber-venv`) once:

```sh
~/Developer/harness/craft/pcb-gerber-check/setup.sh
```

## Multi-Pass Verification Procedure

### Pass 1 — Gerber Audit (`gerber-check`)

Run on the exact `.gerbers.zip` (or folder) destined for fabrication, with the board's tscircuit circuit-json as the netlist:

```sh
gerber-check path/to/board.gerbers.zip \
  --netlist path/to/board.circuit.json \
  --render out/gerber_overview.png
```

Exit `0` means every check ran and passed. Exit `1` is a `FAIL` gate, `2` an unreadable input, and `3` (`WARN`) means nothing failed but a check was not run. Use `--json` for the full report.

Without `--netlist`, shorts, opens, and pads without paste are **not checked**: the report says so and the best result is `WARN`, exit `3`. "Connected copper groups" is a count of joined copper, not a net count — fiducials, mounting holes, unconnected pins, and floating copper each add one.

Thresholds are generic defaults, not any fab's capability. Pass the fab's or the project's own numbers:

| Flag | Default (mm) | Applies to |
| --- | --- | --- |
| `--min-clearance-mm` | 0.127 | copper group to copper group; plated barrel to unconnected copper |
| `--min-via-annular-mm` | 0.10 | plated round hits up to `--via-max-drill-mm` (0.45) or tagged `ViaDrill` |
| `--min-pth-annular-mm` | 0.13 | component holes and slots |
| `--min-npth-mm` | 0.20 | NPTH hole to copper |
| `--min-edge-mm` | 0.25 | copper to board edge and cut-outs |
| `--min-drill-mm` | 0.15 | smallest drill |

The two annular defaults are homesodamachine's gates 9 and 10 (`hardware/pcb/pcba/requirements.md`); that file's gates 2 and 8 give `--min-clearance-mm 0.14 --min-drill-mm 0.2`.

Every gate is `PASS` or `FAIL` (below threshold is `FAIL`), and findings carry layer and coordinates:

- **`files`, `parse`** — every Gerber or Excellon file lands on exactly one layer, and every command in it was understood. Not implemented, so reported with file and line: block apertures, load mirror/rotate/scale, negative images, moiré macros, Gerber-format drill layers, routed arcs.
- **`copper_layers`, `outline`, `copper_inside_outline`, `plated_drills`, `drills_inside_outline`, `unpadded_pth`, `drill_breakout`** — the bundle is complete and consistent.
- **`copper_clearance`, `pth_barrel_clearance`, `via_annular_ring`, `pth_annular_ring`, `min_drill_diameter`, `npth_clearance`, `edge_clearance`, `paste_to_pad`** — measured against the thresholds.
- **`netlist`, `paste_coverage`** (with `--netlist`) — shorts and opens by pad name and coordinate, pads with no copper, SMD component pads with no paste.

Integer drill coordinates with no declared digit format fail until confirmed with `--drill-format I:D:LZ|TZ`. Not checked at all: solder mask, silkscreen, trace width, blind or buried vias. Curves are drawn within 0.5 µm and thresholds allow 1 µm of slack.

### Pass 2 — Closed 7-Section Pre-Order PCBA Review

Walk every item in [references/review-checklist.md](references/review-checklist.md) and mark each check `PASS`, `FAIL`, or `N/A` (with reason) — do not stop early or hunt open-endedly:

1. **Electrical Correctness & Pinout** (nets, rails, pulls, decoupling, analog/ref, boot straps, unused pins)
2. **Current, Power & Thermal** (trace ampacity, copper weight match, connector ratings, dissipation, inrush, voltage drop)
3. **Protection & Safety** (reverse polarity, TVS/surge, external ESD, overcurrent, inductive flyback, fail-safe states, latch-up)
4. **Signal Integrity & EMC** (reference planes, switching loops, crosstalk, off-board I/O filtering, clock layout)
5. **DFM & Assembly** (clearances, drill/annular minimums, mask/silk audit, courtyards, fiducials, paste coverage)
6. **Sourcing & Footprint Fidelity** (exact part numbers and stock, assembly-tier cost, footprint verified against the real ordered part, polarity/rotation, stress derating)
7. **Board-Driven Documentation** (BOM, wiring schedules, pinout tables synchronized *from* copper)

## Falsifiable Verification Gates

A board is ready for fabrication when:

1. The Pass 1 command, run with the fab's or project's thresholds, exits `0`.
2. Every item in all 7 sections of `references/review-checklist.md` is explicitly signed off.
