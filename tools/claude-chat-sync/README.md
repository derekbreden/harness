# claude-chat-sync

Ongoing text-only sync of authenticated `claude.ai` non-code chats and memory
into a local Git repository, indexed automatically into `transcript-index`
(`~/.local/share/transcript-index/index.db`) under runtime `claude_web`.

## What it syncs

- **Structured Melange memory** (`memory/melange/`): every Markdown memory file
  returned by `/api/organizations/<org>/melange/list` and `/melange/read`.
  Files removed on `claude.ai` are archived under `memory/melange/_removed/`
  instead of deleted.
- **Synthesized memory & controls** (`memory/summary.md`): top-level summary
  and explicit user memory overrides from `/api/organizations/<org>/memory`.
- **Preferences & projects** (`memory/preferences.md`, `memory/projects/`):
  standing instructions, memory settings, and Claude Projects with their prompt
  templates and knowledge docs.
- **All chats** (`transcripts/YYYY/MM/YYYY-MM-DD--<slug>--<id>.md`): active and
  archived conversations (text and voice, including workspace-upgraded chats),
  with inline artifacts, compact tool ledgers, and alternate edit branches.
- **Binary asset text extraction**: raw binaries are never committed. Attached
  text files, PDFs (`pdftotext` with Apple Vision OCR fallback for scanned
  PDFs), Office files (`.docx`/`.doc`/`.rtf` via `textutil`, `.xlsx`/`.pptx`
  via XML extraction), and images (compiled Apple Vision OCR) have their text
  extracted once into a local SQLite cache
  (`~/.local/state/claude-chat-sync/extract-cache.sqlite`) and inlined into the
  conversation Markdown.

## Configuration and setup

Personal paths and organization IDs live strictly outside this repository in
`~/.config/claude-chat-sync/config.json`:

```sh
claude-chat-sync init --dest /path/to/private-repo/claude-chats
claude-chat-sync sync
claude-chat-sync status
```

`init` also registers the destination directory in
`~/.config/transcript-index/sources.json` so `transcript-index search`,
`transcript-index show`, `transcript-index update`, and `jsonl2md search`
automatically refresh and search synced chats and memories.

## Scheduled execution and failure recovery

`~/Developer/harness/install.sh` installs the
`com.derekbredensteiner.claude-chat-sync` LaunchAgent (daily — every 24 hours,
log at `~/.local/state/claude-chat-sync/sync.log`):

- Uses a single background tab in Chrome via the `browse` CLI and always closes
  it in `finally`.
- Uses `fcntl.flock` to prevent overlapping runs.
- Commits only the sync directory (`git commit --only -- <dest>`), rebases with
  `--autostash`, and pushes to `origin/main`. Offline commits push
  automatically on the next run.
- Classifies Chrome-closed / offline states as transient `deferred` (no spam;
  emails via `notify-derek` only after 72 hours without a sync).
- Sends a throttled email via `notify-derek` (never macOS banners) if
  `claude.ai` sign-in expires (`401`/`403`) or an unexpected error repeats, and
  clears cooldowns automatically once sync recovers.

Run tests with `python3 tools/claude-chat-sync/test_claude_chat_sync.py`.
