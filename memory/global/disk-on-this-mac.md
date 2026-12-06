---
name: disk-on-this-mac
description: "8 GB Apple M3 disk/swap ceiling, measuring accurately (df vs du vs APFS clones vs iCloud dataless vs TCC-hidden folders), Spotlight/Cowork VM state, atime quirk, and safe cleanup targets"
metadata:
  type: reference
  model: Antigravity, gemini-4-neon, xhigh effort
---

Free disk is the swap ceiling on this 8 GB Apple M3 — disk exhaustion under swap growth (13+ GB swap) causes slowdowns and sudden restarts. Detailed Nov–Dec 2026 cleanup logs and HSM-specific cache inventories live in git history (commits `042c48f` and `3bfe41d`).

### Measuring accurately

- **Real free space:** `df -k /System/Volumes/Data` before and after. Finder's "available" figure includes purgeable space; read it from the shell with `osascript -l JavaScript` using `NSURL.getResourceValueForKeyError` for `NSURLVolumeAvailableCapacityForImportantUsageKey`.
- **iCloud vs local disk:** `~/Documents` and `~/Desktop` sync to iCloud Drive, and Finder's Size column shows iCloud logical size, not local blocks. Use `du -skA` for logical size, `du -sk` for local blocks, and `find -flags +dataless` (or `st_flags & 0x40000000`, `SF_DATALESS`) for offloaded files.
- **APFS clones:** `du` and Finder count clones at full size. To measure real physical blocks across cloned trees, walk files in Python with `getattrlist` (`ATTR_CMNEXT_PRIVATESIZE | ATTR_CMNEXT_CLONEID`, option `FSOPT_ATTR_CMN_EXTENDED`) and count each clone id once. Deleting a file shared with a clone frees nothing until all clones go.
- **TCC-hidden and root-only folders:** `du` cannot read `~/.Trash`, Photos Library, Mail, Messages, or Chrome's profile (leaving tens of GB invisible to the shell). Finder AppleScript sizes them with existing Automation permission:
  ```sh
  osascript -e 'tell application "Finder" to get physical size of (POSIX file "<path>" as alias)'
  ```
  `mdfind 'kMDItemFSSize > 700000000'` finds large Spotlight-indexed files (note it includes dataless iCloud files).

### Current Mac storage configuration

- **Spotlight:** `~/Developer`, `~/.gemini`, `~/.codex`, `~/.cache`, `~/.platformio`, `~/.local`, `~/.cargo`, and `~/.rustup` are excluded in System Settings → Spotlight → Search Privacy (so `mdfind` returns nothing under those trees and `mds_stores` stops burning CPU/RAM on build caches and agent stores).
- **iCloud Drive & transcript offloading:** Derek has the 2 TB iCloud plan (`brctl quota` prints remaining room; `defaults read com.apple.bird optimize-storage` is `1`; Photos uses Optimize Mac Storage). Archived Claude, Codex, and Antigravity transcripts are offloaded hourly to `iCloud Drive/Agent transcripts/` by `~/Developer/harness/offload/transcript_offload.py` ([[archived-transcripts-in-icloud]]).
- **`brctl evict` delay:** `brctl evict <file>` succeeds only on uploaded files (setting `SF_DATALESS`) and does not immediately increase `df` — CloudKit retains purgeable clones in `~/Library/Caches/CloudKit/com.apple.bird/.../MMCS/ClonedFiles` until macOS reclaims them.
- **Claude Desktop Cowork VM disabled:** `preferences.secureVmFeaturesEnabled: false` in `~/Library/Application Support/Claude/claude_desktop_config.json` disables the ~12 GiB Cowork VM (`claudevm.bundle`) while keeping Claude Code working and preventing VM re-downloads on app updates.

### Common safe cross-project cleanup targets

- Archived Claude sessions' `/private/tmp/claude-501/` scratchpads (folders are named by CLI session id; match against `~/Library/Application Support/Claude/claude-code-sessions/*/*/local_*.json` before deleting open sessions). macOS empties `/private/tmp` on reboot, wiping session scratchpads and any worktrees there while committed git branches survive in the main checkout's `.git`.
- `$TMPDIR/puppeteer_dev_chrome_profile-*`, `~/Library/Application Support/Google/GoogleUpdater/crx_cache`, `$TMPDIR/../C/clang/ModuleCache`, `~/.cache/uv`, `brew cleanup`, Chrome/Safari caches, and `~/Library/Caches/com.openai.codex/org.sparkle-project.Sparkle` (clears on Codex restart).
- `~/Developer/harness-eval` run copies and fixtures: delete as soon as records and captures are saved.
- Keep `~/Library/Caches/hsm`, `~/.local/lib/hsm`, `~/.codex/*.sqlite`, and Xcode/iOS simulator runtimes needed by active projects; HSM-specific cache cleanup (`repo-tools cache-gc`) is documented in the HSM repo.

### `atime` and deletion quirks

- **Access time (`atime`):** On this Mac, a read updates `atime` only while `atime < mtime`. `atime` records the first read after a write, never the last read — do not use `atime` to mean "unused for N days".
- **`rm` safety checks:** Claude Code refuses `rm -rf $VAR/...` and refuses `rm -rf` on the session's working directory (which persists across compaction). Use literal absolute paths, `"${VAR:?}"`, `find … ! -newer <ref> -delete`, or a short Python loop. Scratch folder names start with `-`, so pass `--` or `./` to `stat`/`ls`/`du`.

Related: [[archived-transcripts-in-icloud]], [[shell-find-grep-are-wrappers]].
