# jsonl2md

Export clean spoken-text Markdown transcripts, view a unified project board, and deliver live
cross-runtime messages across **Claude Code**, **Codex**, **OpenCode**, and **Antigravity**
(plus Claude.ai desktop chats and Chrome web chats).

This is a personal macOS tool shared on GitHub as a reference implementation for a multi-client
local agent setup. Read the next section before assuming it fits your environment.

## Who this is for

You'll get value from this if **all** of the following are true:

- You're on **macOS** and use any combination of [Claude.app](https://claude.ai/download)
  (Claude Code / Claude.ai), the Codex desktop app, OpenCode Desktop, or Antigravity.
- You want plain Markdown transcripts of:
  - **Claude Code sessions** (user-titled desktop sessions and active VSCode-extension sessions),
  - **Main Claude.ai chats** from the Claude.app sidebar (recent N),
  - **Chrome web chats** from Claude.ai, Gemini (`gemini.google.com`), or ChatGPT (`chatgpt.com`)
    captured through the `browse` CLI in temporary background tabs,
  - **Codex desktop tasks** (user-titled, non-archived),
  - **OpenCode sessions** (titled, non-archived, top-level), or
  - **Antigravity conversations** (titled, non-archived, top-level).
- You want **just the spoken text** — what you typed and what the agent wrote back. Nothing else.

You will *not* get value from this if:

- You're on **Linux or Windows**. Cookie decryption uses the macOS Keychain; desktop metadata
  paths are macOS-specific.
- You want **tool calls, tool results, thinking/reasoning blocks, system reminders, synthetic
  updates, or attachments** in the output. They are dropped on purpose.
- You need a **UI or fuzzy title matching**. Titles match verbatim (raw ids and unique id
  prefixes also work, including archived ids); use `jsonl2md search "<query>"` (which delegates
  to `transcript-index search`) for full-text search across historical sessions.
  For exact punctuation and spacing use `jsonl2md search '(two)' --literal --human-only`.

## What it does

Six transcript sources, each with a list verb and an export verb, plus a standalone renderer:

| Source | List | Export |
| --- | --- | --- |
| Claude Code sessions (local and VSCode) | `list-sessions` | `export-session "<title>"` |
| Claude.ai chats (desktop app sidebar) | `list-chats` | `export-chat "<name>"` |
| Chrome web chats (Claude.ai, Gemini, ChatGPT) | `list-chrome-chats` | `export-chrome-chat "<url-or-title>"` |
| Codex desktop tasks | `list-codex-sessions` | `export-codex-session "<title>"` |
| OpenCode sessions | `list-opencode-sessions` | `export-opencode-session "<title>"` |
| Antigravity conversations | `list-antigravity-sessions` | `export-antigravity-session "<title>"` |

Plus project-wide and cross-runtime verbs:

- `board` — unified roster across all four runtimes (`claude`, `codex`, `opencode`,
  `antigravity`) with live `STATUS` (`working`/`idle`) and how to reach each entry.
- `recent-prompts` — the last things *you* asked for, newest first, across Claude, OpenCode,
  and Antigravity sessions in `--cwd`.
- `situation` — live Claude board joining title, `SendMessage` address, idle state, and last
  ask.
- `whoami` — from inside any of the four runtimes, prints the calling session's title and
  `Model:` commit trailer.
- `send` — delivers a message live across runtimes.
- `render <path.jsonl>` — standalone Claude Code JSONL-to-Markdown renderer (file or stdin).
- `selftest` — runs the in-file regression checks without touching live sessions.

`export-session`, `export-codex-session`, `export-opencode-session`,
`export-antigravity-session`, `export-chat`, and `export-chrome-chat` all accept `--all`,
`--out <dir>`, and `--out -` for stdout (`export-chrome-chat` also accepts `--from-turn K` to
start at the K-th user turn). When `--out` is omitted and stdout is piped/redirected, they
write directly to stdout rather than dropping `<Title>.md` in the current directory. The Codex,
OpenCode, Antigravity, and Chrome export verbs also support `--tail K` (emit the last K turns
to stdout) and `--compact [N]`. OpenCode and Antigravity list/export verbs also accept
`--all-projects`.

Run `./jsonl2md.py` with no arguments to see the full help and example commands.

### Live agent messages: `send`

```sh
./jsonl2md.py board
./jsonl2md.py send "<target>" "<message>" --from "<sender>" --reply-to "<sender id>"
```

