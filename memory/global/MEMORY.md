# Global Memory

Public, cross-project facts about Derek's Mac, tools, and agent harnesses.
Notes live in `~/Developer/harness/memory/global/`.

- [Apps launched from a Claude shell](apps-launched-from-claude-shell.md) — `open -a Codex` from a Claude shell leaks `CLAUDECODE` into every Codex agent; use the Dock or `env -i`
- [Archived transcripts in iCloud](archived-transcripts-in-icloud.md) — search offloaded Claude, Codex, Antigravity, and OpenCode history locally via `transcript-index` (`jsonl2md search`) and local DBs (`conversations_fts`, `thread_history_1.sqlite`) without triggering iCloud downloads
- [Bars for agent swarms](bars-for-agent-swarms.md) — bars exist so scope can keep growing (never advise freezing it); one standard raised in a few specific ways, examples marked as illustration, a check no number can satisfy, kept in the repo
- [Blind Codex readers](blind-codex-readers.md) — `codex exec` with its own `CODEX_HOME` (auth symlinked; `--ignore-user-config` still loads `~/.codex/AGENTS.md`), stdin closed, web search off, MCP `default_tools_approval_mode = "approve"`, Playwright 1.66's built-in `playwright mcp` held to localhost
- [Craft studio library](craft-studio.md) — per-repo craft modules (`harness/craft/`) mounted across all 4 clients via `craft-mount` (`.agents/craft.json`), `~/.local/bin/` craft CLIs (`craft-mount`, `visual-proof`, `craft-press`, `press-python`, `craft-shop`, `audio-post`, `drawing-review`, `gerber-check`), and `~/.local/share/harness/gerber-venv`
- [Disk on this Mac](disk-on-this-mac.md) — 8 GB M3 swap ceiling, `df` vs `du` vs APFS clones (Chrome's 110 GB of code-sign clones hold ~0)/hard links/iCloud/TCC, Rust build churn and `disk-watch --free`, Claude scratch `s/<id>` naming, `/private/tmp` reboot wipe, `atime` quirk, safe cleanup targets
- [find/grep are wrappers](shell-find-grep-are-wrappers.md) — `walkguard` blocks `$HOME`/iCloud tree walks (`WALKGUARD_ALLOW=1`); `find` is `bfs`; `set -e` is a no-op; zsh doesn't split `$VAR`; `${VAR}:path`; `git grep -E` has no `\b`; `pgrep -f` matches its own shell; `cmd >/dev/null | x` still pipes stdout (`MULTIOS`)
- [How Derek reads AI replies](how-derek-reads-ai-replies.md) — he skims, guesses, and recalibrates on the next reply; lead with the point in his own words, and say where a borrowed example came from or leave it out
- [Lockbox secret store](lockbox-secrets.md) — API keys live in the login keychain via `lockbox` (`lockbox list`); use `lockbox run -e <name> -- cmd`, never print a value, export one from `.zshrc`, or run `security dump-keychain -d`; give Derek `lockbox set <name>` for new keys
- [Mac Bluetooth tools](mac-bluetooth-tools.md) — a CoreBluetooth binary from a Claude shell dies in TCC; bundle as an ad-hoc-signed `.app`
- [Modal cloud compute](modal-cloud.md) — `~/.local/bin/modal` and `modal-python` (`harness/tools/modal/`, `~/.local/share/harness/modal-venv`) auto-auth via lockbox (`MODAL_TOKEN_ID=modal-token-id`, `MODAL_TOKEN_SECRET=modal`) for workspace `derekbreden`; use `enumerate`/`list` on `.map(...)`
- [Open-ended asks](open-ended-asks.md) — answer the whole opening; his examples are samples of taste, not the job; options that differ in kind as pictures, name your frame, he picks; never pin down an aim he is still forming
- [OpenCode API returns keys](opencode-api-returns-keys.md) — `opencode-cli api model.list` puts each provider's key in `settings.apiKey`; print ids and variant ids only
- [OpenCode Desktop is patched](opencode-desktop-patched.md) — ad-hoc-signed 2.4.2 with Archive in Side tabs menus; restore original before updating
- [Prime means the logo](amazon-prime-logo-check.md) — "FREE delivery for Prime members" isn't Prime; verify `✓prime` logo or `#desktop_buybox i.a-icon-prime`
- [Productive token use](productive-token-use.md) — an unused weekly allowance is the waste; report heavy use as utilization and idle time, never as a risk; his time is the cost; judge "productive" by what he is really after
- [Rust on this Mac](rust-on-this-mac.md) — Homebrew rustup at `/opt/homebrew/opt/rustup/bin` (off PATH), brew cmake, 104-byte Unix socket limit; a second checkout sharing `target` overwrites the first's workspace build units
- [USB boards on this Mac](usb-boards-on-this-mac.md) — `system_profiler SPUSBDataType` is empty; use `SPUSBHostDataType` and `ioreg` `Port-USB-C`
- [Video & audio venv](video-venv.md) — shared `video-python` on PATH (`harness/tools/video-venv/`, `~/.local/share/harness/video-venv`: Pillow, SciPy, NumPy, Requests; Whisper moved to Modal `modal-whisper`)
- [Voice narration](voice-narration.md) — ElevenLabs `Eleven v4` with `Roger` (`1L0ubPimgT4w6tFx3EmH`) standard (`Jack John` upbeat alt); re-record whole script per speaker as a single take (never splice isolated pickups across calls); Fish Audio and Voice Changer STS ruled out
- [WeasyPrint flex quirks](weasyprint-flex-quirks.md) — 68.1 drops `gap` from a nested flex row's width and doubles its margins; use inline-block rows with margins
- [Which Chrome is connected](chrome-check-which-browser.md) — in Claude in Chrome, closed Mac Chrome silently falls back to the Windows work laptop; check `list_connected_browsers`
