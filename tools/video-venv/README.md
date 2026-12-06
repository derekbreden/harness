# video-venv

Shared media/audio Python venv (Pillow, NumPy, SciPy, Requests) at `~/.local/share/harness/video-venv`. Whisper transcription runs on Modal via `modal-whisper` (`harness-whisper`).

- **CLI on `PATH`:** `video-python` is symlinked into `~/.local/bin/` by `~/Developer/harness/install.sh` (override venv location with `HARNESS_VIDEO_VENV`).
- **Bootstrap on a new Mac:** run `./setup.sh`.