Same-runtime Claude and Codex callers are redirected to their native messaging tools when
available (`SendMessage` and `mcp__codex_app__send_message_to_thread`). Cross-runtime sends
and OpenCode targets use [`live_relay.py`](live_relay.py):

- **Claude Code (local):** authenticated Unix peer socket (`~/.claude/sessions/<pid>.json`),
  enqueuing input and waking an idle session.
- **Codex:** desktop IPC router (`~/.codex/ipc/ipc.sock`), steering an active task or starting
  an idle one.
- **OpenCode:** posts `session.prompt` (`delivery: "steer"`) through `opencode-cli api` to the
  already-running background service (`opencode-cli service status`), steering an active turn
  or waking an idle session. Fails immediately if the service is stopped — never starts a
  second core.
- **Antigravity:** no relay route. `send` resolves the conversation (including cross-runtime
  collision checks) and exits 1, pointing an Antigravity caller at its own `send_message` tool
  and any other caller at `export-antigravity-session`.

Pass `--kind claude|codex|opencode|antigravity` when a title exists in more than one runtime.
`--force-relay` selects the live script path when a redirected native tool is unavailable.
`--from-mode` asserts the sender's permission class (`bypass` or `prompting`) for Claude peer
delivery. Unavailable receivers fail cleanly without queuing; an uncertain submission exits 2
and must be checked before retrying.

### Your side of it: `recent-prompts`

The exports are per session, and a transcript is mostly agent. `recent-prompts` inverts both:
it reads Claude Code, OpenCode, and Antigravity sessions in `--cwd`, keeps only the turns
**you** typed, and prints them newest first with timestamp and source location.

```sh
./jsonl2md.py recent-prompts                     # top 5, in full
./jsonl2md.py recent-prompts -n 20 --chars 300   # more of them, each clipped
./jsonl2md.py recent-prompts --session "PCB clean"
./jsonl2md.py recent-prompts -n 0 --json         # all of them, machine-readable
```

Tool results, background-task notifications, local command output, expanded slash-command
bodies, system reminders, synthetic `<system-update>` blocks, Antigravity metadata wrappers,
and peer relay envelopes are stripped. Unexpanded slash commands (`isMeta` records matching
`/cmd ...`) survive as typed speech.

`--since` turns `recent-prompts` into a boolean gate (exit 0 when prompts fall in the window,
exit 1 when empty):

```sh
./jsonl2md.py recent-prompts --since 1h -n 0 --exclude "$MY_SESSION" || exit 0
```

`--exclude` takes a title, session/conversation id prefix, or peer address, and is repeatable.

### Who else is here: `board` and `situation`

`board` shows all four runtimes in one table (`RUNTIME`, `STATUS`, `TITLE`, `REACH IT WITH`,
`LAST`):

```
RUNTIME      STATUS   TITLE                                  REACH IT WITH                            LAST
claude       working  3mf                                    SendMessage to: 3mf                      2026-12-04 18:40
codex        -        Cold core                              (no live relay route; read: export-codex-session)       2026-12-04 14:55
opencode     idle     Fitted clearances                      send "Fitted clearances"                 2026-12-04 15:53
antigravity  working  New Repository Overview And Status     (no relay route; read: export-antigravity-session)  2026-12-04 19:39
```

`situation` gives the deeper Claude-specific view joining title, `SendMessage` address, live
state from [`peer_idle.py`](peer_idle.py), idle duration, time since last ask, and last line
(including untitled live Claude sessions in parentheses).

### Who you are: `whoami`

```sh
python3 ~/Developer/harness/jsonl2md/jsonl2md.py whoami
```

Run from inside an agent session, it prints that session's title and its `Model:` commit
trailer line across all four runtimes:

- **Claude Code:** reads `CLAUDE_CODE_SESSION_ID` from Claude.app metadata (auto-generated
  titles are marked `(auto-generated)`), VSCode extension state, or the transcript tail; reads
  effort from `CLAUDE_EFFORT` or session metadata.
- **Codex:** reads `CODEX_THREAD_ID` (`name`, `model`, `reasoning_effort`) from
  `~/.codex/state_*.sqlite`.
- **OpenCode:** reads `OPENCODE_SESSION_ID` (walking `parent_id` for subagents) from
  `~/.local/share/opencode/opencode.db` and checks `opencode.jsonc` for configured effort.
- **Antigravity:** reads `ANTIGRAVITY_CONVERSATION_ID` (walking `parent_conversation_id` for
  subagents) from `~/.gemini/antigravity/conversation_summaries.db` and the newest
  `PLANNER_RESPONSE.model` from its transcript.

Outside an agent session it exits 1.

