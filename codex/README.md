# Codex

OpenAI Codex (desktop app and CLI) wired to match Claude Code, OpenCode, and Antigravity
on this Mac: shared global rules and public global memory, Ultra review guidance, the
`relay` and `disk` skills, and shared CLIs (`local-url`, `harness-sync`, `voice-led-film`,
and the `craft/` studio benches).

Everything global below is linked or rendered into `~/.codex/` (or `~/.local/bin/`) by [`../install.sh`](../install.sh).

| File here | Reaches Codex as | What it does |
| --- | --- | --- |
| `AGENTS.extra.md` | concatenated with `../rules/` and `../memory/global/MEMORY.md` into `~/.codex/AGENTS.md` | Codex-specific Ultra review guidance |
| `ultra-review.md` | `~/.codex/ultra-review.md` | independent-review rubric read when Ultra enables proactive delegation |
| `../skills/relay` | `~/.codex/skills/relay` | cross-runtime transcript export and peer relay skill |
| `../skills/disk` | `~/.codex/skills/disk` | Mac disk audit, archive/offload check, and safe cleanup skill |
| `../tools/local-url` | `~/.local/bin/local-url` (`http://localhost:4777`) | live browser links for local HTML/SVG previews |
| `../tools/harness-sync` | `~/.local/bin/harness-sync` | cross-client parity check/repair across repos and configs |
| `../craft/voice-led-film` | `~/.local/bin/voice-led-film` (mounted per-repo via `craft-mount`) | voice-first narrated code-drawn video craft module |
