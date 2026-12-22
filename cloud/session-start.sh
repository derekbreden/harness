#!/usr/bin/env bash
# Runs as each cloud session starts: refreshes the rules, links the session's repositories under
# ~/Developer, completes their history and puts them on main. What it prints, the agent reads.
set -uo pipefail
HARNESS="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Whole history, so blame and `git why` credit the right commit. A checkout already over 200 MB
# leaves old file contents to be downloaded as they are read.
complete_history() {
  local filter=()
  [ "$(git -C "$1" rev-parse --is-shallow-repository)" = true ] || return 0
  [ "$(du -sm "$1/.git" | cut -f1)" -lt 200 ] || filter=(--filter=blob:none)
  timeout 80 git -C "$1" fetch -q --unshallow "${filter[@]}" origin
}

# Moves a checkout to main only when that leaves nothing behind: clean, and with every commit
# already on origin/main.
use_main() {
  local branch
  timeout 30 git -C "$1" fetch -q origin main || return 1
  [ -z "$(git -C "$1" status --porcelain)" ] || return 0
  git -C "$1" merge-base --is-ancestor HEAD origin/main || return 0
  branch="$(git -C "$1" branch --show-current)"
  if [ "$branch" != main ]; then
    if git -C "$1" rev-parse -q --verify refs/heads/main >/dev/null; then
      git -C "$1" merge-base --is-ancestor main origin/main || return 0
    fi
    git -C "$1" checkout -q -B main origin/main
  else
    git -C "$1" merge -q --ff-only origin/main
  fi
}

ready() {
  local name
  name="$(basename "$1")"
  complete_history "$1" >/dev/null 2>&1
  use_main "$1" >/dev/null 2>&1
  if [ "$(git -C "$1" rev-parse --is-shallow-repository)" = true ]; then
    echo "- $name: history is incomplete; run \`git fetch --unshallow origin\` before trusting blame"
  else
    echo "- $name: on $(git -C "$1" branch --show-current), whole history"
  fi
}

main() {
  local before start dir repo name repos=()
  before="$(git -C "$HARNESS" rev-parse HEAD)"
  if timeout 30 git -C "$HARNESS" pull -q --ff-only >/dev/null 2>&1 &&
    [ "$before" != "$(git -C "$HARNESS" rev-parse HEAD)" ]; then
    bash "$HARNESS/cloud/setup.sh" >/dev/null 2>&1 || echo "The harness setup failed; run bash $HARNESS/cloud/setup.sh to see why."
    git -C "$HARNESS" diff --quiet "$before" HEAD -- rules memory/global/MEMORY.md cloud/instructions.md ||
      { echo "Derek's rules changed since this container was built. These lines are current:"
        git -C "$HARNESS" diff -U0 "$before" HEAD -- rules memory/global/MEMORY.md cloud/instructions.md; }
  fi

  start="${CLAUDE_PROJECT_DIR:-$PWD}"
  [ ! -e "$start/.git" ] || start="$(dirname "$start")"
  for dir in "$start"/*/; do
    [ -e "$dir/.git" ] && repos+=("${dir%/}")
  done
  mkdir -p "$HOME/Developer"
  find "$HOME/Developer" -maxdepth 1 -type l -delete
  ln -sfn "$HARNESS" "$HOME/Developer/harness"
  for repo in "${repos[@]}"; do
    ln -sfn "$repo" "$HOME/Developer/$(basename "$repo")"
  done

  echo "Repositories, also linked under ~/Developer:"
  for repo in "${repos[@]}"; do ready "$repo" & done
  wait
  for repo in "${repos[@]}"; do
    name="$(basename "$repo")"
    if [ -s "$HARNESS/memory/projects/$name/MEMORY.md" ]; then
      printf '\nProject memory for %s (notes in ~/Developer/harness/memory/projects/%s/):\n' "$name" "$name"
      cat "$HARNESS/memory/projects/$name/MEMORY.md"
    fi
  done
  [ -d "$HOME/Developer/biography/claude-chats" ] ||
    printf '\nTranscript search has no claude.ai chats in this session: biography is not attached.\n'
}
main
exit 0
