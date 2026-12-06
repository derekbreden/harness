---
name: modal-cloud
description: "Shared harness Modal CLI (`modal`, `modal-python` in `~/.local/bin/`) backed by `~/.local/share/harness/modal-venv` and lockbox `modal-token-id` + `modal` for workspace `derekbreden`"
metadata:
  type: reference
  model: Antigravity, gemini-4-neon, xhigh effort
---

Modal (`derekbreden` workspace) is configured via `~/Developer/harness/tools/modal/` (`install.sh`) for offloading heavy GPU and parallel CPU rendering off the 8 GB M3 laptop.

- **CLIs on `PATH`:** `~/.local/bin/modal` and `~/.local/bin/modal-python` wrap `~/.local/share/harness/modal-venv` (Python 3.13, `modal==1.7.0`, override with `HARNESS_MODAL_VENV`) and inject credentials via [[lockbox-secrets]] (`lockbox run -e MODAL_TOKEN_ID=modal-token-id -e MODAL_TOKEN_SECRET=modal -- ...`) whenever those env vars are unset. A compatibility symlink remains at `~/.local/share/hsm/modal-venv`.
- **Lockbox quirk:** `modal`'s default lockbox env var is `MODAL_API_KEY`, whereas the Modal SDK requires `MODAL_TOKEN_SECRET` alongside `MODAL_TOKEN_ID`. Always use `modal` / `modal-python` or explicit `-e MODAL_TOKEN_ID=modal-token-id -e MODAL_TOKEN_SECRET=modal` (never print values).
- **Modal 1.7.0 `.map()` quirk:** wrapping `fn.map(...)` in `zip(...)` triggers `RuntimeError: aclose(): asynchronous generator is already running` on teardown; iterate with `enumerate(fn.map(...))`, `list(fn.map(...))`, or `spawn()` + `.get()`.
- **Deployed apps:** `hsm-blender` (Blender `5.1.2` Cycles `OPTIX` on `L40S` with GPU memory snapshots; see `homesodamachine` `tools/render/modal_blender.py`) and `sbw-render` (`shortbigwords` Chromium/FFmpeg). Run `modal app list` to inspect active workspace apps.
