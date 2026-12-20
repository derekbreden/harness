---
name: visual-proof
description: "Run visual QA with visual-proof across books, films, CAD renders, UIs, and thumbnails: contact sheets, Rec.709 grayscale squint tests, 150px silhouette checks, 1:1 loupe crops, print and YouTube safe-zone overlays, before/after heat-diffs, video pop/flicker checks, dead-air cadence, and two-pass visual screen walks (including isolated cold blind walks)."
---

# Visual proof

Verify visual deliverables by inspecting rendered artifacts rather than trusting
source code, layout math, or build exit codes. Run `visual-proof` (on `PATH`)
to generate labeled proof sheets and JSON metrics, then inspect the rendered
PNGs directly before calling work finished.

Every subcommand writes only where `-o` points. Exit code `0` is success, `1` is
a usage or input error, and `2` means a `--fail-*` gate tripped (the proof PNGs
and JSON are still written for diagnosis).

## Subcommand reference

| Command | Outputs | Use when |
| --- | --- | --- |
| `visual-proof sheet <paths...> -o <dir>` | `contact.png`, `squint.png`, `thumb150.png`, `sheet.json` (+ optional `circle_mask.png`, `icon_ladder.png`) | Reviewing page pacing, thumbnail hierarchy, value contrast, avatar crops, or multi-size icon legibility (`--yt-thumb`, `--yt-banner`, `--circle-mask`, `--icon-ladder`). |
| `visual-proof crops <img\|pdf> -o <out.png>` | 1:1 native-pixel loupe PNG (+ `--json`) | Checking typography hinting, thin strokes, CAD edges, seams, or book gutters lost to full-frame downscaling (`--grid 3x3`, `--roi x,y,w,h`, `--gutter`, `--page N` for PDFs). |
| `visual-proof diff <before> <after> -o <out.png\|dir>` | `Before \| After \| 5x Heat-Diff` PNG (+ `--json`) | Proving a fix landed without collateral change, across two images, two PDFs (every page), or two directories of same-named images. |
| `visual-proof sequence <mp4\|dir> -o <dir>` | `pops.png` (sparkline + proof rows), `sequence.json` | Catching single-frame flicker, flashes, and dropped or repeated frames in a render. |
| `visual-proof cadence <mp4> -o <dir>` | `cadence.png` (novelty strip, red bands, thumbnails of the longest gaps), `cadence.json` | Finding dead air: how long a film goes without anything new appearing, and how much of it shows new picture. |
| `visual-proof pdf <file.pdf> -o <dir>` | `geometry.png`, per-page PNGs, `pdf_proof.json` (+ `tac.png` when ink coverage is measurable) | Checking interior and reader PDFs for page size against trim + bleed, safe and gutter margins, embedded fonts, bleed white-slivers, and ink coverage. |
| `visual-proof walk <img.png> [walk.json...] [--blind] -o <out.png>` | Annotated boundary PNG + optional hover-synced `--html` (+ `--grid-only` ruler, `--blind` isolated cold walker, `--compare` divergence analysis) | Running a "Why is this here?" screen walk (origin `kind`, plain-purpose 1–5 word reads, optional `idiom` link, `absent` gaps) or comparing a Worker walk against an independent Cold Manager walk to expose mega-box lumps and verdict flips. |

Images are read upright (EXIF orientation applied). Transparency is kept: it
shows as a checkerboard on sheets and crops, is pasted through its alpha on the
light and dark strips of `icon_ladder.png` and `circle_mask.png`, and counts in
`diff`. Unsupported files in an input directory are skipped and named in the
JSON (`skipped_inputs`) and on stderr.

## Repeatable multi-pass visual QA procedure

### Pass 1 — Macro composition, value hierarchy, and scale

```sh
visual-proof sheet <inputs...> -o /tmp/vp-sheet [--yt-thumb | --yt-banner] [--circle-mask] [--icon-ladder]
```

