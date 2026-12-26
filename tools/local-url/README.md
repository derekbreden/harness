# local-url

Always-on read-only loopback static server and URL helper for opening local HTML pages, prototypes, reports, SVGs, PDFs, and media in a real browser instead of an editor sidebar.

## Usage

```sh
local-url /Users/derekbredensteiner/Developer/howmuchshouldichargefor.com/research/print-studio/flagship/search.html
# -> http://localhost:4777/dev/howmuchshouldichargefor.com/research/print-studio/flagship/search.html

local-url --open path/to/page.html   # prints the URL and opens it in Google Chrome
local-url --status                   # checks the LaunchAgent server on localhost:4777
```

Accepts absolute or relative paths, `file://` URIs, and optional `?query` / `#fragment` suffixes.

## Mounted roots

Served on `127.0.0.1:4777` and `[::1]:4777` (loopback only, `GET`/`HEAD` only, `Cache-Control: no-store`, HTTP byte ranges supported):

| URL prefix | Directory |
| --- | --- |
| `/dev/` | `~/Developer/` |
| `/brain/` | `~/.gemini/antigravity/brain/` |
| `/codex/` | `~/.codex/visualizations/` |

Older pages and pictures that [offload](../../offload/README.md) moved to iCloud Drive still open at their first address. One that is off this Mac's disk takes as long to open as it takes to come down.

Rejects non-loopback `Host` headers, path traversal, symlinks escaping the mounted roots and those iCloud folders, `.git`, `.system_generated`, `.env*`, and key/certificate files.

## LaunchAgent

Installed and loaded by `~/Developer/harness/install.sh` (`~/Library/LaunchAgents/com.derekbredensteiner.local-url.plist`), using Homebrew's Python like the other jobs. macOS lets it read iCloud Drive, and refuses Apple's `/usr/bin/python3`. Logs startup and errors to `~/.local/state/local-url/server.log`.
