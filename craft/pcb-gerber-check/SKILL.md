---
name: pcb-gerber-check
description: EDA-agnostic RS-274X Gerber and Excellon geometric verification (exact as-built copper nets, inter-net clearances, annular rings, edge/NPTH pullback, paste-to-pad sanity) plus 7-section pre-order PCBA review checklist.
---

# PCB Gerber Verification & Pre-Order PCBA Review (`pcb-gerber-check`)

Independent fab-bundle verifier (`~/Developer/harness/craft/pcb-gerber-check/gerber-check`) that reconstructs exact dark-minus-clear RS-274X copper polygons and Excellon drills via Shapely without relying on any EDA tool's internal DRC.

## Setup

Bootstrap the lightweight Shapely/Pillow venv (`~/.local/share/harness/gerber-venv`) once:

```sh
~/Developer/harness/craft/pcb-gerber-check/setup.sh
```

## Multi-Pass Verification Procedure

### Pass 1 — Independent Gerber Geometric Audit (`gerber-check`)

Run directly on the exact `.gerbers.zip` (or Gerber folder) destined for fabrication:

```sh
gerber-check path/to/board.gerbers.zip \
  --min-clearance-mm 0.127 \
  --render out/gerber_overview.png
```

Use `--json` for machine-readable output, `--min-clearance-mm 0.15` for 2-layer standard fab floors, and `--fail-on-warn` for strict release gating.

Inspect:
- **Board dimensions & stackup inventory:** confirm exact `Edge_Cuts` outline size and expected copper/mask/paste/silk/drill layers.
- **As-built connected net count:** unexpected drops in `connected_nets` expose unintentional copper bridges or broken `%LPC` pour clearances immediately.
- **Per-layer inter-net copper clearances:** inspect every tightest `(x, y)` hotspot on `gerber_overview.png`.
- **Drills, slots, annular rings, edge pullback, and paste-to-pad alignment:** confirm zero breakouts, zero NPTH-to-copper collisions, and zero paste apertures floating off copper pads.

### Pass 2 — Closed 7-Section Pre-Order PCBA Review

Walk every item in [references/review-checklist.md](references/review-checklist.md) and mark each check `PASS`, `FAIL`, or `N/A` (with reason) — do not stop early or hunt open-endedly:

1. **Electrical Correctness & Pinout** (nets, rails, pulls, decoupling, analog/ref, boot straps, unused pins)
2. **Current, Power & Thermal** (trace ampacity, copper weight match, connector ratings, dissipation, inrush, voltage drop)
3. **Protection & Safety** (reverse polarity, TVS/surge, external ESD, overcurrent, inductive flyback, fail-safe states, latch-up)
4. **Signal Integrity & EMC** (reference planes, switching loops, crosstalk, off-board I/O filtering, clock layout)
5. **DFM & Assembly** (clearances, drill/annular minimums, mask/silk audit, courtyards, fiducials, paste coverage)
6. **Sourcing & Footprint Fidelity** (exact LCSC/MPN stock, Basic vs. Extended cost, footprint verified directly against real ordered part, polarity/rotation, stress derating)
7. **Board-Driven Documentation** (BOM, wiring schedules, pinout tables synchronized *from* copper)

## Falsifiable Verification Gates

A board passes fabrication readiness when `gerber-check` exits `0` with:

1. **Inter-net copper clearance:** `>= 0.127 mm` (5 mil, 4-layer JLCPCB floor) or configured fab minimum on every copper layer, with `0` violations.
2. **Minimum drill & annular ring:** `>= 0.15 mm` drill diameter, `>= 0.10 mm` PTH annular ring, and `0` drill breakouts.
3. **NPTH & edge clearance:** `0` NPTH-to-copper shorts (`>= 0.20 mm` target) and `>= 0.25 mm` copper pullback from `Edge_Cuts`.
4. **Paste-to-pad alignment:** `0` paste apertures outside copper pads (expected fiducial flashes sit on copper).
5. **Checklist completion:** Every item in all 7 sections of `references/review-checklist.md` explicitly signed off.