```text
New Repository Overview And Status
Model: Antigravity, gemini-4-neon, xhigh effort
```

### The rules under test: `selftest` and unit tests

```sh
./jsonl2md.py selftest      # prints N/N, exits 1 on failure
python3 -m unittest discover -s jsonl2md -p 'test_*.py'   # from the repository root
```

`selftest` checks speech filtering, exclusion, Antigravity and OpenCode fixture listing and
rendering, Chrome web-chat URL parsing and turn cleaning, four-client `board`, and mocked
four-client `send` routing. The `unittest` suite (`test_live_relay.py`, `test_four_clients.py`,
`test_chrome_chats.py`) exercises Codex IPC, Claude peer sockets, OpenCode CLI delivery,
synthetic SQLite/JSONL fixtures across all four runtimes, and mocked `browse` CLI capture
against isolated fakes. Neither suite contacts a real agent or browser.

### Reading everything at once: `--compact`

`--compact [N]` coalesces each run of consecutive assistant turns into one block and cuts the
middle out, keeping `N` lines at either end (default 6). **Your own turns are never cut.**

```sh
./jsonl2md.py export-session --all --compact --out ./compact
./jsonl2md.py export-opencode-session "Fitted clearances" --compact 4 --tail 20
./jsonl2md.py export-antigravity-session "Repo Overview" --compact --out /tmp
./jsonl2md.py delta "PCB clean" --tail 40 --compact
./jsonl2md.py render path/to/session.jsonl --compact
```

Each cut is marked in place with line and message counts:

```
[... 39 lines across 11 messages ...]
```

### Sharing only what's new: `delta` and `watch`

For Claude Code sessions, `delta` emits only turns added since the last `--commit` (cursor at
`~/.jsonl2md/cursors/<cliSessionId>.json`), and `watch` streams new turns live:

| Command | Effect |
| --- | --- |
| `delta "<title>"` | print user/assistant turns added since last `--commit` (preview only) |
| `delta "<title>" --commit` | same, and advance the saved cursor |
| `delta "<title>" --tail K` | ignore cursor; print the last K exchanges |
| `delta "<title>" --reset` | clear cursor and share from the start |
| `delta "<title>" --first-share` | confirm emitting a long transcript with no cursor yet |
| `watch "<title>"` | stream new turns live (Ctrl-C to stop) |

See [SALON.md](SALON.md) for the `/relay` workflow these commands back.

## How each app receives a message from another agent

Each app keeps "the user typed this" apart from "another agent sent this". Measured 2026-12-07
on the Claude desktop CLI 2.1.335, Codex.app 26.1201, OpenCode 2.4.2, and Antigravity 2.38.0;
re-check after an app update. `send` uses the first of these doors today and none of the others.

| App | Its own door for an agent message | What the receiving model sees |
| --- | --- | --- |
| Claude Code | The per-session inbox socket named by `messagingSocketPath` in `~/.claude/sessions/<pid>.json` (CLI 2.1.224 or later; `~/.local/bin/claude` 2.1.146 has none) | `Another Claude session sent a message:` around `<cross-session-message from-name=… from-mode=…>` |
| OpenCode | `opencode-cli api session.synthetic` with `text`, a `description`, an idempotent `id` (`msg_…`), and `delivery` `queue` or `steer` | The text as input the user did not type; the transcript shows the description as its own row |
| Antigravity | `~/.gemini/antigravity/bin/agentapi send-message <conversation-id> <text>` (RPC `SendAgentMessage`), the same route as the in-app `send_message` tool | A `<SYSTEM_MESSAGE>` block: `[Message] timestamp=… sender=… content=…` |
| Codex | App-server `turn/start` with `toolOutput` shaped like the in-app `send_message_to_thread` result | A `function_call_output` holding `<codex_delegation><source_thread_id>…</source_thread_id><input>…</input></codex_delegation>` |

- **Claude Code** holds a message whose sender claims `from-mode="bypass"` in any session not
  running in bypass mode. The desktop app cannot show that approval, so the message is dropped
  after about five minutes. `send` claims bypass on every message. A sender that claims no mode
  is delivered to a session in auto, default, or acceptEdits mode.
- **OpenCode** `session.prompt`, which `send` calls, is the user's typing route: the message is
  stored as the user's own turn and un-archives an archived session.
