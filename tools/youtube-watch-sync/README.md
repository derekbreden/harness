# youtube-watch-sync

Ongoing sync of authenticated YouTube watch history from Google My Activity
(`https://myactivity.google.com/product/youtube`), automatic caption transcript
collection for news-relevant categories, local SQLite FTS5 indexing, and
recurring digest emails for inbox-reading agents.

## What it stores

Inside the configured destination directory (typically a private Git repository):

- `history.jsonl` — Canonical chronological watch ledger, deduplicated by
  `(video_id, watched_at)` with exact UTC & local timestamps, channel metadata,
  duration, device surface (`TV`, `iOS`, `Web`), and assigned category.
- `index.sqlite` — SQLite database with `watches`, `videos`, and
  `transcripts_fts` (FTS5 full-text search over titles, channels, descriptions,
  and transcripts).
- `transcripts/<video_id>.md` — Markdown files with YAML frontmatter and
  paragraph-formatted timestamped captions fetched via YouTube's Innertube
  player API (pure Python stdlib, no extra packages).
- `sync-manifest.json` — Per-video metadata and incremental transcript cache.

## Configuration and setup

Personal paths, email addresses, agent names, standing news domains, and channel
category overrides live strictly outside this repository in
`~/.config/youtube-watch-sync/config.json`:

```sh
youtube-watch-sync init --dest /path/to/private-repo/youtube --to-email you@example.com
youtube-watch-sync sync
youtube-watch-sync status
youtube-watch-sync search "topic"
```

## Agent digest emails (`email-agents`)

Generates a plain-text digest for always-on inbox-reading agents covering newly
watched videos in configured news-relevant categories (default:
`ai_engineering`, `manufacturing_hardware`, `science_society_ideas`), including
clean full transcripts for short/medium videos and head+tail excerpts for long
lectures.

- Tracks already-emailed `video_id`s in
  `~/.local/state/youtube-watch-sync/email-state.json` so recurring runs never
  duplicate videos.
- Skips sending cleanly when there are zero new relevant videos.
- Uses Gmail SMTP (`smtp.gmail.com:465`) with the app password stored in
  `lockbox` (`gmail-app-password`).

```sh
# Render exact email to a preview file without sending or mutating state
youtube-watch-sync email-agents --preview /tmp/youtube-digest-preview.txt

# Check what would be emailed
youtube-watch-sync email-agents --dry-run

# Send now
youtube-watch-sync email-agents
```

## Scheduled execution and failure recovery

`~/Developer/harness/install.sh` installs the
`com.derekbredensteiner.youtube-watch-sync` LaunchAgent (every 4 hours, log at
`~/.local/state/youtube-watch-sync/sync.log`):

- Opens a single background tab in Chrome via the `browse` CLI and always closes
  it in `finally`.
- Uses `fcntl.flock` to prevent overlapping runs.
- Commits only the sync directory (`git commit --only -- <dest>`), rebases with
  `--autostash`, and pushes to `origin/main`.
- Treats Chrome-closed / offline states as transient `deferred` (no spam; emails
  via `notify-derek` only after 72 hours without a sync).
- Sends a throttled email via `notify-derek` if Google authentication expires or
  an unexpected error repeats, clearing cooldowns automatically on recovery.

Run tests with `python3 tools/youtube-watch-sync/test_youtube_watch_sync.py`.
