# disk-watch

Keeps this Mac's disk from filling while agents build. Free disk is the swap ceiling on the
8 GB M3 (see the `disk-on-this-mac` memory note), and parallel Rust builds can eat 20 GiB an hour.

```sh
disk-watch                    # measure, record one history row, print a short check-in
disk-watch --audit            # read-only Mac inventory, without a history row
disk-watch --audit --record   # save sizes for the next hourly comparison
disk-watch --free             # also remove what is safe to remove
disk-watch --free --dry-run   # list what --free would remove
```

## Mac inventory

The hourly check runs `disk-watch --audit --record`. It measures local folders
in the home directory, selected Library folders, shared storage, applications,
installed tools and temporary files. It includes storage for Claude, Codex,
Antigravity and OpenCode even while they are closed. It skips cloud roots,
dataless files, links and other volumes, and lists locations with incomplete
access. It counts hard links once per root. Nested figures overlap.

Every project in `~/Developer` gets a size and activity check. The scan also
finds nested checkouts, build outputs, dependencies and caches across those
locations. It reports most nested folders from 8 MiB and temporary workspaces
from 64 MiB. It flags new entries and changes of at least 8 MiB. With `--record`
it saves the time, hashed paths and sizes in a private local file at
`~/.local/state/disk-watch/inventory.json`. A process reference can be a
background service. Confirm current work before acting on a size.

Git's dry run identifies loose copies of packed objects. The check reports
the count and disk blocks in single-link files. An alternate object store
may hold the only packed copy. Keep those loose files. Verify the local pack
and the repository state before any manual cleanup. The watcher leaves Git
objects, dependencies, print assets and recordings alone.

For Home Soda Machine the scan includes printer imports, active recording
staging and the status of the printer archive, timelapse cleanup and Canon
offload. It reads selected counters from local logs without opening cloud
recordings. The hourly check also runs `repo-tools cache-gc` in the checkout
in preview mode. Its own scheduled cleanup handles expired files.

The [hourly transcript archive](../../offload/README.md) handles chat history.
The cleaner leaves live databases, conversation archives and the search index
alone. Free space on the Data volume reflects ongoing writes, shared APFS
blocks and delayed reclamation of iCloud copies.

## What `--free` removes

