# video-venv

Shared media/audio/transcription Python venv (`mlx-whisper`, Pillow, NumPy, SciPy, PyTorch, Requests) at `~/.local/share/harness/video-venv`.

- **CLIs on `PATH`:** `video-python` and `mlx_whisper` are symlinked into `~/.local/bin/` by `~/Developer/harness/install.sh` (override venv location with `HARNESS_VIDEO_VENV`).
- **Bootstrap on a new Mac:** run `./setup.sh` (separated from `install.sh` because PyTorch + MLX is ~1.2 GB).
