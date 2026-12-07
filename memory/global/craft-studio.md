---
name: craft-studio
description: "Shared per-repo craft studio library (`harness/craft/`), four-client mounter (`craft-mount`), `~/.local/bin/` craft CLIs, and `~/.local/share/harness/gerber-venv`"
metadata:
  type: reference
  model: Antigravity, gemini-4-neon, xhigh effort
---

Shared verification-backed craft modules live under `~/Developer/harness/craft/` and are mounted per repository via `craft-mount` (`~/Developer/harness/tools/craft-mount/`) so Turn-1 global context stays clean across Claude Code, Codex, OpenCode, and Antigravity.

- **Per-repo mounting (`craft-mount`):** each repository declares the modules it uses in `<repo>/.agents/craft.json`. `craft-mount add/remove/sync/status` writes repo-confined copies into `<repo>/.agents/skills/<module>/` (Antigravity, Codex, OpenCode) plus intra-repo relative symlinks `<repo>/.claude/skills/<module> -> ../../.agents/skills/<module>` (Claude Code), tracked via `.craft-managed` markers. `~/Developer/harness/install.sh` finishes with `craft-mount sync --all-under ~/Developer`.
- **Installed `~/.local/bin/` CLIs** (symlinked by `~/Developer/harness/install.sh`):
  - `craft-mount` — `list`, `add`, `remove`, `sync`, `status` for per-repo craft skills.
  - `visual-proof` (`craft/visual-proof/`, uses [[video-venv]] `video-python`) — contact sheets, grayscale squint, 150 px thumbnail silhouette, 1:1 loupe crops, safe-zone overlays, 5× visual diffs, temporal frame-pop checks.
  - `craft-press` and `press-python` (`craft/print-press/`, Homebrew Python with `PYTHONPATH` to `harness_press`; override via `HARNESS_PRESS_PYTHON`) — shared WeasyPrint/Lulu Press spread/casewrap/speech-bubble/web-asset helpers, PDF preflight, and pixel-exact PDF diff.
  - `craft-shop` (`craft/direct-shop/`) — static `docs/shop.js` compiler from `shop.json`, HTML/SKU/download-link parity audit, Stripe Payment Link verification, and landed unit-economics calculator.
  - `audio-post` (`craft/audio-post/`, uses [[video-venv]] `video-python`; override via `HARNESS_AUDIO_PYTHON`) — whole-script `eleven_v4` single-take capture, zero-stretch plosive-safe slicing, ear-reel speaker audit, `-16 LUFS` linear master, mono fold-down and phone-speaker translation QA.
  - `drawing-review` (`craft/engineering-drawings/`, Poppler `pdfinfo`/`pdftoppm`) — CropBox- and rotation-aware PDF overview/crop renderer writing `review-images.json`.
  - `gerber-check` (`craft/pcb-gerber-check/`) — independent RS-274X + Excellon + `shapely` copper island, inter-net clearance, drill/annular-ring, edge/NPTH pullback, and paste-to-pad verifier (`--render`, `--json`, `--fail-on-warn`).
- **Gerber venv:** `~/.local/share/harness/gerber-venv` (`shapely>=2.0`, `Pillow>=10.0`), bootstrapped by `~/Developer/harness/install.sh` or `~/Developer/harness/craft/pcb-gerber-check/setup.sh` (override with `HARNESS_GERBER_VENV` / `HARNESS_GERBER_PYTHON`).
