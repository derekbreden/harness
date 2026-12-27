# transcript-index

Unified local SQLite + FTS5 search index across **Claude Code**, **Codex**,
**Antigravity**, **OpenCode**, Markdown chat archives, and `claude.ai`/ChatGPT
exports.

Raw multi-gigabyte transcripts remain offloaded in `iCloud Drive/Agent transcripts/`.
Clean spoken dialogue, session metadata, compact tool ledgers (commands and
files touched without multi-MB stdout or base64 pixels), provenance flags, and
raw byte offsets live locally in `~/.local/share/transcript-index/index.db`.
Search and session lookup leave offloaded files in iCloud.

## Quick usage

```sh
# Search across all runtimes (also available as `jsonl2md search ...`)
transcript-index search "calibration curve"
transcript-index search "Popper" --human-only --sort newest
jsonl2md search '(two)' --human-only --literal
jsonl2md search 'Not quite' --human-only --literal --next
transcript-index search "bezel" --runtime codex --project homesodamachine --no-tools
jsonl2md search '"plugin working"' --project bomcad --human-only

# Inspect a matching session locally
transcript-index show claude:<uuid> --around 14 --context 5

# Drill into raw JSONL around one hit (hydrates ONLY that 1 file, then re-evicts)
transcript-index drilldown claude:<uuid> --seq 14 --allow-icloud

# Incremental local sync (Codex SQLite, Antigravity local + conversations_fts, OpenCode, local Claude)
transcript-index update

# One-time safe batched backfill of dataless iCloud transcripts (download -> index -> evict)
transcript-index backfill-icloud --dry-run
transcript-index backfill-icloud

# Import claude.ai or ChatGPT conversations.json exports (or Markdown chat folders)
transcript-index import-export ~/Downloads/conversations.json --project biography

# Index health & coverage
transcript-index stats
```

## Provenance flags (`origin`)

The `origin` field records how the message entered the conversation.

- `human`: normal typed user message
- `queue_op`: Claude Code `queue-operation` (`enqueue`) message (deduplicated against following identical `user` records)
- `attachment`: user prompt carrying attached screenshots/files (preserving `## My request:` text)
- `wrap_up_button`: click on a Claude `mcp__ccd_turn__wrap_up` button (agent-authored prose)
- `agent_brief`: input to a delegated agent, including Antigravity jobs with an agent name and no parent
- `relay`: cross-session traffic and agent handoffs
- `system`: automated check-ins, continuation summaries, and client notices
- `cli_input`: Antigravity CLI input, which can come from a person or a script
- `assistant`: visible assistant prose
- `tool`: compact per-turn tool ledger (commands run, file paths read/edited, URLs fetched)
- `memory`: synced `claude.ai` memory notes (Melange files, synthesized summary, project instructions)

Pass `--human-only` to search `human`, `queue_op`, and `attachment` in main sessions.
It also returns `cli_input` from conversations opened in Derek's own folders
(`~/Developer` and the projects in it), where the words are his. Readers and
checks started by scripts run in scratch folders or with no workspace, and stay out.

For Antigravity, `search --human-only` and `show --human-only` leave out a
leading `[Chat Mode — Intellectual Partner]` instruction block through its
`---` separator. Attachment lines stay in place. The same words later in the
request remain searchable. This applies before the result limit, even when
the original file is offline. Omit `--human-only` to inspect the full input
at the same turn number and byte offset.

Search collapses Claude messages inherited by forks when project, timestamp,
origin and text match. Each session still retains its copy in `show`. For every
CLI conversation, scripted ones included, use `--origin cli_input`. The project filter matches the
recorded project name. Omit it when looking for a discussion in another workspace.

The index folds case, so `self` also finds `Self`. When the matched words come in
another case than the query's, the results open with a `case:` line that counts the
turns for each. Add `--case` to keep only turns in the query's case, before the limit
is applied (with `OR`, one such word is enough). `--json` lists each row's `matched`
words as typed.

Plain word and phrase searches also bridge `voice ~ text` equivalents in the
`search_bridges` array in `tools/charm-lint/spoken_lexicon.json` (plus optional local
`~/.config/transcript-index/spoken_lexicon.json`), such as `loki` ↔ `low key`,
`git remember why` ↔ `get remember why`, `my self` ↔ `myself`, and deliberate word
splits (`ex plain` ↔ `explain`, `re fine` ↔ `refine`, `At tension` ↔ `attention`).
These are search paths only. Keep alternatives out of speech and spelling
entries unless they belong there independently. Old local entries with
`"search_bridge": true` still work. Within a quoted phrase the alternatives
stay adjacent to the surrounding words (up to 64 combinations per phrase).
When a turn matches through a sibling form, the results report a `voice ~ text:`
header line (and `voice_bridge` in `--json`). Pass `--exact-words`, `--case`, or
`--literal` to keep only the query's exact words.

`--literal` finds the exact substring, including case, spaces, punctuation
and line breaks. It scans the filtered turns, newest first by default.
In zsh, `jsonl2md search $'...\n\n(' --literal --human-only` looks for
three dots, a blank line and an opening parenthesis. This differs from
the single character `…`. A literal search for `fine` shows
`re⟦fine⟧ and add⟦fine⟧` together. Each non-overlapping match in the
excerpt is marked. The count still refers to turns. In a reply the
selected speaker's words stay unmarked. Use ordinary word search for
related forms.

`--next` puts each match between the end of the reply it answers and the
next thing he said in that conversation. Use it to learn what a short word
of his asks for. A count can't say: `Not quite` stood in our notes as
"close" for two days, and what he said next was a different picture.

Codex selections and Antigravity quote blocks appear beside the reply
in `show`, including repeated selections and comments with no further
request. A search matches the reply's own words. Short replies show
their selections in the result. For longer ones use `show` or `--json`.
In JSON, `reply` includes the selected lines prefixed with `>` when
available. The indexed `text` excludes the selected words. A handoff
from Antigravity Desktop points back to the earlier conversation.
Unmatched quote markers stay unresolved if the source lacks the selections.

## Names (`title`)

A chat keeps the title its app shows. A helper is titled by its job, then the chat
it worked for: `Seam audit · Teapot`. A helper of that helper reads
`Wall fit · Seam audit · Teapot`.

| App | Where the job's name comes from |
| --- | --- |
| Claude Code | `description` in the parent's Agent call, or in `agent-<id>.meta.json` beside the helper |
| Codex | the last part of the helper's `agent_path` |
| Antigravity | the role its parent gave it, or a workflow's log line for that worker |

The `jobs` table keeps these names, so a helper and its parent can be read in either
order. Renaming a chat renames its helpers at the next lookup. A helper with no job
name goes by the first thing it was told that the others of its parent were not.
Helpers of one parent with the same name are numbered.

## Automatic updates

`search`, `show` and `stats` refresh the default index from local sessions first.
`jsonl2md search` uses the same path. A runtime filter limits the refresh to
that app. Use `--indexed-only` for a query against the stored snapshot. A
separate database passed with `--db` also skips automatic imports.

The hourly offload job and `transcript-index update` reconcile Claude Code,
Codex, Antigravity desktop and CLI, OpenCode, and any `claude-chat-sync`
directories configured in `~/.config/transcript-index/sources.json` (runtime
`claude_web`). A failure in one app produces
a warning and the other apps still refresh. Before a transcript moves to iCloud,
the offload job indexes its local contents. Antigravity summaries can repair
titles and agent labels even when the full log is offline.
