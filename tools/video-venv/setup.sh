#!/usr/bin/env bash
# Create or update the shared media/audio/Whisper Python venv (~/.local/share/harness/video-venv).
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="${HARNESS_VIDEO_VENV:-$HOME/.local/share/harness/video-venv}"
PY="${HARNESS_PYTHON:-/opt/homebrew/opt/python@3.13/bin/python3.13}"
[ -x "$PY" ] || PY="$(command -v python3)"

mkdir -p "$(dirname "$VENV")"
if command -v uv >/dev/null 2>&1; then
  [ -x "$VENV/bin/python" ] || uv venv --python "$PY" "$VENV"
  uv pip install --python "$VENV/bin/python" -r "$DIR/requirements.txt"
else
  [ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
  "$VENV/bin/pip" install -r "$DIR/requirements.txt"
fi
echo "video-venv ready at $VENV"
