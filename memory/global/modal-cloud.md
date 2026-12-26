---
name: modal-cloud
description: "Shared harness Modal CLI (`modal`, `modal-python` in `~/.local/bin/`) backed by `~/.local/share/harness/modal-venv` and lockbox `modal-token-id` + `modal` for workspace `derekbreden`"
metadata:
  type: reference
  model: Antigravity, gemini-4-neon, xhigh effort
---

Modal (`derekbreden` workspace) is configured via `~/Developer/harness/tools/modal/` (`install.sh`) for GPU and parallel CPU work that finishes sooner there than on this M3. Derek, 2026-12-06: "tell me what it is going to cost me in time to results for me - because that's the whole point", then "please move anything and everything that is faster on Modal."

- **CLIs on `PATH`:** `~/.local/bin/modal`, `~/.local/bin/modal-python`, and `~/.local/bin/modal-whisper` wrap `~/.local/share/harness/modal-venv` (Python 3.13, `modal==1.7.0`, override with `HARNESS_MODAL_VENV`) and inject credentials via [[lockbox-secrets]] (`lockbox run -e MODAL_TOKEN_ID=modal-token-id -e MODAL_TOKEN_SECRET=modal -- ...`) whenever those env vars are unset. A compatibility symlink remains at `~/.local/share/hsm/modal-venv`.
- **Lockbox quirk:** `modal`'s default lockbox env var is `MODAL_API_KEY`, whereas the Modal SDK requires `MODAL_TOKEN_SECRET` alongside `MODAL_TOKEN_ID`. Always use `modal` / `modal-python` / `modal-whisper` or explicit `-e MODAL_TOKEN_ID=modal-token-id -e MODAL_TOKEN_SECRET=modal` (never print values).
- **Modal 1.7.0 `.map()` quirk:** wrapping `fn.map(...)` in `zip(...)` triggers `RuntimeError: aclose(): asynchronous generator is already running` on teardown; iterate with `enumerate(fn.map(...))`, `list(fn.map(...))`, or `spawn()` + `.get()`.
- **Playwright Chromium GPU quirk on Modal `L4`:** default `headless=True` uses `chrome-headless-shell` (SwiftShader CPU). Use full `channel="chromium"` with `--use-gl=angle --use-angle=gl-egl` (NVIDIA OpenGL ES 3.2); avoid `--use-angle=vulkan` because Skia's headless Vulkan compositor drops SVG `<path>` elements.
- **Starter plan GPU ceiling:** `derekbreden` is on Modal Starter ($0/mo + $30/mo free credits), which caps **concurrent GPUs at 10** workspace-wide (CPU apps do not count). Keep GPU apps capped below 10 with short `scaledown_window` (`30–45 s`) so idle GPUs don't burn credits or hold quota slots across bursts.
- **Deployed default apps (faster than local M3):**
  - `hsm-blender` — Blender `5.1.2` Cycles `OPTIX` on `L40S` with GPU snapshots (`max_containers=6`, `scaledown_window=30`, `homesodamachine/tools/render/modal_blender.py`).
  - `gametable-blender` — the same Blender `5.1.2` Cycles `OPTIX` on `L40S` image and GPU snapshots (`max_containers=6`, `scaledown_window=40`, `gametable/tools/render/modal_app.py`); `gametable/tools/blender run <job>:<function>` runs any function in `gametable/model/gametable/jobs/` and returns what it writes under `out/`; inputs over 200 KB are cached by hash in the Volume `gametable-blobs`. A warm call returns a small render in about 2 s.
  - `sbw-render` — `shortbigwords` 20-container parallel Chromium + `bt709` FFmpeg (`shortbigwords/film/modal_render.py`, CPU-only).
  - `hsm-explainer-render` — *How Carbonation Works* 8-container parallel NVIDIA `L4` EGL WebGL + `bt709` FFmpeg (`max_containers=8`, `scaledown_window=45`, `homesodamachine/marketing/video/how-carbonation-works/modal_render.py`, default in `render.mjs`).
  - `harness-whisper` — GPU-snapshotted `faster-whisper` (`turbo` / `small.en`) on `L4` (`max_containers=2`, `scaledown_window=45`, `harness/tools/modal/modal_whisper.py`, default in `hsm-marketing film-narration` and `shortbigwords/film/record_voice.py`; bypasses PyAV via `ffmpeg` float32 PCM pipe).
- **Deployed opt-in burst apps (local M3 wins single/warm runs; Modal wins large parallel/clean runs):**
  - `hsm-firmware` — pre-warmed 8-vCPU PlatformIO ESP32 builder (`homesodamachine/tools/firmware/modal_pio.py`); warm local incremental is faster (`32 s` vs `51 s` for 3 boards), while Modal wins `4–6×` when `.pio/build` is clean/wiped.
  - `hsm-slicer` — Bambu Studio `v02.08.02.61` headless Xvfb slicer (`homesodamachine/tools/slicer/modal_slicer.py`); M3 is `~2.2×` faster single-plate (`13 s` vs `29 s`) and ties at 4 plates (`42 s`), plus Linux x86_64 routes Tree Supports differently (`38%` overlap on supports, `100%` on walls) — use only for 6+ plate sweeps.
- Run `modal app list` to inspect active workspace apps.
- **Spend:** `modal billing summary` shows the month's metered cost against the $30 credit, and `modal billing report --for today --json` gives each app's cost for the UTC day. On 2026-12-14 the month's metered cost was $56.95, so the credit was already spent and GPU time was billed; one night of three agents building and rendering the gametable scene on `L40S` cost about $8 in its first 1.5 hours.
