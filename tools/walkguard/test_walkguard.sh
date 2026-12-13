#!/usr/bin/env bash
set -euo pipefail

WG="$(cd "$(dirname "$0")" && pwd)/walkguard"
PASS=0
FAIL=0

expect_block() {
  local label="$1"
  shift
  local out
  if out="$("$@" 2>&1)"; then
    echo "FAIL (expected block, got allow): $label"
    FAIL=$((FAIL + 1))
  else
    local rc=$?
    if [ "$rc" -eq 2 ] && echo "$out" | grep -q "walkguard"; then
      PASS=$((PASS + 1))
    else
      echo "FAIL (expected exit 2 + walkguard msg, got rc=$rc): $label -> $out"
      FAIL=$((FAIL + 1))
    fi
  fi
}

expect_allow() {
  local label="$1"
  shift
  local out
  if out="$("$@" 2>&1)"; then
    PASS=$((PASS + 1))
  else
    local rc=$?
    echo "FAIL (expected allow, got rc=$rc): $label -> $out"
    FAIL=$((FAIL + 1))
  fi
}

# Broad roots blocked
expect_block "grep -rn on HOME" "$WG" --check grep -rn "needle" "$HOME"
expect_block "grep -r on ~/" "$WG" --check grep -r "needle" "~/"
expect_block "rg on HOME/Library" "$WG" --check rg "needle" "$HOME/Library"
expect_block "find on /" "$WG" --check find / -name foo
expect_block "fd on /Users" "$WG" --check fd foo /Users
expect_block "implicit PWD at HOME for rg" bash -c "cd \"\$HOME\" && \"$WG\" --check rg needle"
expect_block "implicit PWD at HOME for grep -rn" bash -c "cd \"\$HOME\" && \"$WG\" --check grep -rn needle"

# iCloud Mobile Documents blocked
expect_block "rg on Mobile Documents" "$WG" --check rg "needle" "$HOME/Library/Mobile Documents/com~apple~CloudDocs/Agent transcripts"
expect_block "find on Mobile Documents" "$WG" --check find "$HOME/Library/Mobile Documents"

# Offloaded transcript symlink farms blocked
expect_block "rg -L on ~/.claude/projects" "$WG" --check rg -L "needle" "$HOME/.claude/projects"
expect_block "rg on ~/.claude/projects root" "$WG" --check rg "needle" "$HOME/.claude/projects"
expect_block "grep -R on ~/.codex/archived_sessions" "$WG" --check grep -R "needle" "$HOME/.codex/archived_sessions"
expect_block "find -L on ~/.gemini/antigravity/brain" "$WG" --check find -L "$HOME/.gemini/antigravity/brain"
expect_block "find -L on ~/.gemini/antigravity/conversations" "$WG" --check find -L "$HOME/.gemini/antigravity/conversations"
expect_block "rg on ~/.gemini/antigravity/conversations root" "$WG" --check rg "needle" "$HOME/.gemini/antigravity/conversations"

# Legitimate searches allowed
expect_allow "rg searching FOR 'Mobile Documents' inside repo" "$WG" --check rg "Mobile Documents" "$HOME/Developer/harness"
expect_allow "grep -rn searching FOR HOME string inside repo" "$WG" --check grep -rn "$HOME" "$HOME/Developer/harness"
expect_allow "non-recursive grep in HOME" bash -c "cd \"\$HOME\" && \"$WG\" --check grep needle .zshrc"
expect_allow "find HOME -maxdepth 1 (non-following)" "$WG" --check find "$HOME" -maxdepth 1
expect_allow "rg inside local antigravity scratch without -L" "$WG" --check rg "needle" "$HOME/.gemini/antigravity/brain/00000000-0000-0000-0000-000000000000/scratch"
expect_allow "WALKGUARD_ALLOW=1 overrides block" env WALKGUARD_ALLOW=1 "$WG" --check rg "needle" "$HOME"
expect_allow "rg --version allowed" "$WG" --check rg --version

echo "$PASS/$((PASS + FAIL)) walkguard checks passed"
[ "$FAIL" -eq 0 ]
