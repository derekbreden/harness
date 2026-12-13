# walkguard

Production shell wrapper for `rg`, `grep`, `find`, `fd`, `bfs`, `ugrep`, and `ag`
that blocks accidental tree walks across `$HOME`, `~/Library`, iCloud Drive
(`Mobile Documents`), `/Users`, `/`, and offloaded agent transcript symlink farms.

## Why it exists

On 2026-11-26, a background `grep -rn ... /Users/derekbredensteiner` walked
iCloud Drive for 92 minutes and pulled 17.5 GB of offloaded files onto an 8 GB
M3 Mac (12.9 GB agent transcripts + 2.8 GB family photos). On macOS, iCloud
downloads continue in `bird` even after the reading process is killed.

## How it is wired

`install.sh` symlinks `rg`, `grep`, `find`, `fd`, `bfs`, `ugrep`, and `ag` under
`~/.local/bin/` to `tools/walkguard/walkguard`. Because `~/.local/bin` sits
ahead of `/opt/homebrew/bin` and `/usr/bin` on `PATH`, calls from Codex,
Antigravity, OpenCode, Claude CLI, and interactive shells pass through
`walkguard` before `exec`ing the real binary.

OpenCode's `opencode/shell-tools/bin/{find,grep}` wrappers prepend their own
`bin/` directory ahead of `~/.local/bin`, so both scripts invoke
`walkguard --check` before calling `bfs` / `ugrep`.

*(Note: Claude Code's Bash tool defines built-in shell functions for `grep` and
`find` that shadow `PATH`; `rg` still hits `~/.local/bin/rg`.)*

## What it blocks vs. allows

- **Blocks (exit 2):**
  - Recursive searches (`rg`, `fd`, `ag`, `ugrep`, `find`, `bfs`, or `grep -r`/`-R`)
    whose explicit path argument **or implicit `$PWD`** is `/`, `/Users`, `$HOME`,
    or `$HOME/Library` (except `find`/`bfs` with `-maxdepth 0` or `-maxdepth 1`
    and no `-L`).
  - Any recursive search targeting `Mobile Documents` (iCloud Drive).
  - Any symlink-following search (`-L`, `--follow`, `-R`, `-S`, `--dereference-recursive`)
    inside `~/.claude/projects`, `~/.codex/archived_sessions`,
    `~/.gemini/antigravity/brain`, or `~/.gemini/antigravity/conversations`, and
    any recursive text search on those four root directories.
- **Allows:**
  - Normal searches inside any project checkout (including searching *for* the
    text `"Mobile Documents"` — pattern arguments are distinguished from path
    arguments).
  - Non-recursive `grep` (pipes, single local files).
  - Explicit bypass when needed: `WALKGUARD_ALLOW=1 <command>`.
