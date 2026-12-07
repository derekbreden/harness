---
name: print-press
description: Build and verify Lulu Press books with WeasyPrint, Poppler, and craft-press. Use when laying out print books, composing hardcover casewraps, prepping archival paper plates, generating WebP reader assets, or running PDF preflight and 0-pixel regression diffs.
---

# Print Press

Shared pressroom toolkit (`press-python`, `craft-press`, `harness_press`) for single-source print books, Lulu Press hardcover casewraps and paperbacks, WebP web readers, PDF preflight, and per-page pixel diffs.

## Runtime

Always run Python book builders through `press-python` (resolves Homebrew `/opt/homebrew/bin/python3` with WeasyPrint, Pillow, `pdfplumber`, and `harness_press` on `PYTHONPATH`, avoiding venv PATH traps):

```sh
press-python path/to/build_book.py
craft-press specs
```

## Multi-Pass Press Workflow

### Pass 1: Lock Geometry & Spec
1. Pick or derive a canonical Lulu spec via `craft-press specs` or `harness_press.specs` (`lulu_casewrap_spec` / `lulu_perfect_bound_spec`).
2. Keep one canonical full-bleed spread canvas (`2 * trim_w + 0.25"` × `trim_h + 0.25"`) as the single source of truth for:
   - Trimmed screen Reader Spreads PDF (`build_reader_html`)
   - Full-bleed single-page Lulu Interior PDF (`build_lulu_interior_html`)
   - 1-page full-wrap Lulu Cover PDF (`build_casewrap_cover_html` + `compose_casewrap_image` / `casewrap_data_uri`)
3. For archival ink-on-cream illustrations, normalize off-white paper scans to exact archival hex (`normalize_paper`) and extend edge bleed strips (`extend_bleed_edges`) before compiling.

### Pass 2: Compile & Run Automated Preflight Gates
Run `craft-press preflight` on every print deliverable before visual proofing or upload:

```sh
craft-press preflight interior.pdf --spec lulu-8.5x8.5-cw-32 --check-raster
craft-press preflight cover.pdf --spec lulu-8.5x8.5-cw-32 --check-raster
```

Works identically on WeasyPrint Python PDFs and Rust-generated PDFs (e.g., `--spec lulu-9x7-pb-32 --strict`).

### Pass 3: Visual Proof & Zero-Regression Diff
1. Before refactoring layout plumbing or shared helpers, capture a baseline PDF or PNG directory.
2. After rebuilding, run `craft-press diff` to verify 0-pixel regression on every page:

```sh
craft-press diff baseline.pdf updated.pdf --dpi 150 --max-delta 0 --save-diffs /tmp/diffs
```

3. Rebuild web reader spreads, thumbnails, bleed-trimmed single pages, and the `1200×630` OG card via `harness_press.web_assets` (uses clean directory staging so stale `.webp` files never linger).

## Falsifiable Verification Gates

Every print book release passes these concrete checks before upload to Lulu Press:

- **Exact page count & boxes**: MediaBox and TrimBox on every page within `±0.02"` of the Lulu spec (`craft-press preflight`).
- **100% embedded, intentional fonts**: `pdffonts` reports `emb=yes` on every font and zero system-font fallback leaks (`Arial`, `Helvetica`, `Times`, `AppleColorEmoji`) unless explicitly allowlisted with `--allow-font`.
- **Image resolution & transparency**: Every raster meets the print PPI floor (`>= 300 PPI` strict, `>= 150 PPI` default, or explicitly documented `--allow-low-ppi` waiver), and any `smask` layers are audited.
- **Visible-MediaBox safety margins**: All visible text stays `>= 0.50"` inside outer trim and inner gutter edges (filtering clipped off-page spread text cleanly), with zero unintended blank pages and `0` link annotations.
- **Bleed continuity & ink coverage**: `--check-raster` reports no unbled white outer frames next to dark trim art and flags excessive dark-ink TAC proxy regions.
- **Zero-regression diff**: `craft-press diff` exits `0` with `max_delta == 0` when refactoring build plumbing without intentional visual changes.
