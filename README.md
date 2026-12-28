# harness

Derek's cross-harness agent setup for **Claude Code**, **Codex**, **OpenCode**, and **Antigravity** on macOS: shared global rules, public global and project memory, four-runtime session relay (`jsonl2md`), cross-repo line-provenance tracking (`git-why`), shared skills, per-repo craft modules (`craft/`), and hourly iCloud transcript offloading. One [`install.sh`](install.sh) wires everything into all four clients.

| Folder | What it is | How it reaches the clients |
| --- | --- | --- |
| `rules/` | Canonical global rules (`working-with-derek.md`, `working-style.md`, `commits-and-provenance.md`, `memory.md`, `chrome.md`) | imported by `claude/CLAUDE.md` (`~/.claude/CLAUDE.md`), `antigravity/rules/` (`~/.gemini/config/rules/`), `~/.config/opencode/opencode.jsonc`, and rendered directly into `~/.codex/AGENTS.md` |
| `memory/` | Public global memory (`memory/global/`) and public project memory (`memory/projects/<project>/`); private repos like `biography` stay local outside `harness` | global index loaded by all four harnesses; public project indices loaded via Claude symlinks (`~/.claude/projects/<encoded-cwd>/memory`), repo `opencode.jsonc`, repo `.agents/rules/memory-index.md`, and direct path from `rules/memory.md` in Codex |
| `skills/` | Shared relay and [disk cleanup](skills/disk/SKILL.md) procedures | `disk` is installed in all four clients. `relay` is installed in Codex, OpenCode, and Antigravity, with `/relay` and `/relay-send` commands in Claude Code. |
| `craft/` | Shared Craft Studio Library: verification-backed craft modules (`visual-proof`, `cold-arrival`, `print-press`, `direct-shop`, `audio-post`, `voice-led-film`, `engineering-drawings`, `pcb-gerber-check`) combining executable CLIs with `SKILL.md` procedures | CLIs symlinked into `~/.local/bin/` (and `gerber-venv` bootstrapped under `~/.local/share/harness/`) by `install.sh`; skills mounted per-repo via `craft-mount` instead of globally |
| `tools/craft-mount/` | Four-client per-repo skill mounter driven by each repository's `.agents/craft.json` | symlinked at `~/.local/bin/craft-mount`; writes repo-confined files to `<repo>/.agents/skills/` and intra-repo symlinks to `<repo>/.claude/skills/` |
| `tools/disk-watch/` | Inventories local projects, agent stores and caches with `--audit`. Cleans retired builds, idle agent copies, inactive Claude/Antigravity scratch and expired caches with `--free` | `install.sh` installs the CLI and the ten-minute LaunchAgent |
| `tools/git-remember/` | Standalone `git remember` CLI recording path-scoped changes with automatic `Session:`/`Model:`/`Experience:`/`Derek:` provenance and syncing cleanly to `origin/main` in one step | symlinked to `~/.local/bin/git-remember` by `install.sh` and `cloud/setup.sh` |
| `tools/git-why/` | Standalone Rust `git why` binary following Agent Trace records (`refs/notes/agent-trace`, mirrored on the `agent-trace` branch) and `refs/notes/model` across rewrites and across repositories | built and installed to `~/.local/bin/git-why` by `install.sh` |
| `tools/harness-sync/` | Cross-client parity checker and repair CLI (`harness-sync --check` / `--fix`) auditing `AGENTS.md`/`CLAUDE.md`/`GEMINI.md`, project memory wiring, local plugin/CLI versions, stray Gemini reader projects, and active Codex automations | symlinked at `~/.local/bin/harness-sync` by `install.sh` |
| `tools/local-url/` | Always-on read-only loopback server (`http://localhost:4777`) and `local-url` CLI turning local `~/Developer`, Antigravity `brain/`, and Codex `visualizations/` paths into live browser URLs | symlinked at `~/.local/bin/local-url` and LaunchAgent loaded by `install.sh` |
| `tools/lockbox/` | Keeps API keys in the macOS login keychain instead of in files (`lockbox set/get/run/list/import/doctor`) | symlinked at `~/.local/bin/lockbox` by `install.sh` |
| `tools/modal/` | Lockbox-authenticated `modal` and `modal-python` wrappers backed by `~/.local/share/harness/modal-venv` | symlinked at `~/.local/bin/{modal,modal-python}` and venv bootstrapped by `install.sh` |
| `tools/video-venv/` | Shared media/audio Python venv (`~/.local/share/harness/video-venv`) with the `video-python` wrapper | symlinked at `~/.local/bin/video-python` by `install.sh`; venv installed via `setup.sh` |
| `tools/walkguard/` | Production tree-walk guard blocking accidental recursive searches of `$HOME`, `~/Library`, iCloud Drive, and offloaded transcript symlink farms | symlinked at `~/.local/bin/{rg,grep,find,fd,bfs,ugrep,ag}` and checked by OpenCode `shell-tools` |
| `transcript-index/` | Unified local SQLite + FTS5 transcript search index (`~/.local/share/transcript-index/index.db`) across Claude, Codex, Antigravity, OpenCode, Markdown archives, and web chat exports | symlinked at `~/.local/bin/transcript-index`; fed automatically by `offload/transcript_offload.py` and delegated via `jsonl2md search` |
| `jsonl2md/` | Four-runtime session exporter (`claude`, `codex`, `opencode`, `antigravity`), `whoami` trailer helper, `board`/`send` relay, and Claude `/relay` + `/relay-send` commands (`SALON.md`) | symlinked at `~/.local/bin/jsonl2md`; `commands/*.md` into `~/.claude/commands/` |
| `claude/`, `codex/`, `opencode/`, `antigravity/` | Client adapters (`CLAUDE.md`, `AGENTS.extra.md` + `ultra-review.md`, OpenCode `shell-tools` / `inkling-thinking` / `desktop-archive`, Antigravity `mcp_config.json` + `rules/`) | registered by `install.sh` |
| `cloud/` | Rules, transcript search and `git why` for Claude Code cloud sessions: [`setup.sh`](cloud/setup.sh) builds the container, [`session-start.sh`](cloud/session-start.sh) runs as each session starts, [`instructions.md`](cloud/instructions.md) is its `~/.claude/CLAUDE.md` | the cloud environment's setup script clones this repo and runs `cloud/setup.sh` |
| `offload/` + `launchd/` | Moves archived Claude, Codex, and Antigravity transcripts into iCloud Drive behind symlinks and evicts local copies | hourly LaunchAgent rendered and loaded by `install.sh` |

