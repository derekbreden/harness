---
name: local-url
description: Always-on loopback server (localhost:4777) and local-url CLI so local HTML/SVG views open rendered in a browser instead of raw code in an editor sidebar
metadata:
  type: reference
  model: Antigravity, gemini-4-neon, xhigh effort
---

`~/.local/bin/local-url` (`~/Developer/harness/tools/local-url/local-url`) converts a local file or folder path into a live `http://localhost:4777/...` URL served by the always-on LaunchAgent `com.derekbredensteiner.local-url` (installed by `~/Developer/harness/install.sh` using Apple's `/usr/bin/python3`).

- **Mounted roots** (loopback `127.0.0.1` and `::1` only, `GET`/`HEAD` only, `Cache-Control: no-store`, byte ranges supported):
  - `/dev/` → `~/Developer/`
  - `/brain/` → `~/.gemini/antigravity/brain/`
  - `/codex/` → `~/.codex/visualizations/`
- **Usage**: `local-url <path>` verifies the path exists and prints the URL (`--open` also opens it in Google Chrome; `--status` checks `/healthz`). Accepts relative paths, `file://` URIs, and `?query`/`#fragment` suffixes.
- **Why**: Antigravity opens `file://` links to `.html`/`.svg` files outside `UserFacing: true` artifacts as raw source code in the right-hand editor sidebar, and browsers restrict `file://` origins. `http://localhost:4777/...` links open rendered in a browser across Antigravity, Claude Code, Codex, and OpenCode.
- **Antigravity link target**: clicking an `http://` link opens Antigravity's built-in browser (with an **Open in external browser** button) by default, `Option`-click or `Shift`-click opens directly in Chrome, and **Settings → Browser → Open Links In → External Browser** makes every single click jump straight to Chrome.
