#!/usr/bin/env bash
# Create or update the shared PCB Gerber verification venv (~/.local/share/harness/gerber-venv).
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="${HARNESS_GERBER_VENV:-$HOME/.local/share/harness/gerber-venv}"
PY="${HARNESS_PYTHON:-/opt/homebrew/opt/python@3.13/bin/python3.13}"
[ -x "$PY" ] || PY="$(command -v python3)"

UV_BIN=""
if command -v uv >/dev/null 2>&1; then
  UV_BIN="$(command -v uv)"
elif [ -x "$HOME/.platformio/penv/bin/uv" ]; then
  UV_BIN="$HOME/.platformio/penv/bin/uv"
fi

mkdir -p "$(dirname "$VENV")"
if [ -n "$UV_BIN" ]; then
  [ -x "$VENV/bin/python" ] || "$UV_BIN" venv --python "$PY" "$VENV"
  "$UV_BIN" pip install --python "$VENV/bin/python" -r "$DIR/requirements.txt"
else
  [ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
  "$VENV/bin/pip" install -r "$DIR/requirements.txt"
fi
echo "gerber-venv ready at $VENV"
