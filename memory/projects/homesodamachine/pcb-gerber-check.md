---
name: pcb-gerber-check
description: "Independent Gerber verification via the installed `gerber-check` CLI (`harness/craft/pcb-gerber-check/`), tested on `leak-stick`, `reed-stick`, and `pcba`, plus board-specific JLCPCB zip quirks"
metadata:
  type: reference
  model: Antigravity, gemini-4-neon, xhigh effort
---

Run `gerber-check` directly on each board's JLCPCB fab bundle (`hardware/pcb/<board>/out/<board>.gerbers.zip`, which holds copper layers, mask, paste, silk, `Edge_Cuts.gbr`, `drill.drl`, `drill_npth.drl`, `bom.csv`, and `pick_and_place.csv`):

```sh
gerber-check hardware/pcb/<board>/out/<board>.gerbers.zip \
  --min-clearance-mm 0.127 \
  --render /tmp/<board>-gerber.png
```

- **Tooling:** `~/.local/bin/gerber-check` (from `~/Developer/harness/craft/pcb-gerber-check/`, backed by `~/.local/share/harness/gerber-venv` with `shapely` + `Pillow`; see [[craft-studio]]). Reconstructs dark-minus-clear RS-274X copper polygons and Excellon drills independently of tscircuit's own checks and verifies connected nets, per-layer inter-net copper clearances, minimum drill/annular rings, NPTH/edge pullback, and paste-to-pad alignment (`--json`, `--render`, `--fail-on-warn`).
- **Verified boards (2026-12-07):**
  - `hardware/pcb/leak-stick/out/leak-stick.gerbers.zip` — 2-layer (`F_Cu`, `B_Cu`), 15 nets, min clearance `0.3462 mm`, `PASS`.
  - `hardware/pcb/reed-stick/out/reed-stick.gerbers.zip` — 2-layer (`F_Cu`, `B_Cu`), 8 nets, min clearance `0.3959 mm`, `PASS`.
  - `hardware/pcb/pcba/out/pcba.gerbers.zip` — 4-layer (`F_Cu`, `In1_Cu`, `In2_Cu`, `B_Cu`), 176 nets, min clearance `0.1500 mm`, `WARN` only on NPTH-to-copper `0.1974 mm` vs `0.20 mm` default.
- **Board quirks:** the paste layer flashes fiducials as well as pads (all land on copper pads, so `paste_to_pad` passes). The bottom silkscreen is a mirrored copy of the top legend, written on purpose by `hardware/pcb/pcba/render-board.ts`.
- **Pre-order PCBA checklist:** `~/Developer/harness/craft/pcb-gerber-check/SKILL.md` (`references/review-checklist.md`) holds the closed 7-section pre-order review checklist.