Inspect all generated sheets in order:
1. **`squint.png` (Rec.709 grayscale, blurred by 0.7% of each image's short
   side)**: confirm the focal subject separates cleanly from the background in
   luminance alone, without relying on hue contrast. That judgment is made by
   looking. `value_spread` in `sheet.json` is only the image's global tonal
   range (p95 − p05 of the blurred luma, 0–255): it catches flat, muddy frames
   and says nothing about where the subject is.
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
visual-proof crops book.pdf -o /tmp/vp-p12.png --page 12 --gutter
```

Verify crisp edges, text alignment, artifact-free borders, and clean gutter seams.
An `--roi` must lie inside the image; PDFs render at 300 dpi, page 1 unless
`--page` says otherwise.

### Pass 3 — Medium-specific technical proof

**Print PDFs.** Tell the tool what the file is supposed to be. `--trim WxH` (inches)
makes every page prove it is trim + 2 × bleed, as a single page or a facing
spread twice the trim width.

- Full-bleed interior (8.5 × 8.5 trim, so 8.75 × 8.75 pages):
  ```sh
  visual-proof pdf interior.pdf -o /tmp/vp-interior --trim 8.5x8.5 --bleed 0.125 --safe 0.50 --gutter 0.625 \
    --fail-unembedded-fonts --fail-bleed
  ```
- Trimmed reader spreads (pages are the trim size; there is no bleed to draw):
  ```sh
  visual-proof pdf reader.pdf -o /tmp/vp-reader --trim 8.5x8.5 --bleed 0 --safe 0.50 --gutter 0.625 --fail-bleed
  ```
- Casewrap cover: `visual-proof pdf` models a flat page edge, not a wrap, hinge,
  or spine. Check the cover's geometry with the print-press skill, whose specs
  hold the wrap, panel, and spine values (`craft-press specs` lists them), and
  use `sheet` and `crops` here to look at it:
  ```sh
  craft-press preflight cover.pdf --spec <name> --kind cover
  ```

`--pages 1-4,8` limits which pages are proofed. Inspect `geometry.png`: no live
text inside the amber safe margin or the magenta gutter band (the full `--gutter`
inside trim on a single page, and on each side of the fold on a spread), and zero
yellow bleed-sliver alerts. Read each page's bleed verdict in `pdf_proof.json`:

- `PASS`: the page is exactly trim + bleed and the bleed strip carries art.
- `FAIL`: the page is the wrong size for that trim and bleed (a file exported at
  trim size has no bleed at all), or art stops short and leaves a white sliver.
- `NOT_VERIFIED`: no `--trim` was given, so the page size was never checked.

The barcode area is not drawn: take it from the printer's cover template.

**Ink coverage (TAC)** is a measurement only when the PDF itself carries CMYK or
spot-ink values. An RGB PDF, which is what the WeasyPrint book builds produce, gets
its inks from the press's own conversion, so the report says TAC was not measured
and writes no `tac.png`. To estimate it, name a profile:

```sh
visual-proof pdf interior.pdf -o /tmp/vp-ink --trim 8.5x8.5 \
  --cmyk-profile "/System/Library/ColorSync/Profiles/Generic CMYK Profile.icc" --fail-tac 280
```

Prefer the printer's own profile when they publish one; the number is an estimate
against that profile, not a reading from the press. Then inspect `tac.png` for
amber `>240%` or crimson `>280%` hotspots.

**Video / frame sequences.**

```sh
visual-proof sequence render.mp4 -o /tmp/vp-seq --fail-pops
```

The check streams every frame, scaled so the long side is at most 640 px
(`--analysis-size`, `0` for native), and writes no frame files. It reports three
kinds of event:

- **Pop**: one or two frames that differ from the frames on both sides while
  those neighbours still match each other — a flash, a black frame, a flicker.
- **Stutter**: a single step 1.6–3× the steady motion around it that only
  enlarges that motion, the mark of a dropped or repeated frame.
- **Other change**: cuts, wipes, fades, and animation starting or settling.
  Listed for orientation, never a failure.

A whole-frame flicker under 2 gray levels, a local one under 6, anything only a
few pixels across at analysis scale, and a flicker sitting inside stronger
motion can all go unflagged; `--min-delta` and `--analysis-size` move those
limits.

Stdout is a short summary; every transition is in `sequence.json`. Inspect
`pops.png`: the sparkline marks each event and the rows show the frames involved.
A deliberate one-frame flash or a fast shiver is still a pop, so judge each row
rather than treating the count as the verdict. `--fps N` samples a long video
instead of reading every frame; it is for surveying cuts and large changes, and
it can step straight over a single-frame pop.

**Cadence (dead air).**

```sh
visual-proof cadence film.mp4 -o /tmp/vp-cad --mask 0,0.82,1,0.18 --fail-gap 4
```

Samples 10 frames a second at 320 px and compares each with the picture half a
second earlier, patch by patch, after letting each patch shift up to 4 px: drift,
slow pans and small zooms cost little, while anything that appears, disappears or
changes shape counts as new picture. It reports the longest stretch with nothing
new, the share of moments with new picture, and the longest frozen picture.
`--mask x,y,w,h` (fractions of the frame, repeatable) keeps a caption band or a
clock from counting as news. Continuous motion keeps novelty up without new
rising edges, so read `longest_gap_s` and `novel_share`, not the event count, and
look at `cadence.png`: the red bands are where a viewer waits.

### Pass 4 — Before/after regression diff

After every revision, prove both that the intended fix changed pixels and that
unrelated regions stayed untouched:

```sh
visual-proof diff before.png after.png -o /tmp/vp-diff.png --json /tmp/vp-diff.json --fail-if-identical
visual-proof diff old.pdf new.pdf -o /tmp/vp-pages.png --fail-max-changed-pct 0
visual-proof diff old-pages/ new-pages/ -o /tmp/vp-pages --fail-max-changed-pct 0
```

`changed_pixels` is an exact count over colour and alpha, and the heat panel is
max-pooled, so one changed pixel in a large image is both counted and visible.
Two PDFs are compared page by page (`--page N` narrows it to one page); a
different page count fails the diff. Two directories are compared by filename; a
file present on one side only fails the diff. `--allow-unmatched` accepts either
when pages or files were added or removed on purpose. Inspect the heat-diff
alongside `changed_pixels`, `max_delta`, and `mean_abs_delta`.

### Visual screen walk (`walk`)

A repeatable building block used across engineering drafts and triad passes to
test **why every mark is on screen** (not merely whether its pixels look crisp)
and expose boundary/necessity disagreements between the builder (Worker) and an
independent cold reviewer (Cold Manager):

```sh
# 1. Optional pixel coordinate grid so boxes land accurately
visual-proof walk screen.png --grid-only -o /tmp/grid.png

