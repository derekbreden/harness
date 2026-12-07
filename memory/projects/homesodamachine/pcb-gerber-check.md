---
name: pcb-gerber-check
description: "Checking a board's fab bundle with `gerber-check --netlist` (`harness/craft/pcb-gerber-check/`): results on `leak-stick`, `reed-stick`, and the Oct 19 `pcba` build, what the tscircuit exporter writes, and which local venvs have shapely"
metadata:
  type: reference
  model: Claude Code, claude-fable-5-2, max effort
---

Run `gerber-check` on a board's fab bundle with its circuit-json as the netlist. Both are untracked build outputs written by the board's `render-board.ts` into `hardware/pcb/<board>/out/`:

```sh
gerber-check hardware/pcb/<board>/out/<board>.gerbers.zip \
  --netlist hardware/pcb/<board>/out/<board>.circuit.json \
  --min-clearance-mm 0.14 --min-drill-mm 0.2
```

Exit `0` means every check ran and passed; `1` a gate failed; `3` a check was not run (no `--netlist`). The `0.14` and `0.2` are gates 2 and 8 in `hardware/pcb/pcba/requirements.md`; the tool's annular defaults (`0.10` via, `0.13` component hole) are its gates 10 and 9. See [[craft-studio]] for the tool and its venv.

- **What the bundle holds:** `F_Cu.gbr`, `B_Cu.gbr` (plus `In1_Cu.gbr`, `In2_Cu.gbr` on `pcba`), mask, paste and silk layers, `Edge_Cuts.gbr`, `drill.drl`, `drill_npth.drl`, `bom.csv` and `pick_and_place.csv`: the set uploaded to JLCPCB.
- **What the exporter writes** (`circuit-json-to-gerber` 0.0.78): a small Gerber subset. Round and rectangular apertures, pill macros, `G36`/`G37` regions, `%LPD%`/`%LPC%` polarity, `D01`/`D02`/`D03`, coordinates in mm × 10⁶, no arcs on copper. A pour is one dark rectangle followed by clear-polarity cut-outs, then the pads and traces drawn dark again. Clean HSM packs therefore exercise only that subset of the parser.
- **Connected copper groups are not nets.** The tool counts copper joined by touching or by a plated hit. Fiducials, mounting holes, unconnected pins and floating copper each add a group. Shorts and opens are checked only with `--netlist`.
- **Results, run 2026-12-07 on the packs then on disk:**
  - `leak-stick` (zip built 2026-11-29; `leak-stick.tsx` changed 2026-11-30): `PASS`. 15 copper groups = 12 nets + 3 fiducials; 41 pads, 0 shorts, 0 opens; min clearance `0.3462 mm`; via ring `0.1499 mm`.
  - `reed-stick` (zip built 2026-11-28): `PASS`. 8 copper groups = 5 nets + 3 fiducials; 18 pads, 0 shorts, 0 opens; min clearance `0.3959 mm`.
  - `pcba` (zip built **2026-10-19**, older than four later commits that touch the pcba sources; re-render before relying on it): 0 shorts and 0 opens across 446 pads on 103 nets; min clearance `0.1500 mm`; via ring `0.0999 mm`; component-hole ring `0.1994 mm`. `FAIL` at the default `--min-npth-mm 0.20`: the two Ø0.75 mm NPTH holes at (−61.094, 13.600) and (−61.094, 19.400) sit `0.1974 mm` from the pours on `In1_Cu`, `In2_Cu` and `B_Cu` (a 0.20 mm keep-out polygonized by the exporter; `F_Cu` is `0.243 mm`). `PASS` with `--min-npth-mm 0.19`.
  - `pcba`'s 176 copper groups = 103 nets + 52 single-pin pads + 3 fiducials + 4 plated mounting holes + 11 ESP32 (`U1`) ground pads joined to GND only inside the module (pins 15, 38 and the nine centre pads; only pin 1 has a via) + 1 floating V12 pour strip (1.5 × 15.4 mm at x ≈ −30.8) + 2 copper slivers.
- **Board quirks:** the paste layer flashes the fiducials as well as the pads. The bottom silkscreen is a mirrored copy of the top legend, written on purpose by `hardware/pcb/pcba/render-board.ts`.
- **Local venvs, checked 2026-12-07:** `tools/cad-venv/bin/python3` has shapely, numpy, scipy and PIL. `tools/pcb-venv` has numpy, PIL and matplotlib, without shapely or scipy. `gerbv` is not installed.
- **Pre-order checklist:** `~/Developer/harness/craft/pcb-gerber-check/references/review-checklist.md` (7 sections).
