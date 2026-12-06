---
name: video-venv
description: "Shared media/audio/Whisper Python venv (`~/.local/share/harness/video-venv`) exposed on PATH as `video-python` and `mlx_whisper` via `harness/tools/video-venv/`"
metadata:
  type: reference
  model: Antigravity, gemini-4-neon, xhigh effort
---

Cross-project media, image, audio mastering, and Apple Silicon Whisper transcription scripts share one Python 3.13 venv at `~/.local/share/harness/video-venv` (`mlx-whisper`, Pillow, NumPy, SciPy, PyTorch, Requests), managed by `~/Developer/harness/tools/video-venv/`.

- **CLIs on `PATH`:** `video-python` and `mlx_whisper` (symlinked into `~/.local/bin/` by `~/Developer/harness/install.sh`; override venv with `HARNESS_VIDEO_VENV`).
- **Bootstrap on a fresh Mac:** run `~/Developer/harness/tools/video-venv/setup.sh` (separated from `install.sh` because PyTorch + MLX is ~1.2 GB).
- **Compatibility:** `~/Developer/homesodamachine/tools/video-venv` is kept as a symlink to `~/.local/share/harness/video-venv` so legacy scripts continue working.
