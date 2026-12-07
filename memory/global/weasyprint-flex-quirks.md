---
name: weasyprint-flex-quirks
description: WeasyPrint 68.1 mis-sizes a flex container nested in a flex row (drops `gap`, doubles margins); use inline-block rows with margins
metadata:
  type: reference
  model: Claude Code, claude-fable-5-2, max effort
---

WeasyPrint 68.1 (Homebrew `/opt/homebrew/bin/python3`, the interpreter `press-python` uses) lays out a flex container nested inside another flex row incorrectly. Measured 2026-12-07 on a dense one-page poster:

- **`gap` is left out of the nested container's content width.** Three 20 pt boxes with 20 pt gaps measure 60 pt wide; shrinkable children collapse (a 3.1 pt swatch became a hairline) and unshrinkable text overflows into the next item.
- **A nested flex container's margin is applied twice**, so replacing `gap` with margins on the same structure does not fix it.
- **What works:** make a content-sized row a plain inline row — a `display: block; white-space: nowrap` parent with `inline-block` children spaced by margins. Flex `gap` is fine in containers with definite sizes.
- **How it shows:** legend or chip rows whose items touch, run past their column, or lose small swatches. Three sample crops missed it; tiling the whole sheet at 100% caught it.
