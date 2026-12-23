# Memory

All public global and project memory lives here and is shared across Claude Code, Codex, OpenCode, and Antigravity.

- `global/` — cross-project facts about Derek's Mac, tools, and agent harnesses (`MEMORY.md` + `TOOLING.md` + topic notes). `MEMORY.md` is loaded globally in every harness.
- `projects/<project>/` — public project-scoped memory (`homesodamachine`, `shortbigwords`, `polite-confessions`, `harness`). `install.sh` symlinks each project's `~/.claude/projects/<encoded-cwd>/memory` here so Claude Code reads and writes directly into this repo.

Everything in this directory is **public** (published in `derekbreden/harness`). Private repositories (such as `biography`) and private personal folders stay local-only outside `harness`.

See [`../docs/memory.md`](../docs/memory.md) for note format, public-only boundary, and commit provenance rules for every memory change.