## Install

```sh
./install.sh
```

Run `./install.sh --disk` to update the four copies of the skill and the disk watcher alone.

Re-runnable. Updates every symlink, renders `~/.codex/AGENTS.md` from `rules/` + `memory/global/MEMORY.md` + `codex/AGENTS.extra.md`, builds `~/.local/bin/git-why` when sources change, links `~/.local/bin/` CLIs (including `git-remember`, `jsonl2md`, `local-url`, `harness-sync`, `craft-mount`, and the `craft/` studio tools including `voice-led-film` while bootstrapping `gerber-venv` and `modal-venv`), links public project memory directories, reloads the transcript-offload, disk-watch, and `local-url` LaunchAgents, and runs `craft-mount sync --all-under ~/Developer` to sync per-repo craft skills for every repo declaring `.agents/craft.json`. Hand-curated `~/.claude/settings.json` and `~/.config/opencode/opencode.jsonc` (mirrored in `opencode/examples/opencode.jsonc`) stay preserved.

## Cloud sessions

The setup script of the cloud environment holds these lines:

```sh
H="$HOME/.local/share/harness/checkout"
[ -d "$H" ] || git clone -q https://github.com/derekbreden/harness "$H" || true
git -C "$H" pull -q --ff-only || true
bash "$H/cloud/setup.sh" || echo "harness cloud setup failed"
```

Anthropic keeps the built container for about two days. `session-start.sh` pulls this repo as each
session starts and prints any rule that changed since. It downloads the whole history of each
attached repository, and moves a checkout to `main` when it is clean and `origin/main` already
holds its commits.
