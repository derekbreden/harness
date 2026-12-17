---
name: disk-on-this-mac
description: "Disk, swap, and APFS observations on the 8 GB M3 Mac, with a link to the shared disk cleanup skill"
metadata:
  type: reference
  model: Codex, gpt-6.2-sol, max effort
---

Free disk is the swap ceiling on this 8 GB Apple M3. Disk exhaustion under swap growth has caused slowdowns and restarts. The [disk skill](../../skills/disk/SKILL.md) contains the cleanup and reporting procedure for all four harnesses. The [disk watcher](../../tools/disk-watch/README.md) describes the ten-minute job.

### Measuring accurately

- `df -k /System/Volumes/Data` counts free blocks. Finder includes purgeable space through `NSURLVolumeAvailableCapacityForImportantUsageKey`.
- `~/Documents` and `~/Desktop` sync to iCloud Drive. Finder Size includes files represented by dataless placeholders (`SF_DATALESS`, `st_flags & 0x40000000`).
- `du` charges APFS clones at full size. `getattrlist` exposes per-file private size and clone ID via `ATTR_CMNEXT_PRIVATESIZE | ATTR_CMNEXT_CLONEID` and `FSOPT_ATTR_CMN_EXTENDED`. On 2026-12-14, 50 Chrome code-sign clones under `/private/var/folders/*/*/X/com.google.Chrome.code_sign_clone/` measured 109.7 GiB in `du` and 0.02 GiB of unshared blocks.
- Cargo hard-links binaries into the profile directory. An earlier 40.7 GB of pruned build paths yielded 11 GiB of free blocks. `atime` records the first read after a write on this Mac.
- macOS privacy restrictions can hide Trash, Photos, Mail, Messages, and browser data from the shell. Finder's `physical size` AppleScript property can read some otherwise hidden locations with existing Automation permission. Spotlight includes dataless files and omits directories in Search Privacy.

### Current Mac storage configuration

- Spotlight Search Privacy includes `~/Developer`, `~/.gemini`, `~/.codex`, `~/.cache`, `~/.platformio`, `~/.local`, `~/.cargo`, and `~/.rustup`.
- iCloud Drive has 2 TB and Optimize Mac Storage is enabled. Archived Claude, Codex, and Antigravity transcripts go to `iCloud Drive/Agent transcripts/`. After `brctl evict`, CloudKit can retain purgeable copies under `~/Library/Caches/CloudKit/com.apple.bird/.../MMCS/ClonedFiles` until macOS reclaims them. See [[archived-transcripts-in-icloud]].
- Claude Desktop's `preferences.secureVmFeaturesEnabled` is false. The ~12 GiB Cowork VM is disabled and Claude Code still runs.

### Temporary build and session storage

- Parallel Bomcad builders produced about 20 GiB/hr of rehashed Cargo output on 2026-12-14. The project had 13 builds of the same documentation crate in half an hour.
- On 2026-12-17, 195 idle agent copies in `/private/tmp` measured 54 GiB and reclaimed 27 GiB. Archived Codex visualizations measured 14 GiB and reclaimed about 10 GiB. Six archived Claude scratch directories reclaimed about 2.2 GiB. Derek asked for the generated leftovers of archived conversations to go after saving the transcripts.
- macOS clears `/private/tmp` at reboot. Claude's long scratch paths include the CLI session UUID. Short paths use the first 16 hex digits of its SHA-256, reduced modulo 10^12 and zero-padded. Scratch pruning can update a directory's mtime without touching its files.

Related: [[archived-transcripts-in-icloud]], [[shell-find-grep-are-wrappers]].