# 2. Single walk (origin kind + plain-purpose 1-5 word red/green; absent:true draws a dashed box)
visual-proof walk screen.png walk.json -o /tmp/walk.png --html /tmp/walk.html

# 3. Cold blind Manager walk + automatic comparison against a locked Worker walk
#    (the blind runner sees ONLY screen.png, grid.png, and --context — never worker.json)
visual-proof walk screen.png --blind \
  --context "Sunday family Pitch on iPad; you looked away 5s to answer Grandma and looked back." \
  --role insider-user --runner codex --compare worker.json \
  -o /tmp/compare.png --html /tmp/compare.html --json /tmp/compare.json

# 4. Offline comparison of two already-locked walk JSONs
visual-proof walk screen.png worker.json manager.json -o /tmp/compare.png --html /tmp/compare.html
```

`walk.json` schema:

```json
{
  "author": "Worker",
  "title": "Pitch mid-trick",
  "coords": "px",
  "items": [
    {
      "box": [2018, 144, 160, 68],
      "status": "red",
      "kind": "pole-a",
      "label": "Undo button on live table",
      "idiom": "exit-friction",
      "absent": false,
      "note": "No undo exists in multiplayer Pitch; clean outline does not justify it."
    }
  ]
}
```

- **`kind` (optional origin tag):**
  - `room` — already exists in the real-world activity.
  - `distance` — genuinely repairs something moving to glass/distance broke.
  - `pole-a` — software-widget cliché that neither belongs in the room nor repairs distance (always `red`).
  - `pole-b` — decorative physical/vintage costume or unhelpful messy realism hiding sequence (always `red`).
- **Plain-purpose labels, never styling praise:** `label` answers *"What is this for?"* or *"Why does it fail?"* in 1–5 plain words — avoid empty visual adjectives (`calm`, `quiet`, `clean`, `crisp`, `sculpted`).
- **One control = one box in chrome/overlays:** never lump 2–3 distinct pills (`Video`, `Undo`, `Score`, `Last Trick`) into a single green box. Two-walk compare automatically flags **mega-box lumps**, **verdict flips**, **absent gaps**, and **unmatched regions** in PNG, HTML, and JSON.
- **Fresh walk + honest reads:** Worker passes never clone Pass N−1's JSON or fake 0-red rubber stamps; pass honest reads up to the Cold Manager.
- **Two-beat Cold Manager (`--blind`):** passes zero builder rubrics or fix lists. Beat 1 evaluates necessity, zero-translation decoding, Pole A/B, and 5-second look-away recovery *before* Beat 2 evaluates pixel craft.
- **What to walk:** walk **lived mid-action moments** (multiple pieces already in play, hard edge-case symbols like both Jokers) and **every newly built secondary surface** (such as a 3-round Score Pad) — never freeze the walk set on clean setup frames.

## Falsifiable verification gates

- `sheet --fail-low-contrast <range>`: rejects flat, muddy frames by global tonal
  range; `40` is a reasonable starting point.
- `crops --fail-blank`: rejects accidentally empty/clipped crop targets.
- `diff --fail-max-changed-pct <pct>` (`0` = any changed pixel) / `--fail-max-delta <n>`
  / `--fail-if-identical` (true only when not one pixel differs): enforces
  regression budgets or proves a revision had visible effect.
- `sequence --fail-pops` / `--fail-max-pops <n>`: blocks pops and stutters.
- `cadence --fail-gap <seconds>` / `--fail-frozen <seconds>`: blocks dead air.
- `pdf --fail-unembedded-fonts` / `--fail-bleed` (needs `--trim`) / `--fail-tac <pct>`
  (needs CMYK content or `--cmyk-profile`): enforces press-readiness before
  upload or print proof submission. A gate that cannot be evaluated is an error,
  never a pass.

Do not declare visual QA complete until every generated proof PNG from the latest
artifact revision has been visually inspected and any failed gates are resolved
or explicitly documented.
