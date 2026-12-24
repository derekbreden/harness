#!/usr/bin/env bash
# Gives a Claude Code cloud container Derek's rules, transcript search and `git why`. The cloud
# environment's setup script runs it from ~/.local/share/harness/checkout. Re-runnable.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ "$(uname)" != Linux ]; then
  echo "cloud/setup.sh is for cloud containers; run ./install.sh on the Mac" >&2
  exit 1
fi

mkdir -p "$HOME/.claude" "$HOME/.local/bin" "$HOME/Developer" "$HOME/.config/transcript-index"
rm -f "$HOME/.local/bin/git-save"
ln -sfn "$REPO/cloud/instructions.md" "$HOME/.claude/CLAUDE.md"
ln -sfn "$REPO/jsonl2md/jsonl2md.py" "$HOME/.local/bin/jsonl2md"
ln -sfn "$REPO/transcript-index/transcript_index.py" "$HOME/.local/bin/transcript-index"
chmod +x "$REPO/tools/git-remember/git-remember"
ln -sfn "$REPO/tools/git-remember/git-remember" "$HOME/.local/bin/git-remember"
[ -e "$HOME/Developer/harness" ] || ln -sfn "$REPO" "$HOME/Developer/harness"
printf '{"claude_web_dirs": ["~/Developer/biography/claude-chats"]}\n' > "$HOME/.config/transcript-index/sources.json"

# Register the session-start step, keeping any other user settings.
python3 - "$REPO/cloud/session-start.sh" <<'PY'
import json, pathlib, sys
path = pathlib.Path.home() / ".claude/settings.json"
settings = json.loads(path.read_text()) if path.exists() else {}
command = f"bash {sys.argv[1]}"
groups = settings.setdefault("hooks", {}).setdefault("SessionStart", [])
if not any(h.get("command") == command for g in groups for h in g.get("hooks", [])):
    groups.append({"hooks": [{"type": "command", "command": command, "timeout": 120}]})
path.write_text(json.dumps(settings, indent=2) + "\n")
PY

WHY="$REPO/tools/git-why"
if [ ! -x "$HOME/.local/bin/git-why" ] || [ "$WHY/src/main.rs" -nt "$HOME/.local/bin/git-why" ]; then
  cargo build -q --release --manifest-path "$WHY/Cargo.toml"
  install -m 755 "$WHY/target/release/git-why" "$HOME/.local/bin/git-why"
fi
