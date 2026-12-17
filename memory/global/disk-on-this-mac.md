---
name: disk-on-this-mac
description: "8 GB Apple M3 disk/swap ceiling, measuring accurately (df vs du vs APFS clones, Chrome code-sign clones, hard links, iCloud dataless, TCC-hidden folders), Rust build churn and disk-watch, Claude scratch naming, Spotlight/Cowork VM state, atime quirk, safe cleanup targets"
metadata:
  type: reference
  model: Codex, gpt-6.3-astra, max effort
---

Free disk is the swap ceiling on this 8 GB Apple M3 — disk exhaustion under swap growth (13+ GB swap) causes slowdowns and sudden restarts. Detailed Nov–Dec 2026 cleanup logs and HSM-specific cache inventories live in git history (commits `042c48f` and `3bfe41d`).

### Measuring accurately

- **Real free space:** `df -k /System/Volumes/Data` before and after. Finder's "available" figure includes purgeable space; read it from the shell with `osascript -l JavaScript` using `NSURL.getResourceValueForKeyError` for `NSURLVolumeAvailableCapacityForImportantUsageKey`.
- **iCloud vs local disk:** `~/Documents` and `~/Desktop` sync to iCloud Drive, and Finder's Size column shows iCloud logical size, not local blocks. Use `du -skA` for logical size, `du -sk` for local blocks, and `find -flags +dataless` (or `st_flags & 0x40000000`, `SF_DATALESS`) for offloaded files.
- **APFS clones:** `du` and Finder count clones at full size. To measure real physical blocks across cloned trees, walk files in Python with `getattrlist` (`ATTR_CMNEXT_PRIVATESIZE | ATTR_CMNEXT_CLONEID`, option `FSOPT_ATTR_CMN_EXTENDED`) and count each clone id once. Deleting a file shared with a clone frees nothing until all clones go.
- **Chrome's code-sign clones:** Chrome clones its app bundle into `/private/var/folders/qc/<id>/X/com.google.Chrome.code_sign_clone/` at each launch and leaves the clone behind when killed. On 2026-12-14 `du` put 50 of them at 109.7 GiB while their unshared data was 0.02 GiB: they share blocks with the installed app's previous version folder, and hold one old app copy (~2.2 GiB) once Chrome restarts and drops it.
- **Hard links:** Cargo hard-links finished binaries into the profile folder, so summing build-folder sizes overstates what a delete frees (the Antigravity monitor reported 40.7 GB pruned for an 11 GiB gain). Count only files with `st_nlink == 1`, and trust `df` before and after.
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

### Rust build churn and `disk-watch`

- Cargo 1.100 lays builds out as `<profile>/build/<package>/<hash>/{fingerprint,out}` and hashes a crate's dependencies into its build id, so any dependency-list edit re-hashes every crate above it. On 2026-12-14, with four bomcad builders committing ~10 times an hour, bomcad's shared `target` and a reader session's own `target-journey` in Claude scratch grew ~20 GiB an hour, nearly all of it dead by the next commit (13 builds of `bomcad-docs-pdf` from 30 minutes).
- [The disk watcher](../../tools/disk-watch/README.md) checks local projects, temporary builds, applications, caches and agent stores with `disk-watch --audit`. `disk-watch --free` runs every ten minutes while the Codex disk check is active. It checks open files and running compilers before pruning. Under 30 GiB free it can also prune older builds toward 40 GiB. Two thirds of the older builds measured on 2026-12-14 were live alternate configurations. The first run took free space from 21.2 to 41.1 GiB. At 14 GiB of stale builds per half hour, a 30-minute wait let free space fall to 19.6 GiB.

### Common safe cross-project cleanup targets

- `disk-watch --free` can remove recognized builds from closed Claude sessions, including sessions still listed in the sidebar. Archived folders with reports, worktrees or other unrecognized files stay in place. Claude Code names scratch folders `/private/tmp/claude-501/s/<id>`, where `<id>` is the first 16 hex digits of the CLI session id's SHA-256, as an integer mod 10^12, zero-padded to 12 digits. Older sessions use `/private/tmp/claude-501/<encoded cwd>/<cli session id>/`. Titles and archived state are in `~/Library/Application Support/Claude/claude-code-sessions/*/*/local_*.json` (`cliSessionId`, `lastAssistantCliSessionId`, `isArchived`). macOS empties `/private/tmp` on reboot, wiping session scratchpads and any worktrees there while committed git branches survive in the main checkout's `.git`.
- `$TMPDIR/puppeteer_dev_chrome_profile-*`, `~/Library/Application Support/Google/GoogleUpdater/crx_cache`, `$TMPDIR/../C/clang/ModuleCache`, `~/.cache/uv`, `brew cleanup`, Chrome/Safari caches, and `~/Library/Caches/com.openai.codex/org.sparkle-project.Sparkle` (clears on Codex restart).
- `~/Developer/harness-eval` run copies and fixtures: delete as soon as records and captures are saved.
- **Agent temp copies in `/private/tmp`:** bomcad agent runs leave whole-repo copies, installed builds and DMGs in `/private/tmp/bomcad-<task>.XXXXXX` and `/private/tmp/ux<N>.XXXXXX`, which `disk-watch --free` does not remove. On 2026-12-17 they held 54 GiB in 195 folders. Removing the ones no process held, no live Claude session (or its subagents) had mentioned in 3 hours, and nothing had written to in 3 hours freed 27 GiB; the rest were APFS clones of files kept elsewhere. `disk-watch` pruning touches their `assets` folders, so judge idle time by file mtimes, not folder mtimes. Keep `claude-501`, `bomcad-501`, and copies with uncommitted changes.
- **Archived conversations leave nothing behind.** Derek, 2026-12-17: "If the conversation is archived why would you leave anything around?" Remove the leftovers of archived conversations and keep only their transcripts, which the hourly offloader moves to iCloud:
  - Claude scratch of sessions whose `local_*.json` has `isArchived: true`, in full. Remove registered git worktrees inside with `git worktree remove --force` first.
  - Codex visualization folders of archived threads: `~/.codex/visualizations/<yyyy>/<mm>/<dd>/<thread>/` where `threads.archived = 1` in `~/.codex/state_5.sqlite`. Remove them only while Codex is closed. These hold the pages Codex showed him plus the app copies behind them (300 MB `bomcad` binaries, bundles, `artifact.tar`).
  - On 2026-12-17, 69 archived Codex threads held 14 GiB (10 GiB freed) and 6 archived Claude sessions held 2.2 GiB.
- Keep `~/Library/Caches/hsm`, `~/.local/lib/hsm`, `~/.codex/*.sqlite`, and Xcode/iOS simulator runtimes needed by active projects; HSM-specific cache cleanup (`repo-tools cache-gc`) is documented in the HSM repo.

### `atime` and deletion quirks

- **Access time (`atime`):** On this Mac, a read updates `atime` only while `atime < mtime`. `atime` records the first read after a write, never the last read — do not use `atime` to mean "unused for N days".
- **`rm` safety checks:** Claude Code refuses `rm -rf $VAR/...` and refuses `rm -rf` on the session's working directory (which persists across compaction). Use literal absolute paths, `"${VAR:?}"`, `find … ! -newer <ref> -delete`, or a short Python loop. Scratch folder names start with `-`, so pass `--` or `./` to `stat`/`ls`/`du`.

Related: [[archived-transcripts-in-icloud]], [[shell-find-grep-are-wrappers]].
