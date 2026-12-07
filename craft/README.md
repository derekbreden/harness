# Craft Studio Library

Shared, verification-backed craft modules mounted per-repository via
[`craft-mount`](../tools/craft-mount/README.md).

Nothing under `craft/` loads globally at Turn 1. Each product repository
declares only the modules it uses in `.agents/craft.json`, keeping Turn-1
trigger descriptions crisp and relevant while compounding verification benches
across projects.

## Extraction rule

Every module here combines an **executable verification bench** with a
**repeatable multi-pass procedure (`SKILL.md`)**. Modules are extracted only
when real repositories share the failure mode and re-wiring the donor
repositories leaves them smaller, cleaner, and better verified than before.

## Modules

| Module | CLI (`~/.local/bin/`) | What it verifies and automates |
| --- | --- | --- |
| [`visual-proof`](visual-proof/SKILL.md) | `visual-proof` | Contact sheets, grayscale value squint test, 150px thumbnail silhouette check, 1:1 loupe crops, print/YouTube safe zones, 5× amplified visual diffs, temporal frame-pop checks |
| [`print-press`](print-press/SKILL.md) | `craft-press`, `press-python` | Shared WeasyPrint/Lulu Press spread, casewrap, speech-bubble, and web-asset plumbing; PDF preflight (MediaBox/TrimBox, embedded/system fonts, PPI, trim/gutter margins, TAC) and pixel-exact PDF diff |
| [`direct-shop`](direct-shop/SKILL.md) | `craft-shop` | Canonical static `docs/shop.js` compiler from repo `shop.json`, HTML/SKU/download-link parity audit, Stripe Payment Link check, and landed unit-economics calculator |
| [`audio-post`](audio-post/SKILL.md) | `audio-post` | Whole-script `eleven_v4` single-take capture, zero-stretch plosive-safe slicing (`<= -48 dBFS`), ear-reel speaker audit, constant-gain `-16 LUFS` linear master, mono fold-down & `300–3400 Hz` phone-speaker translation QA |
| [`engineering-drawings`](engineering-drawings/SKILL.md) | `drawing-review` | Mechanical fabrication drawing craft workflow plus Poppler overview/crop renderer (`review-images.json`) honoring PDF CropBox and page rotation |
| [`pcb-gerber-check`](pcb-gerber-check/SKILL.md) | `gerber-check` | Independent EDA-agnostic RS-274X + Excellon + `shapely` copper island, short/open, minimum inter-net clearance, edge clearance, and paste audit plus 7-section pre-order PCBA checklist |

## Mounting into a repository

```sh
cd ~/Developer/<repo>
craft-mount add visual-proof print-press
craft-mount status
```

`~/Developer/harness/install.sh` installs every CLI onto `~/.local/bin/` and
re-syncs every repository under `~/Developer` that declares `.agents/craft.json`.
