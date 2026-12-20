---
name: disk
description: Check disk space and safely reclaim storage across Derek's Mac. Use for a fresh whole-Mac cleanup, periodic disk checks, build and agent scratch cleanup, or checking that archived work has been offloaded.
---

# Disk cleanup

Start each pass with the current Mac. Measure actual free blocks with `df -k /System/Volumes/Data` and run `disk-watch --audit --record`. Survey the Data volume by top-level subtree so today's large or growing locations can surface outside the last report's paths. Follow the largest current users and recent writes into their source, including other projects, temporary volumes, app stores, caches, and archives. Stay on the local filesystem. Skip cloud-only entries and symlinks. Use the earlier inventory to identify changes after measuring the current machine. [Disk on this Mac](../../memory/global/disk-on-this-mac.md) explains Finder availability, APFS clones, hard links and locations with restricted access.

Check which harnesses, builders, preview servers, and browser instances are active using working directories, open files, actual writes, and thread or build status. An open sidebar entry alone gives no evidence of activity. Check memory pressure and swap. Attribute pressure or fast loss of space to the actual workloads. Use status and counts in reports and keep credentials, raw process arguments, launch scripts, and device logs private.

## Reclaim space

- Read the recent `~/.local/state/disk-watch/loop.log` and `history.jsonl`. Verify the ten-minute `com.derekbredensteiner.disk-watch` LaunchAgent. Kickstart that same job once when idle and check its exit and results. Diagnose a last successful run older than 20 minutes. Restore a missing job from its existing plist in `~/Library/LaunchAgents`. Let a progressing run finish. [disk-watch rules](../../tools/disk-watch/README.md) explain what the job can remove and how to preview it.
- Investigate material storage outside the watcher's candidates. Find the owner and whether the data is reproducible before removing it. Check package-manager previews and running programs before pruning obsolete versions. Clear expired caches when their consumers are idle. For Chrome code-sign copies, verify the bundle, keep open copies, and require at least 15 minutes idle. Compare physical free space before and after deletion. Where clones or hard links dominate, use unshared blocks to rank candidates. Keep unique work, live data, user files, and dependencies in use. Keep Git stores with alternates, unknown state, unpublished work, or dependent worktrees. When a material candidate needs a decision, give Derek its measured size and the concrete tradeoff.
- Preserve Home Soda Machine recordings, printer imports, camera staging, and print assets — let its own scheduled cleanup handle expired caches rather than deleting managed media or cache files directly.

## Archived conversations

Derek approved removing generated leftovers of archived conversations while keeping searchable conversation history. Verify each item's archive state by ID and ownership, and confirm it is idle before removing it.

- **Claude Code.** The watcher matches scratch IDs to archived sessions, checks for live aliases and open files, and removes registered worktrees through Git once their work is safe in a retained checkout.
- **Codex.** The watcher reads archive status from the local state database and removes matching generated visualization directories while Codex is closed. Active and unknown IDs, worktrees, and live databases stay.
- **Antigravity.** Use the existing [transcript offloader](../../offload/README.md). It follows the archive record to the conversation and children, and offloads their logs, scratch, media, and eligible conversation databases. Preserve user uploads, live databases, and iCloud links. `disk-watch --free` also prunes idle disposable Rust `target/` trees inside inactive `brain/*/scratch/` folders.
- **OpenCode.** Check archive state in `session_v2.time_archived`. Its history lives in one SQLite database. Clear only separately verified generated outputs tied to archived IDs. Keep the database and shared repo and snapshot stores.

Verify the hourly `com.derekbredensteiner.transcript-offload` job and its log in `~/.config/transcript-offload`. Track moves, uploads awaiting eviction, restores, and failures. Recover a missing or stalled job the same way as disk-watch. Preserve transcript and index data.

## Reporting

Lead with actual free space, the trend and low, what drove the change, and what you reclaimed. Include material blockers, archive/offload status, active builders or temp growth, and any candidate that needs Derek's decision with its measured size and concrete tradeoff.
