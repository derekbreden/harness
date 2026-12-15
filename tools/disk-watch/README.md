# disk-watch

Keeps this Mac's disk from filling while agents build. Free disk is the swap ceiling on the
8 GB M3 (see the `disk-on-this-mac` memory note), and parallel Rust builds can eat 20 GiB an hour.

```sh
disk-watch                    # measure, record one history row, print a short check-in
disk-watch --free             # also remove what is safe to remove
disk-watch --free --dry-run   # list what --free would remove
```

## What `--free` removes

| When | What |
| --- | --- |
| Always | Scratch folders of archived Claude Code sessions. Rust builds whose package or version is gone from the workspace's `Cargo.lock`. Local crates' re-hashed builds. Local build configurations unused for 3 hours. Incremental caches a newer cache of the same crate replaced 30 minutes ago. |
| Below `--floor` (30 GiB free) | Everything else that is not the newest of its kind (registry crates' older builds, alternate configurations, younger incremental caches), least recently built first, until `--target` (40 GiB). |
| Still below `--floor` | Whole build folders nothing has written to for a day: Rust `target` folders, SwiftPM `.build`, Xcode `DerivedData`. |

Builds are told apart by configuration: target, features, profile and flags, as Cargo's
fingerprint records them. An older build of the same configuration is a re-hash. Cargo hashes a
crate's dependencies into its build id, so an edit to any dependency list re-hashes every crate
above it, and a busy workspace leaves a full set of dead builds behind each commit: on 2026-12-14
bomcad's `bomcad-docs-pdf` had 13 builds from the previous 30 minutes, and 14 GiB of builds went
stale within half an hour. Alternate configurations are live: two thirds of the older builds that
day were the same crate under another profile, rebuilt minutes apart.

It keeps the newest build of every configuration, anything built within `--min-idle`
(10 minutes), anything a running process names, and every Rust folder a running `cargo` or
`rustc` uses: it waits up to `--wait` (300 s) for a quiet moment, and prunes busy folders only
below `--critical` (10 GiB).

## How it finds things

- **Claude Code scratch**: `/private/tmp/claude-501/s/<id>`, where `<id>` is
  `int(sha256(cli_session_id).hexdigest()[:16], 16) % 10**12`, zero-padded to 12 digits. Older
  sessions use `/private/tmp/claude-501/<encoded cwd>/<cli session id>/`. Titles and archived
  state come from `~/Library/Application Support/Claude/claude-code-sessions/*/*/local_*.json`
  (`cliSessionId`, `lastAssistantCliSessionId`, `isArchived`).
- **Rust build folders**: `~/Developer/*/target`, `~/Developer/*/*/target`,
  `~/Developer/*/*/*/src-tauri/target`, and build folders inside Claude scratch. Cargo 1.100
  lays a build out as `<profile>/build/<package>/<hash>/{fingerprint,out}`; the fingerprint
  names the target and holds its configuration, and the dep-info in `out/` says whether the
  sources are local or which registry version they came from. Incremental caches are
  `<profile>/incremental/<crate>-<hash>` and carry no configuration, so only their crate and age
  tell them apart.
- **Freed bytes** count only files with no other hard link. Cargo hard-links finished binaries
  into the profile folder, so summing folder sizes overstates what a delete frees.

Each run appends one JSON line to `~/.local/state/disk-watch/history.jsonl`; the report's
sparkline shows the last 12 runs.

Tests: `python3 test_disk_watch.py`.
