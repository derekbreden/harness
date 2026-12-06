---
name: video-venv
description: "Shared media/audio Python venv (`~/.local/share/harness/video-venv`: Pillow, NumPy, SciPy, Requests) exposed on PATH as `video-python` via `harness/tools/video-venv/`; Whisper moved to Modal (`modal-whisper`)"
metadata:
  type: reference
  model: Antigravity, gemini-4-neon, xhigh effort
---

Cross-project media, image, and audio mastering scripts share one lightweight Python 3.13 venv at `~/.local/share/harness/video-venv` (Pillow, NumPy, SciPy, Requests — ~130 MB after moving Whisper to [[modal-cloud]] `modal-whisper` and dropping unused PyTorch/MLX), managed by `~/Developer/harness/tools/video-venv/`.

- **CLI on `PATH`:** `video-python` (symlinked into `~/.local/bin/` by `~/Developer/harness/install.sh`; override venv with `HARNESS_VIDEO_VENV`).
- **Bootstrap on a fresh Mac:** run `~/Developer/harness/tools/video-venv/setup.sh`.
- **Compatibility:** `~/Developer/homesodamachine/tools/video-venv` is kept as a symlink to `~/.local/share/harness/video-venv` so legacy scripts continue working.
