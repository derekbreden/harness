# modal

Shared, lockbox-authenticated `modal`, `modal-python`, and `modal-whisper` wrappers installed into `~/.local/bin/` by `~/Developer/harness/install.sh`.

- **Venv:** `~/.local/share/harness/modal-venv` (Python 3.13, `requirements.txt`, override with `HARNESS_MODAL_VENV`).
- **Auth:** When `MODAL_TOKEN_ID` and `MODAL_TOKEN_SECRET` are unset, wraps execution with `lockbox run -e MODAL_TOKEN_ID=modal-token-id -e MODAL_TOKEN_SECRET=modal -- ...` without writing secrets to disk or printing values.
- **Shared GPU Whisper (`modal-whisper`):** Drop-in replacement for `mlx_whisper` backed by GPU-snapshotted Modal app `harness-whisper` (`faster-whisper` `turbo` on NVIDIA `L4`, `16 kHz` FLAC upload, exact `segments[].words[]` JSON). Pass `--local` or set `HARNESS_WHISPER_BACKEND=local` to fall back to local `mlx_whisper`.

```sh
modal app list
modal-python path/to/app.py deploy
modal-whisper deploy
modal-whisper audio.wav --language en --word-timestamps True --output-format json --output-dir out/
```