- **Antigravity** `agentapi` needs `ANTIGRAVITY_LS_ADDRESS` and `ANTIGRAVITY_CSRF_TOKEN`. The app
  gives both to a sidecar under `~/.gemini/config/sidecars/` once it is enabled in Automations;
  they are also in `~/.gemini/antigravity/daemon/hub_<port>.json`, which is undocumented.
  `--as-user` posts as the user and is not for agent messages. Delivery across projects is
  refused.
- **Codex** desktop runs its app-server as a private child process, so nothing outside the app
  reaches that door unless Codex is started with `CODEX_APP_SERVER_USE_LOCAL_DAEMON=1`. The
  `~/.codex/ipc/ipc.sock` router that `send` calls has refused every send since 2026-11-27, and
  its method names are absent from the 26.1201 bundle. `codex queue --thread` writes a
  user-role row that an idle desktop thread does not pick up.

## Install

```sh
pip install -r requirements.txt
```

That installs `cryptography` (used to decrypt Claude.app's cookie store and desktop token
cache on macOS). The repo's top-level `install.sh` symlinks `jsonl2md`, `/relay`,
`/relay-send`, and the shared `relay` skill into all four harnesses.

## Usage

```sh
# Unified board across Claude, Codex, OpenCode, and Antigravity
./jsonl2md.py board
./jsonl2md.py board --cwd /path/to/other/project

# Claude Code sessions
./jsonl2md.py list-sessions
./jsonl2md.py export-session "Professor - done" --out /tmp
./jsonl2md.py export-session --all --compact --out ./compact

# Codex desktop tasks
./jsonl2md.py list-codex-sessions
./jsonl2md.py export-codex-session "Manager 2" --out /tmp
./jsonl2md.py export-codex-session "Manager 2" --tail 40

# OpenCode sessions
./jsonl2md.py list-opencode-sessions
./jsonl2md.py list-opencode-sessions --all-projects
./jsonl2md.py export-opencode-session "Fitted clearances" --out /tmp
./jsonl2md.py export-opencode-session "Fitted clearances" --tail 40

# Antigravity conversations
./jsonl2md.py list-antigravity-sessions
./jsonl2md.py list-antigravity-sessions --all-projects
./jsonl2md.py export-antigravity-session "Mobile App Modernization Strategy" --out /tmp
./jsonl2md.py export-antigravity-session "Mobile App Modernization Strategy" --tail 40

# Recent prompts across the project
./jsonl2md.py recent-prompts
./jsonl2md.py recent-prompts -n 20 --chars 300

# Live cross-runtime send
./jsonl2md.py send "Condenser" "Ready to review." --from "Funnel mold" --reply-to "Funnel mold"
./jsonl2md.py send "Shared Title" "Check tests." --kind opencode --from "Tower"

# Claude.ai chats (desktop app sidebar)
./jsonl2md.py list-chats --limit 50
./jsonl2md.py export-chat "Go to Market Strategy"

# Chrome web chats (Claude.ai, Gemini, ChatGPT via `browse`)
./jsonl2md.py list-chrome-chats --site gemini --limit 20
./jsonl2md.py export-chrome-chat "https://gemini.google.com/app/<id>" --out /tmp
./jsonl2md.py export-chrome-chat "https://claude.ai/chat/<uuid>" --tail 6
./jsonl2md.py export-chrome-chat "My Thread Title" --site gemini --from-turn 3 --out -

# Standalone: any Claude Code .jsonl file
./jsonl2md.py render path/to/session.jsonl > out.md
cat session.jsonl | ./jsonl2md.py render > out.md
```

## How it finds things

**Claude Code sessions:**

- Desktop metadata is read from
  `~/Library/Application Support/Claude/claude-code-sessions/<workspace>/<device>/local_*.json`
  (`cwd == --cwd`, `isArchived == false`, `titleSource == "user"`). Active VSCode-extension
  sessions are folded in from `~/.claude/sessions/<pid>.json` and VSCode `state.vscdb`.
- Local transcripts live at `~/.claude/projects/<cwd-with-/-replaced-by-->/<cliSessionId>.jsonl`.

**Codex tasks:**

- Indexed from `~/.codex/state_*.sqlite` (`threads`, filtered by `cwd`, `archived = 0`,
  non-empty `name`, user-started).
- Dialogue is read from all rollout JSONL files for the thread (spliced across resume seams),
  falling back to `~/.codex/thread_history_*.sqlite`.

**OpenCode sessions:**

- Read from `~/.local/share/opencode/opencode.db` (overridable via `XDG_DATA_HOME` /
  `OPENCODE_DB`).
