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
| [`visual-proof`](visual-proof/SKILL.md) | `visual-proof` | Contact sheets, grayscale value squint test, 150px thumbnail silhouette check, 1:1 loupe crops, print/YouTube safe zones, 5× amplified visual diffs, temporal frame-pop checks, dead-air cadence, and "Why is this here?" screen `walk` overlays (origin `kind` tags, idiom links, mega-box lump & flip diffing, and isolated `--blind` cold walks via `blind-run`) |
| [`golden-critiques`](golden-critiques/SKILL.md) | `golden-critiques` | Canonical UI taste specimens pairing real rendered screenshots with Derek's verbatim critiques, failure classes, Design Idiom links, a visual HTML gallery, and an isolated blind-critic calibration bench (`codex`/`claude`/`agy`/`dry-run`) |
| [`cold-arrival`](cold-arrival/SKILL.md) | `cold-arrival` | Clickable, spoiler-free, offline-first external-threshold journeys (`google-search`, `app-store`, `play-store`, `text-invite`, `email-inbox`, `desktop-download`, `qr-scan`) shared by Derek and bare-trigger blind evaluator agents (`render`, `brief`, `eval`, `gallery`, `validate`) |
| [`print-press`](print-press/SKILL.md) | `craft-press`, `press-python` | Shared WeasyPrint/Lulu Press spread, casewrap, speech-bubble, and web-asset plumbing; on-request PDF preflight (page count, MediaBox/TrimBox, embedded and intended fonts, image PPI, text safety margins, blank pages, links, plus optional raster warnings for unbled rims and near-black coverage) and per-page pixel diff |
| [`direct-shop`](direct-shop/SKILL.md) | `craft-shop` | Stamped static `docs/shop.js` compiler from repo `shop.json` that refuses to overwrite a hand-edited file, HTML/SKU/price/download-link parity audit, and landed unit-economics calculator reading private costs from a git-ignored `shop.costs.json` |
| [`voice-led-film`](voice-led-film/SKILL.md) | `voice-led-film` | Narrated films whose picture is drawn in code on the words: numbered stage folders with a contract and a `check.md` each, a deterministic scene kit (captions with the spoken word lit, chapter tracker), word timings checked against the script, a cue-sheet check that nothing holds past `max_hold_s`, stills with a text-size and safe-area check and a contact sheet, frame-exact headless-Chrome render with captions, chapters and a `visual-proof cadence` gate |
| [`audio-post`](audio-post/SKILL.md) | `audio-post` | ElevenLabs `eleven_v4` whole-script single-take capture (explicit `lockbox run`, capped takes), zero-stretch plosive-safe slicing (`<= -48 dBFS`), ear-reel take audit, constant-gain linear master, and loudness / true-peak / digital-silence / mono / `300–3400 Hz` phone-speaker QA against the project's own targets (defaults are the shortbigwords film master, `-16 LUFS`) |
| [`engineering-drawings`](engineering-drawings/SKILL.md) | `drawing-review` | Mechanical fabrication drawing craft workflow plus Poppler overview/crop renderer (`review-images.json`) honoring PDF CropBox and page rotation |
| [`pcb-gerber-check`](pcb-gerber-check/SKILL.md) | `gerber-check` | Independent RS-274X + Excellon + `shapely` audit of the fab bundle: clearance between connected copper groups, drills and annular rings, edge and NPTH pull-back, paste on copper, and, with a tscircuit `--netlist`, shorts, opens, and pads without paste. Fails on any file, command, or check it cannot complete. Plus 7-section pre-order PCBA checklist |

## Mounting into a repository

```sh
cd ~/Developer/<repo>
craft-mount add visual-proof print-press
craft-mount status
```

`~/Developer/harness/install.sh` installs every CLI onto `~/.local/bin/` and
re-syncs every repository under `~/Developer` that declares `.agents/craft.json`.
