# offload

`transcript_offload.py` keeps the transcripts of archived Claude Code, Codex,
and Antigravity sessions in iCloud Drive instead of on this Mac's disk. A Claude
Code session moves once the desktop app no longer shows it in the sidebar,
because it is archived or the app has no record of it, and none of its files has
been written for a day. Its transcripts and spilled tool results of 64 KB or
more go to `iCloud Drive/Agent transcripts/claude/projects/<project>/` under
their original relative paths, and a symlink takes each one's place. The app's
Settings → Claude Code → Archive inactive sessions decides when an idle session
leaves the sidebar.

A Codex rollout of 64 KB or more in `~/.codex/archived_sessions` moves to
`iCloud Drive/Agent transcripts/codex/archived_sessions/` once it has gone a day
without a write, with a symlink in its place. A rollout the Codex app has
unarchived into `~/.codex/sessions` gets its file back on the next run.

Antigravity conversations inherit the archive state of their root in
`~/.gemini/antigravity/conversation_summaries.db`. After a day without writes,
the job moves files of 64 KiB or more from `.system_generated/` and `scratch/`,
plus generated images, audio, video, PDF and HTML elsewhere in the conversation.
It leaves user uploads, unknown conversation IDs, linked directories and
unarchived work in place. It moves up to 1,200 eligible files per run, largest
first, and logs the remaining count and size. This spreads the individual
iCloud upload and eviction requests across hourly runs.

Archived, checkpointed `conversations/<uuid>.db` files of 64 KiB or more also
move after a day. A nonempty write-ahead log or linked SQLite sidecar protects
the database. Both kinds of file move under `Agent transcripts/antigravity/`
and keep a symlink at the original path. Unarchive a conversation and let the
next run restore its files before reopening it in Antigravity.

OpenCode keeps its session history in one live SQLite database
(`~/.local/share/opencode/opencode.db`), which is not symlink-offloaded.

Before moving each transcript file into iCloud Drive, `transcript_offload.py`
indexes its dialogue, metadata, compact tool ledger, and raw byte offsets into
the local SQLite FTS5 database at `~/.local/share/transcript-index/index.db`.
Each `--apply` run also syncs local Claude Code, Codex, Antigravity desktop
and CLI, and OpenCode conversations. [Transcript search](../transcript-index/README.md)
checks for new local messages between runs. Any iCloud copy under
`Agent transcripts` (excluding `.DS_Store`) is
evicted from disk once iCloud reports it uploaded and it has gone a day without
a write. A file inside a package, such as an `.rtfd` document, goes with its package,
because iCloud uploads and evicts a package as one item and reports no upload
state for the files inside. The walk skips evicted folders and packages, since
looking inside an evicted package downloads it again. App bundles stay on disk:
Launch Services keeps reading the apps it has registered, and on 2026-12-18 it
brought an evicted 130 MB test app back within minutes of each hourly eviction.

The Claude desktop app reads a transcript only from a regular file inside real
directories, so it shows an offloaded session's transcript as unavailable.
Unarchiving the session brings its files back on the next run. The Claude Code
CLI reads and appends through the symlinks, and iCloud downloads an evicted
copy on first read.

To search archived transcripts without downloading gigabytes from iCloud, use
`transcript-index search "<query>"` (or `jsonl2md search "<query>"`). Do not run
`rg -L` or `grep -R` across offloaded symlink directories; `walkguard` blocks
those walks.

## Use

```sh
# Dry run: what would move, come back, and be evicted
python3 offload/transcript_offload.py

# Move, restore and evict
python3 offload/transcript_offload.py --apply
```

`--hours` sets the idle time; the default is 24.

## Scheduled offload

`install.sh` renders `launchd/com.derekbredensteiner.transcript-offload.plist.in`
into `~/Library/LaunchAgents/` and loads it. The agent runs the script with
`--apply` every 3600 seconds and logs to `~/.config/transcript-offload/offload.log`.

A move into iCloud Drive can leave a local copy until the upload completes.
The log separates moved files, uploads still pending and local copies evicted.
Eviction asks the iCloud daemon about one file at a time. During a large upload
a run can take many minutes; a run that finds the previous one still going
exits.

A run brings sidebar sessions back first and evicts last. To bring an
unarchived session back now instead of on the next hourly run, restart the job.
`-k` stops a run that is still going:

```sh
launchctl kickstart -k gui/$(id -u)/com.derekbredensteiner.transcript-offload
```

Run the archive and restore tests with `python3 offload/test_transcript_offload.py`.
