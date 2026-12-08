---
name: modal-film-render
description: "Living-stills 1080p film rendering defaults to Modal cloud app sbw-render in workspace derekbreden via modal-python (~/.local/share/harness/modal-venv) and lockbox keys modal-token-id + modal"
metadata:
  type: reference
  model: Antigravity, gemini-4-neon, xhigh effort
---

`film/render.mjs` (`--stills`, `--render`) and `film/modal_render.py` dispatch living-stills Chromium + `bt709` FFmpeg rendering to Modal cloud containers by default, keeping heavy Chrome/x264 RAM and CPU load off this Mac.

- **Deployed app:** `sbw-render` (`SceneRenderer`) in Modal workspace `derekbreden` (Debian slim Python 3.13 + Playwright Chromium + FFmpeg, 4 vCPU / 4 GB RAM per container, up to 20 parallel containers, `scaledown_window=180s`).
- **Asset transport:** ~16 MB stage + artwork bundle uploaded once per content SHA-256 to Modal Volume `sbw-render-assets`; each container encodes its scene directly into `bt709` H.264 High@L4.1 `CRF 16` (`timescale=30000`) so local final mux is a ~7s `-c:v copy` stream copy.
- **Local runtime & credentials:** uses `modal-python` (`~/.local/bin/modal-python` / `~/.local/share/harness/modal-venv`, override via `SBW_MODAL_PYTHON`) and [[lockbox-secrets]] keys `modal-token-id` + `modal` (never printed; loaded inside `film/modal_render.py`).
- **One-command rebuild:** `video-python film/build_film.py` runs `layers → clock → master → audit → render → youtube`.
- **Redeploy after editing `film/modal_render.py`:**

```sh
modal-python film/modal_render.py deploy
```

- **Local fallback / preview:** pass `--local` (or `SBW_RENDER_BACKEND=local`) to `node film/render.mjs`, or `--serve` for interactive browser scrubbing.
- **Voice alignment:** `film/record_voice.py` records through the shared `harness_audio` recorder (`harness/craft/audio-post`), which aligns words with `~/.local/bin/modal-whisper` (`harness-whisper` GPU `turbo` on Modal `L4`); there is no local fallback.
