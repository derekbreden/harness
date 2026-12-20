# Relaying context between sessions

Pull one agent session's spoken transcript into another, or send a live message across
**Claude Code**, **Codex**, **OpenCode**, and **Antigravity**. You decide what context
crosses, when, and to which session.

## Four runtimes, one board

Claude Code sessions, Codex tasks, OpenCode sessions, and Antigravity conversations each keep
their own roster. `board` lists all four together:

```sh
jsonl2md.py board
```

```
RUNTIME      STATUS   TITLE              REACH IT WITH                            LAST
claude       working  C14                SendMessage to: C14                      2026-12-04 18:24
codex        -        Cold core          (no live relay route; read: export-codex-session)  2026-12-04 14:55
opencode     idle     Fitted clearances  send "Fitted clearances"                 2026-12-04 15:53
antigravity  working  Repo Overview      (no relay route; read: export-antigravity-session)  2026-12-04 19:39
```

**Reading** any runtime exports clean spoken-text Markdown, with `--tail K` and `--compact [N]`:

| Runtime | List | Export |
| --- | --- | --- |
| Claude Code | `list-sessions` | `export-session "<title>"` / `delta "<title>"` |
| Codex | `list-codex-sessions` | `export-codex-session "<title>"` |
| OpenCode | `list-opencode-sessions` | `export-opencode-session "<title>"` |
| Antigravity | `list-antigravity-sessions` | `export-antigravity-session "<title>"` |

**Writing** resolves the target across all four rosters and selects its transport:

| Target | Transport | Behavior |
| --- | --- | --- |
| Claude session on this machine | Native peer socket (`~/.claude/sessions/<pid>.json`) | Enqueues input and wakes an idle session |
| Codex task | Desktop app IPC router (`~/.codex/ipc/ipc.sock`) | Steers an active turn or starts an idle turn |
| OpenCode session | Running background service (`opencode-cli api session.prompt`) | Steers an active turn or wakes an idle session |
| Antigravity conversation | No relay route | Fails cleanly; read with `export-antigravity-session`. Antigravity conversations message each other with their own `send_message` tool |

A title present in more than one runtime fails loud; pass
`--kind claude|codex|opencode|antigravity` or a stable id to disambiguate.

A message sent to a local target carries the sender label, UTC send time, and — when
`--reply-to` is passed — the literal `jsonl2md.py send` command to reach the sender back.

## Pulling a transcript

In the destination session, invoke `/relay <source title>` (Claude Code) or the shared `relay`
skill (Codex, OpenCode, Antigravity). It looks up the source on `board`, renders its spoken
transcript to Markdown, and reads it into the current session.

```
/relay PCB Viewer
/relay Adversary
```

## Sources on disk

- **Claude Code:** desktop metadata under
  `~/Library/Application Support/Claude/claude-code-sessions/`, active VSCode sessions in
  `~/.claude/sessions/` + VSCode `state.vscdb`, transcripts under
  `~/.claude/projects/<encoded-cwd>/<id>.jsonl`.
- **Codex:** `~/.codex/state_*.sqlite` and rollout JSONL files under `~/.codex/sessions/`,
  falling back to `~/.codex/thread_history_*.sqlite`.
- **OpenCode:** `~/.local/share/opencode/opencode.db` (`session_v2`, `session_message`,
  `session_part`).
- **Antigravity:** `~/.gemini/antigravity/conversation_summaries.db` and
  `~/.gemini/antigravity/brain/<id>/.system_generated/logs/transcript_full.jsonl`.

Incremental Claude reads:

- `jsonl2md.py delta "<title>"` — turns added since the last `--commit` (per-session cursor).
- `jsonl2md.py delta "<title>" --tail K` — last `K` exchanges.
- `jsonl2md.py watch "<title>"` — stream new turns live.

## Limits

- Default listings show **titled, non-archived, top-level** entries (subagents are excluded).
  Pass a raw session, task, or conversation id to export untitled or archived transcripts.
- Every pull is a snapshot at read time; re-run `/relay` or `delta` to refresh.
- `send` requires the target runtime to be running (Claude peer socket, Codex desktop IPC, or
  OpenCode background service). It fails loud if unavailable and queues nothing.
- `send` has no route into Antigravity conversations. From inside Antigravity, the app's own
  `send_message` tool reaches any conversation by id.

## Commands and skill

- `/relay` and `/relay-send` are Claude Code slash commands at
  [`commands/relay.md`](commands/relay.md) and [`commands/relay-send.md`](commands/relay-send.md),
  symlinked into `~/.claude/commands/` by `install.sh`.
- The runtime-neutral `relay` skill at [`../skills/relay/SKILL.md`](../skills/relay/SKILL.md)
  covers Claude Code, Codex, OpenCode, and Antigravity.