- `list-opencode-sessions` filters `session_v2` to top-level (`parent_id IS NULL`),
  non-archived (`time_archived IS NULL`), titled sessions whose `directory` matches `--cwd`
  (or all directories with `--all-projects`). Live status is `working` when `time_busy` is
  newer than `time_idle`.
- `export-opencode-session` reads `session_message` (`type IN ('user', 'assistant')`) and
  non-synthetic `session_part` (`type = 'text'`), stripping `synthetic`/`system`/`idle` rows,
  `reasoning`/`tool` parts, and `<system-update>` / `<system-reminder>` blocks.

**Antigravity conversations:**

- Indexed from `~/.gemini/antigravity/conversation_summaries.db` (overridable via
  `ANTIGRAVITY_APP_DATA_DIR`).
- `list-antigravity-sessions` filters `conversation_summaries` to top-level
  (`parent_conversation_id = ''`, `nesting_depth = 0`), non-killed, titled conversations
  not marked `archived = 1` in `conversations_fts`, whose `workspace_uris` include `--cwd`
  (or all workspaces with `--all-projects`). Live status is `working` when `status` is
  `CASCADE_RUN_STATUS_RUNNING` or `not_fully_idle` is set.
- `export-antigravity-session` reads `brain/<id>/.system_generated/logs/transcript_full.jsonl`
  (falling back to `transcript.jsonl`), extracting `<USER_REQUEST>` text from `USER_INPUT`
  steps and visible prose from `PLANNER_RESPONSE.content` while dropping `thinking`,
  `tool_calls`, `GENERIC`, `SYSTEM_MESSAGE`, and `CHECKPOINT` steps.

**Claude.ai chats:**

- Reads encrypted cookies from `~/Library/Application Support/Claude/Cookies`, decrypts them
  with the macOS Keychain key (`Claude Safe Storage` / `Claude Key`), and queries
  `https://claude.ai/api/organizations/<lastActiveOrg>/chat_conversations`.

**Chrome web chats (`chrome_chats.py`):**

- Drives your connected Chrome session through the `browse` CLI (`browse status`,
  `browse tabs`, `browse execute`, configurable via `BROWSE_BIN`).
- Opens a temporary background tab in its own `jsonl2md-chrome` group (never touching your
  open tabs) and always closes it in a `finally` block.
- Supports `claude.ai/chat/<id>` (loads earlier messages and expands collapsed turns),
  `gemini.google.com/app/<id>` (scrolls through and expands virtualized turns), and
  `chatgpt.com/c/<id>` (classic `[data-message-author-role]` threads, and virtualized
  `[data-turn-key]` threads, which keep only a window of turns in the page: the thread is swept
  top to bottom and each turn collected by its key; a thread that never settles at both ends
  exits 1 and writes nothing).
- Accepts a full URL directly (fastest — opens one tab), or an exact title / unique id prefix
  resolved via `list-chrome-chats --site <claude|gemini|chatgpt|all>`.

## Output format

Every user/assistant turn renders as:

```
---

# User

---

{content}
```

The `---` lines render as horizontal rules in standard Markdown viewers; `# User` /
`# Assistant` between them gives an unambiguous speaker label.

## Intentional trade-offs

- **`DEFAULT_CWD` defaults to the active git repository root** (falling back to the current
  working directory when outside a git checkout). Pass `--cwd <path>` to target another
  project, or `--all-projects` on OpenCode and Antigravity list/export commands.
- **Session listings are curated.** Default list verbs surface titled, non-archived, top-level
  entries matching `--cwd` (subagents are excluded). Raw session/task/conversation ids remain
  directly addressable for export.
- **`list-chats` and `export-chat --all` are bounded by `--limit`** (default 30).
- **Tool calls, tool results, thinking/reasoning blocks, system messages, and synthetic updates
  are stripped.** The output is strictly spoken dialogue (including Claude `queue-operation`
  messages and Codex user requests carrying attached files).
- **Dataless iCloud files are never hydrated silently.** Reading an offloaded transcript by raw
  id refuses unless `--allow-icloud` is passed (which hydrates that single file and immediately
  re-evicts it). Archived Codex threads fall back automatically to local `thread_history_1.sqlite`;
  archived Antigravity conversations use locally indexed dialogue when it includes quotes,
  then fall back to `conversations_fts`. Codex and Antigravity exports keep each available
  selection beside its reply.
- **Output filenames are the session/chat title verbatim**, with `/`, `\`, and `:` replaced by
  `_`. Filename collisions overwrite.
- **macOS only.** Cookie decryption, Keychain names, and desktop app paths are macOS-specific.
- **No license file.** Treat it as a reference implementation; copy what's useful.
