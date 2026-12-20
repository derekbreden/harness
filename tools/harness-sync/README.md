# harness-sync

Deterministic cross-client parity checker and repair CLI across `~/Developer/*` repositories and local Claude Code, Codex, OpenCode, and Antigravity configs.

```sh
harness-sync --check          # read-only audit (default); exits 0 when clean, 1 on drift
harness-sync --fix            # repair safe mechanical drift (shims, memory wiring, stray reader JSONs)
harness-sync --check --json   # machine-readable JSON output
```

## What it checks

1. **`AGENTS.md` / `CLAUDE.md` / `GEMINI.md` parity:** every directory with `AGENTS.md` (including subdirectories such as `derekbreden.com/{grail,idioms}`) has a sibling `@AGENTS.md` `CLAUDE.md` shim; flags standalone `CLAUDE.md` files missing `AGENTS.md` and stale/conflicting `GEMINI.md` files.
2. **Public project memory wiring:** every project under `~/Developer/harness/memory/projects/<project>/` has `<repo>/.agents/rules/memory-index.md` (Antigravity), `<repo>/opencode.jsonc` (OpenCode), and `~/.claude/projects/<encoded>/memory` (Claude Code symlink).
3. **Local plugin & CLI freshness:** installed `~/.gemini/config/plugins/<name>/.antigravity-plugin/plugin.json` and `~/.local/bin/<name> --version` match `~/Developer/<name>/Cargo.toml`.
4. **Stray Antigravity reader projects:** flags (and `--fix` removes) temporary `/private/tmp/...` and `side-session-notes/...` project JSONs in `~/.gemini/config/projects/` without touching real Developer projects, `default-cli-project.json`, or sidecar projects.
5. **Orphaned Codex automations:** flags any `ACTIVE` `~/.codex/automations/*/automation.toml` heartbeat.
6. **Antigravity link preference:** checks that `defaultLinkOpenTarget` is `"external"` in `~/Library/Application Support/antigravity/app_storage.json`.

Tests: `python3 test_harness_sync.py`.
