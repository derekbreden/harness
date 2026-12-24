# git-remember

Records changes into shared, forward-only Git history with provenance trailers and syncs to `origin` in one step. Write-side companion to [`git why`](../git-why/README.md) (`gitrememberwhy.com`).

## Usage

```sh
# Typical record (auto-fills Session: and Model: from jsonl2md whoami):
git remember -m "subject line" \
  --body "Optional explanation." \
  --experience "I was asked to ..., so I ..." \
  --derek "Derek's verbatim words" \
  -- path/a path/b

# Multi-paragraph message via stdin:
git remember -F - --experience "..." --derek "..." -- path/a <<'EOF'
subject line

Longer body explaining what changed and why.
EOF

# Sync already-committed local work when back online:
git remember

# Preview message and scope without mutating git:
git remember --dry-run -m "subject" -- path/a
```

## Behavior

- **Path-scoped:** stages and commits only the paths you pass, leaving unrelated edits and other sessions' staged files intact.
- **Provenance native:** reads `Session:` and `Model:` from `jsonl2md whoami` (when inside an agent session) and merges `--experience`, `--derek` (repeatable, wrapped onto space-indented lines for multi-line quotes), `--co-authored-by`, and `--claude-session` into one contiguous Git trailer block readable by `git why`.
- **Says what it couldn't record:** the lookup gets 60 seconds, because one took 36 on a busy Mac. If it still fails, the commit holds the conversation's id, which leads to the rest, and the tool prints what is missing. Blank lines in a quote are kept where Derek typed them, and a message whose trailers git couldn't read back is not recorded.
- **Forward-only sync:** pushes to `origin/<branch>`, cleanly rebasing only brand-new unpushed commits via `git rebase --autostash` if another session or scheduled sync advanced `origin` concurrently. Never amends or force-pushes.
- **Honest offline fallback:** if `origin` is unreachable, keeps the commit locally, reports clearly, and exits `2` so `git remember` (with no arguments) can sync once online.
- **Hook-friendly:** if a repo's `post-commit` hook already pushed the commit (such as `homesodamachine`'s `hsm-land`), detects that `origin/<branch>` already holds `HEAD` and finishes cleanly without pushing twice.

## Install & test

`~/Developer/harness/install.sh` (and `cloud/setup.sh` in cloud containers) links `tools/git-remember/git-remember` to `~/.local/bin/git-remember`.

```sh
python3 -m unittest ~/Developer/harness/tools/git-remember/test_git_remember.py
```
