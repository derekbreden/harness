---
name: craft-studio
description: "Shared per-repo craft studio library (`harness/craft/`), four-client mounter (`craft-mount`), `~/.local/bin/` craft CLIs, and `~/.local/share/harness/gerber-venv`"
metadata:
  type: reference
  model: Claude Code, claude-fable-5-2, max effort
---

Shared verification-backed craft modules live under `~/Developer/harness/craft/` and are mounted per repository via `craft-mount` (`~/Developer/harness/tools/craft-mount/`) so Turn-1 global context stays clean across Claude Code, Codex, OpenCode, and Antigravity.

- **Per-repo mounting (`craft-mount`):** each repository declares the modules it uses in `<repo>/.agents/craft.json`. `craft-mount add/remove/sync/status` writes repo-confined copies into `<repo>/.agents/skills/<module>/` (Antigravity, Codex, OpenCode) plus intra-repo relative symlinks `<repo>/.claude/skills/<module> -> ../../.agents/skills/<module>` (Claude Code), tracked via `.craft-managed` markers. `~/Developer/harness/install.sh` finishes with `craft-mount sync --all-under ~/Developer`.
- **Installed `~/.local/bin/` CLIs** (symlinked by `~/Developer/harness/install.sh`):
  - `craft-mount` — `list`, `add`, `remove`, `sync`, `status` for per-repo craft skills. `sync` rewrites only mounts that changed, never overwrites a hand-authored skill, and keeps in-place edits to a mounted copy unless `--force`; `status` exits 1 unless every mount is `ok`.
  - `visual-proof` (`craft/visual-proof/`, uses [[video-venv]] `video-python`) — contact sheets, grayscale squint, 150 px thumbnail silhouette, 1:1 loupe crops, safe-zone overlays, 5× visual diffs, temporal frame-pop checks.
  - `craft-press` and `press-python` (`craft/print-press/`, Homebrew Python with `PYTHONPATH` to `harness_press`; override via `HARNESS_PRESS_PYTHON`) — shared WeasyPrint/Lulu Press spread/casewrap/speech-bubble/web-asset helpers, PDF preflight, and pixel-exact PDF diff.
  - `craft-shop` (`craft/direct-shop/`) — stamped static `docs/shop.js` compiler from `shop.json` (`sync` refuses a hand-edited file unless `--force`), HTML/SKU/price/download-link parity audit, and landed unit-economics calculator reading private costs from a git-ignored `shop.costs.json` or `--costs FILE`; it cannot verify a Stripe Payment Link. Standard library only, Python 3.9+.
  - `audio-post` (`craft/audio-post/`, uses [[video-venv]] `video-python`; override via `HARNESS_AUDIO_PYTHON`) — ElevenLabs `eleven_v4` whole-script single-take capture (`record` is paid: wrap it as `lockbox run -e elevenlabs -- audio-post record …`; a bare call exits 2 and more than 3 takes needs `--allow-extra-takes`), zero-stretch plosive-safe slicing, ear-reel take audit, constant-gain linear master, and loudness / true-peak / digital-silence / mono / phone-speaker QA. Defaults are the shortbigwords film master's spec (`-16 LUFS`, `<= -1.75 dBTP`, no digital silence); pass a project's own targets, and `--allow-digital-silence` for a film with scripted silent beats.
  - `drawing-review` (`craft/engineering-drawings/`, Poppler `pdfinfo`/`pdftoppm`) — CropBox- and rotation-aware PDF overview/crop renderer writing `review-images.json`.
  - `gerber-check` (`craft/pcb-gerber-check/`) — independent RS-274X + Excellon + `shapely` fab-bundle verifier: clearance between connected copper groups, drill/annular-ring, edge/NPTH pull-back, paste on copper, and, with `--netlist <board>.circuit.json` (tscircuit), shorts, opens, and pads without paste. Exit `0` only when every check ran and passed (`1` a gate failed, `2` unreadable input, `3` a check was not run); also `--render`, `--json`, `--drill-format`.
- **Gerber venv:** `~/.local/share/harness/gerber-venv` (`shapely>=2.0`, `Pillow>=10.0`), bootstrapped by `~/Developer/harness/install.sh` or `~/Developer/harness/craft/pcb-gerber-check/setup.sh` (override with `HARNESS_GERBER_VENV` / `HARNESS_GERBER_PYTHON`).
