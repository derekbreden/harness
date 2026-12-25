---
name: archived-transcripts-in-icloud
description: "Archived Claude, Codex, and Antigravity transcripts live in iCloud Drive behind symlinks; search them locally via transcript-index (SQLite FTS5) instead of reading dataless files"
metadata:
  type: reference
  model: Codex, gpt-6.3-astra, max effort
---

The hourly LaunchAgent `com.derekbredensteiner.transcript-offload` (`~/Developer/harness/offload/transcript_offload.py`, documented in `~/Developer/harness/offload/README.md`) indexes local transcripts into `~/.local/share/transcript-index/index.db`, moves archived files idle for 24 hours into `~/Library/Mobile Documents/com~apple~CloudDocs/Agent transcripts/`, leaves symlinks behind, and evicts local copies once uploaded:

- **Claude Code:** desktop app archives inactive sessions after 1 day; `.jsonl` and `tool-results/*` files ≥64 KB move to `Agent transcripts/claude/projects/<project>/`. Older Claude subagent files (1,036 files from May–Oct 2026) exist only under `Agent transcripts/` because Claude Code pruned their local symlinks. The desktop app reads only regular files; unarchived sessions restore on the next run.
- **Codex:** rollouts ≥64 KB in `~/.codex/archived_sessions/` move to `Agent transcripts/codex/archived_sessions/`. Unarchiving into `~/.codex/sessions/` restores the file on the next run. September 2026 visualizations sit behind a symlink at `Agent transcripts/codex/visualizations/2026/09`.
- **Antigravity** moves generated files of at least 64 KiB from confirmed archived conversations and their children in [hourly batches](../../offload/README.md) to `Agent transcripts/antigravity/brain/`. Idle checkpointed databases move to `Agent transcripts/antigravity/conversations/`. Search stays local via `conversations_fts`. Unarchive and let the job restore a conversation before reopening it. The log reports files queued, copies awaiting upload and copies evicted separately.
- **OpenCode** keeps its history in one live SQLite database at `~/.local/share/opencode/opencode.db`. It stays local.
- **claude.ai (non-code chats & memory):** synced daily (every 24 hours) by `com.derekbredensteiner.claude-chat-sync` (`~/Developer/harness/tools/claude-chat-sync/`) into the local directory configured in `~/.config/claude-chat-sync/config.json` and indexed automatically under runtime `claude_web`. Default `transcript-index search` / `jsonl2md search` searches both code-agent sessions and `claude_web` together (unrestricted whenever relevant — especially if Derek mentions a past AI conversation even vaguely); narrow with `--runtime claude_web`, `--human-only` (Derek's own typed words only), or `--origin memory` (Claude memory notes).

To bring an unarchived session back immediately (`-k` restarts an active run; log at `~/.config/transcript-offload/offload.log`):

```sh
launchctl kickstart -k gui/$(id -u)/com.derekbredensteiner.transcript-offload
```

### Searching historical transcripts safely (zero iCloud downloads)

Use **`transcript-index`** or `jsonl2md search` against the local SQLite FTS5 index at `~/.local/share/transcript-index/index.db`. Search, show and stats check for new local messages between hourly syncs. A direct SQL query or `--indexed-only` sees the last stored snapshot. See the [search guide](../../transcript-index/README.md).

```sh
transcript-index search "query" --human-only --sort newest   # personal messages across projects
jsonl2md search '(two)' --human-only --literal               # exact punctuation, case and spacing
transcript-index search "query" --project myproject          # filter by recorded workspace
transcript-index show claude:<uuid> --around 14 --context 5  # read indexed turns locally
transcript-index drilldown claude:<uuid> --seq 14 --allow-icloud  # hydrate 1 file, read raw JSONL, re-evict
transcript-index update                                      # incremental local sync (no iCloud downloads)
transcript-index backfill-icloud                             # safe batched brctl download -> index -> evict
```

- **Authorship.** `--human-only` includes `human`, `queue_op` and `attachment` in main sessions. It excludes agent-authored wrap-up buttons, agent briefs, handoffs and automated messages. Antigravity CLI input can be scripted or interactive and is searchable separately with `--origin cli_input`. A conversation started in a parent workspace keeps that project name.
- **Quoted replies.** Search for his comment, then read the selection beside it in `transcript-index show`. Codex and Antigravity selections stay with the reply without counting as his own words. Follow a continuation back to the conversation named in it.
- **Single-session exports.** `jsonl2md` refuses dataless iCloud files by default. Pass `--allow-icloud` to hydrate one file and immediately re-evict it. Archived Codex threads fall back automatically to local SQLite. For Antigravity, the local index preserves quoted replies that the app's `conversations_fts` fallback omits.
- **Surviving pre-July 2026 sources:** `~/Library/Application Support/Claude/claude-code-sessions/*/*/local_*.json` holds session titles/dates back to 2026-02-27; early `.md` exports live in `~/jsonl2md/samples/` and iCloud `Archive/Developer/may20chats` & `may24chats` (ingested by `transcript-index`). `~/.claude/stats-cache.json` stopped updating on 2026-04-27.

### Local databases per harness (when querying natively)

- **Codex:** `~/.codex/thread_history_1.sqlite` holds every task's turns and items (archived included; `thread_turns.rollout_byte_offset` locates per-turn `turn_context` in raw rollouts), and `~/.codex/state_5.sqlite` holds `threads` and `thread_spawn_edges`.
- **Antigravity:** `~/.gemini/antigravity/conversation_summaries.db` includes `conversations_fts` (local FTS5 table with `chunk_index >= 0` holding `user_body`/`agent_body` and `chunk_index = -1` holding `archived = 1`).
- **OpenCode:** `~/.local/share/opencode/opencode.db` (`session_v2`, `session_message`, `session_part`).

### Avoiding accidental gigabyte downloads

- `walkguard` (`~/.local/bin/{rg,grep,find,fd,bfs,ugrep,ag}` and OpenCode `shell-tools`) blocks recursive searches over `$HOME`, `~/Library`, `Mobile Documents`, `/Users`, `/`, and offloaded transcript symlink farms (`WALKGUARD_ALLOW=1` bypasses).
- `os.path.exists` and `os.path.getsize` report dataless iCloud placeholders as local. Check `st_flags & 0x40000000` (`SF_DATALESS`) or `st_blocks * 512` via `os.lstat` before opening a file.
- Reading through symlinks (`grep -R`, `rg -L`, Python `open`/`seek`) triggers background macOS iCloud downloads that continue even after the reading process is killed. If you ever run a custom iCloud sweep, batch `brctl download` (≤30 files / 250 MB) → wait for `SF_DATALESS` clear → parse → `brctl evict` (with a second evict pass for the ~3% stubborn files).

Related: [[disk-on-this-mac]], [[shell-find-grep-are-wrappers]].
