---
name: visual-proof
description: Run visual QA with visual-proof across books, films, CAD renders, UIs, and thumbnails: contact sheets, Rec.709 grayscale squint tests, 150px silhouette checks, 1:1 loupe crops, print and YouTube safe-zone overlays, before/after heat-diffs, and video pop/flicker checks.
---

# Visual proof

Verify visual deliverables by inspecting rendered artifacts rather than trusting
source code, layout math, or build exit codes. Run `visual-proof` (on `PATH`)
to generate labeled proof sheets and structured JSON metrics, then inspect the
rendered PNGs directly before calling work finished.

## Subcommand reference

| Command | Outputs | Use when |
| --- | --- | --- |
| `visual-proof sheet <paths...> -o <dir>` | `contact.png`, `squint.png`, `thumb150.png`, `sheet.json` (+ optional `circle_mask.png`, `icon_ladder.png`) | Reviewing page pacing, thumbnail hierarchy, value contrast, avatar crops, or multi-size icon legibility (`--yt-thumb`, `--yt-banner`, `--circle-mask`, `--icon-ladder`). |
| `visual-proof crops <img\|pdf> -o <out.png>` | 1:1 native-pixel loupe PNG (+ `--json`) | Checking typography hinting, thin strokes, CAD edges, seams, or book gutters lost to full-frame downscaling (`--grid 3x3`, `--roi x,y,w,h`, `--gutter`). |
| `visual-proof diff <before> <after> -o <out.png>` | `Before \| After \| 5x Heat-Diff` PNG (+ `--json`) | Proving a visual fix landed without unintended regressions across single images or matching directories. |
| `visual-proof sequence <mp4\|dir> -o <dir>` | `pops.png` (sparkline + top jumps), `sequence.json` | Catching single-frame flicker, lighting pops, or UI glitches (`> median + 6*MAD` on mean-gray and max-patch deltas). |
| `visual-proof pdf <file.pdf> -o <dir>` | `geometry.png`, `tac.png`, per-page PNGs, `pdf_proof.json` | Preflighting print PDFs for trim/bleed/safe/gutter geometry, back-cover barcode zone (`--barcode-back`), embedded fonts, bleed white-slivers, and CMYK TAC ink coverage (`>240%` / `>280%`). |

## Repeatable multi-pass visual QA procedure

### Pass 1 — Macro composition, value hierarchy, and scale

```sh
visual-proof sheet <inputs...> -o /tmp/vp-sheet [--yt-thumb | --yt-banner] [--circle-mask] [--icon-ladder]
```

Inspect all generated sheets in order:
1. **`squint.png` (Rec.709 grayscale + blur)**: confirm the focal subject separates
   cleanly from the background in luminance alone (`value_spread` in `sheet.json`),
   without relying on hue contrast.
2. **`thumb150.png` (exact 150px width)**: confirm the primary silhouette and any
   headline text remain readable at mobile/feed scale.
3. **`contact.png`**: check pacing, margins, visual rhythm, and safe-zone clearance
   (no faces or text colliding with YouTube's bottom-right `00:00 PILL` or outside
   the `1546x423` mobile banner safe band).
4. **Optional identity strips**: inspect `circle_mask.png` on both light and dark
   cards for edge haloing/cropping, and `icon_ladder.png` down to `16px` for
   stroke collapse.

### Pass 2 — 1:1 native-pixel detail inspection

Full-frame previews hide aliasing, hairline dropouts, clipping, and gutter pinch.
Generate 1:1 native crops and inspect them at actual resolution:

```sh
visual-proof crops <asset> -o /tmp/vp-crops.png --grid 3x3
visual-proof crops <spread> -o /tmp/vp-gutter.png --gutter --roi headline:120,80,480,180
```

Verify crisp edges, text alignment, artifact-free borders, and clean gutter seams.

### Pass 3 — Medium-specific technical proof

- **Print PDFs**:
  ```sh
  visual-proof pdf book.pdf -o /tmp/vp-pdf --bleed 0.125 --safe 0.50 --gutter 0.625 --barcode-back \
    --fail-unembedded-fonts --fail-bleed-sliver --fail-tac 280
  ```
  Inspect `geometry.png` (no live text inside amber safe margin, magenta gutter
  band, or cyan barcode zone; zero yellow bleed-sliver alerts) and `tac.png`
  (no unintended amber `>240%` or crimson `>280%` ink hotspots).
- **Video / frame sequences**:
  ```sh
  visual-proof sequence render.mp4 -o /tmp/vp-seq --top 6 --fail-pops
  ```
  Inspect `pops.png` sparkline and top jump pairs to separate deliberate cuts from
  unintended single-frame flicker or localized patch pops.

### Pass 4 — Before/after regression diff

After every revision, prove both that the intended fix changed pixels and that
unrelated regions stayed untouched:

```sh
visual-proof diff before.png after.png -o /tmp/vp-diff.png --json /tmp/vp-diff.json --fail-if-identical
```

Inspect the `5x Amplified Heat-Diff` panel alongside `changed_pct`, `max_delta`,
and `mean_abs_delta` to verify zero collateral drift.

## Falsifiable verification gates

Exit code `2` indicates an explicit `--fail-*` gate tripped while still emitting
all proof PNGs and JSON for visual diagnosis:

- `sheet --fail-low-contrast <spread>`: rejects flat/muddy value hierarchy.
- `crops --fail-blank`: rejects accidentally empty/clipped crop targets.
- `diff --fail-max-changed-pct <pct>` / `--fail-max-delta <n>` / `--fail-if-identical`:
  enforces regression budgets or proves a revision had visible effect.
- `sequence --fail-pops` / `--fail-max-pops <n>`: blocks unintended flicker/pops.
- `pdf --fail-unembedded-fonts` / `--fail-bleed-sliver` / `--fail-tac <pct>`:
  enforces press-readiness before upload or print proof submission.

Do not declare visual QA complete until every generated proof PNG from the latest
artifact revision has been visually inspected and any failed gates are resolved
or explicitly documented.
