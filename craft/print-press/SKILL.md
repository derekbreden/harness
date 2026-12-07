---
name: print-press
description: Build and verify Lulu Press books with WeasyPrint, Poppler, and craft-press. Use when laying out print books, composing hardcover casewraps, prepping archival paper plates, generating WebP reader assets, or running PDF preflight and 0-pixel regression diffs.
---

# Print Press

Shared pressroom toolkit (`press-python`, `craft-press`, `harness_press`) for single-source print books, Lulu Press hardcover casewraps and paperbacks, WebP web readers, PDF preflight, and per-page pixel diffs.

## Runtime

Run Python book builders through `press-python`. It puts `harness_press` on `PYTHONPATH` and uses Homebrew's `/opt/homebrew/bin/python3` (or `HARNESS_PRESS_PYTHON`), so a venv earlier on `PATH` is not picked up:

```sh
press-python path/to/build_book.py
craft-press specs
```

That interpreter needs WeasyPrint and Pillow; `craft-press preflight` also needs `pdfplumber` and Poppler. A missing module is reported in one line naming the module and the interpreter.

## Multi-Pass Press Workflow

### Pass 1: Lock Geometry & Spec
1. Pick or derive a canonical Lulu spec via `craft-press specs` or `harness_press.specs` (`lulu_casewrap_spec` / `lulu_perfect_bound_spec`). Spine widths follow Lulu's published casewrap table (24–800 pages) and perfect-bound formula (`pages / 444 + 0.06"`; `460` for magazine paper).
2. Keep one canonical full-bleed spread canvas (`2 * trim_w + 0.25"` × `trim_h + 0.25"`) as the single source of truth for:
   - Trimmed screen Reader Spreads PDF (`build_reader_html`)
   - Full-bleed single-page Lulu Interior PDF (`build_lulu_interior_html`)
   - 1-page full-wrap Lulu Cover PDF (`build_casewrap_cover_html` + `compose_casewrap_image` / `casewrap_data_uri`)
3. For archival ink-on-cream illustrations, normalize off-white paper scans to exact archival hex (`normalize_paper`) and extend edge bleed strips (`extend_bleed_edges`) before compiling.

### Pass 2: Preflight Before an Upload
Preflight is a bench to run on request: before a Lulu upload, or when asked what a PDF's print problems are. Builds do not run it.

```sh
craft-press preflight interior.pdf --spec lulu-8.5x8.5-cw-32 --expect-font Literata --expect-font Lexend --check-raster
craft-press preflight cover.pdf --spec lulu-8.5x8.5-cw-32 --expect-font Literata --check-raster
```

- `--spec NAME`, or `--trim-w`, `--trim-h` and `--pages` together, turns on the geometry gates. Without a spec the result line reads `geometry not checked (no spec)`.
- `--expect-font FAMILY` (repeatable) names the families the book intends to use; any other embedded font is an error. Without it, fallback fonts are caught only by a denylist of system faces, and the output says so.
- `--check-raster` rasterizes each page at 72 DPI and adds the two raster warnings below.
- `--strict` makes warnings fail. `--json` prints the full report.

Exit status: `0` pass, `1` a gate failed, `2` usage error.

### Pass 3: Visual Proof & Zero-Regression Diff
1. Before refactoring layout plumbing or shared helpers, capture a baseline PDF or PNG directory.
2. After rebuilding, run `craft-press diff`; it exits `0` only when every page matches within `--max-delta`:

```sh
craft-press diff baseline.pdf updated.pdf --max-delta 0 --save-diffs /tmp/diffs
```

   A zero delta proves the pages render identically at that DPI. It does not cover link annotations, page boxes, or metadata; run preflight for those. The default is 144 DPI, two pixels per PDF point, so a page sized in whole or half points rasterizes to whole pixels. At other DPIs a page can end in a partly covered column (8.75" at 150 DPI is 1312.5 px) that shows differences lying underneath the art at the page edge.
3. Rebuild web reader spreads, thumbnails, bleed-trimmed single pages, and the `1200×630` OG card via `harness_press.web_assets`. Each run replaces the `spreads/`, `thumbs/` and `pages/` folders whole, so stale `.webp` files never linger.

## What the Preflight Gates Check

| Gate | Result | Checks | Does not see |
| --- | --- | --- | --- |
| Page count | error | Pages match the spec (interior count; cover 1) | Anything without a spec |
| Page size | error | Every MediaBox within `±0.02"` of the spec | Anything without a spec |
| TrimBox | error | A TrimBox separate from the MediaBox within `±0.02"` of trim | PDFs with no separate TrimBox: trim is assumed at the bleed inset and the output says `Trim: assumed` |
| Embedded fonts | error | `pdffonts` reports `emb=yes` for every font | — |
| Intended fonts | error | With `--expect-font`: every embedded font belongs to a named family. Without: a denylist of system faces (Arial, Helvetica, Times, Verdana, Hiragino, Apple Color Emoji, …) | Without `--expect-font`, a fallback to a face that is not on the denylist |
| Image resolution | error under 150 PPI, warning under 300 PPI | Effective PPI of each placed raster | — |
| Transparency | warning | Counts SMask layers | Whether the press flattens them well |
| Text safety margin | error | Every text word `>= 0.50"` inside trim; the gutter side follows page parity | Images, vector art, and text drawn as outlines or raster |
| Blank pages | error | Pages with nothing drawn except fills covering the whole page | — |
| Links | error on interior and cover, warning on reader | Link annotations | — |
| Unbled rim (`--check-raster`) | warning | A near-white outer edge beside a different colour just inside trim | Art that is itself white at the edge |
| Near-black coverage (`--check-raster`) | warning | More than 15% of a page with every RGB channel `<= 51` | Total ink coverage, which needs the printer's ICC profile |

## Waivers

| Flag | Effect |
| --- | --- |
| `--allow-low-ppi N` | Lowers both image-resolution floors to `N` |
| `--allow-margin-in N` | Lowers the outer and gutter text floors to `N` inches |
| `--allow-gutter-in N` | Lowers the gutter text floor only |
| `--allow-font TEXT` | Skips the font check for names containing `TEXT` |
| `--allow-smask` | Drops the transparency warning |
| `--allow-blank-pages` | Accepts blank pages |

Every waiver in force prints as a `WAIVED:` line. A pass under waivers is a pass of the lowered gate only: when reporting a result, name the waivers and report the measured value (minimum PPI, worst margin) alongside it.