| When | What |
| --- | --- |
| Claude closed and no session file in use | In known Claude scratch, Cargo targets with the expected layout, Bomcad test binaries and replaced web preview bundles idle for 3 hours. |
| Inactive Antigravity conversation | In `~/.gemini/antigravity*/brain/*/scratch/`, disposable Cargo target directories idle for 3 hours when the conversation is idle in `conversation_summaries.db` and unreferenced. |
| Conversation archived | Owned Claude scratch after verifying that no live session shares the ID and the files are idle. Registered worktrees are removed through Git after checking that the retained checkout holds their commits and the worktree has no unique changes. Codex visualizations for archived thread IDs go while Codex is closed, along with the empty date folders they leave. Transcripts and live databases stay. |
| Cache idle for a day | Unused Clang module cache when compilers are quiet and cached Chrome updater packages when the updater is idle. |
| Agent temp copy idle for 3 hours | Verified project checkouts, app builds, and disk images in owned top-level `/private/tmp` scratch directories with at least 20 MiB of allocated data. Recent Claude, Codex, and Antigravity transcript references, open files, running commands, and mounted images keep a copy in place. |
| After each scan | Rust builds whose package or version is gone from the workspace's `Cargo.lock`. Local crates' re-hashed builds. Local build configurations unused for 3 hours. Incremental caches a newer cache of the same crate replaced 30 minutes ago. |
| Below `--floor` (30 GiB free) | Everything else that is not the newest of its kind (registry crates' older builds, alternate configurations, younger incremental caches), least recently built first, until `--target` (40 GiB). |
| Still below `--floor` | Whole unused Rust, SwiftPM and Xcode build folders idle a day outside the protected project (`--repo`, default Bomcad). |

Builds are told apart by configuration: target, features, profile and flags, as Cargo's
fingerprint records them. An older build of the same configuration is a re-hash. Cargo hashes a
crate's dependencies into its build id, so an edit to any dependency list re-hashes every crate
above it, and a busy workspace leaves a full set of dead builds behind each commit: on 2026-12-14
bomcad's `bomcad-docs-pdf` had 13 builds from the previous 30 minutes, and 14 GiB of builds went
stale within half an hour. Alternate configurations are live: two thirds of the older builds that
day were the same crate under another profile, rebuilt minutes apart.

It keeps the newest build of every configuration, anything built within `--min-idle`
(10 minutes), anything a running process names, and every Rust folder a running `cargo` or
`rustc` uses: it waits up to `--wait` (300 s) for a quiet moment, then checks again for
busy builds and refreshed fingerprints. A missing process or open-file
inventory defers removal. Symlinks and paths outside the current user's
ownership are excluded from removal.

Agent temp copies are checked by file timestamps so touching a build's
asset directory leaves its idle clock alone. Both shared scratch roots
(`claude-<uid>` and `bomcad-<uid>`) stay. A temporary checkout needs clean
files, including untracked files, and a permanent checkout that retains its
commits, refs and reflog history. Git checks leave the index unchanged.
Linked worktrees, alternate object stores, unfamiliar outputs and evidence
without a verified source stay. The watcher rechecks activity and file state
before removing a whole copy. It defers this step while OpenCode is running
because the recent-reference scan covers Claude, Codex, and Antigravity
(desktop and CLI).

## Alerts

When a non-dry-run check finishes below `--alert-below` (default `20` GiB free,
`0` disables) or hits an unexpected error, `disk-watch` sends an email via
`notify-derek` (never macOS banners). State lives privately in
`~/.local/state/disk-watch/alert.json`: repeats wait 12 hours unless free space
drops another 5 GiB or crosses below 10 GiB, and low-disk state resets once
free space recovers to 5 GiB above the threshold. Alerts include only
counts and status, never paths or secrets.

## How it finds things

- **Claude Code scratch**: `/private/tmp/claude-501/s/<id>`, where `<id>` is
  `int(sha256(cli_session_id).hexdigest()[:16], 16) % 10**12`, zero-padded to 12 digits. Older
  sessions use `/private/tmp/claude-501/<encoded cwd>/<cli session id>/`. Titles and archived
  state come from `~/Library/Application Support/Claude/claude-code-sessions/*/*/local_*.json`
  (`cliSessionId`, `lastAssistantCliSessionId`, `isArchived`).
- **Rust build folders**: `~/Developer/*/target`, `~/Developer/*/*/target`,
  `~/Developer/*/*/*/src-tauri/target`, agent worktrees (`~/Developer/*/.{claude,gemini,antigravity}/worktrees/*/target`,
  `~/.gemini/antigravity/{worktrees,workspaces}/*/target`), build folders inside Claude and Antigravity
  (`~/.gemini/antigravity*/brain/*/scratch/**/target*`) scratch, and `/private/tmp/<project>-*/target` for local projects.
  Each agent worktree compiles its own build, and much of it shares blocks with
  other builds as APFS clones: on 2026-12-18 two Bomcad agents' worktree builds
  measured 46 GiB allocated and 20 GiB unshared, and removing 9.0 GiB of their
  dead builds freed 1.5 GiB. Cargo 1.100
  lays a build out as `<profile>/build/<package>/<hash>/{fingerprint,out}`; the fingerprint
  names the target and holds its configuration, and the dep-info in `out/` says whether the
  sources are local or which registry version they came from. Incremental caches are
  `<profile>/incremental/<crate>-<hash>` and carry no configuration, so only their crate and age
  tell them apart.
- **Freed bytes** count only files with no other hard link. Cargo hard-links finished binaries
  into the profile folder, so summing folder sizes overstates what a delete frees.

Regular measurements and cleanup runs append one JSON line to
`~/.local/state/disk-watch/history.jsonl`. The sparkline shows the last 12 runs.
The ten-minute LaunchAgent writes its check-ins to
`~/.local/state/disk-watch/loop.log` and runs independently of any agent app.
The after-run free space is the actual gain measurement, because allocated sizes
include shared APFS blocks.

Tests: `python3 test_disk_watch.py`.
