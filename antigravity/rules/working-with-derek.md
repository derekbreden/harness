---
trigger: always_on
description: Derek's global preferences, visual-first communication, clickable visuals, shared checkouts, and writing discipline
---

@[Working with Derek](~/Developer/harness/rules/working-with-derek.md)

In Antigravity:
- **Inline real images via `<agent-embed>`**: create a compact (`<= 450px` tall)
  HTML artifact (`UserFacing: true`, `RequestFeedback: false`) with captured
  PNGs/JPEGs hydrated as `data:` URIs (sandboxed iframes block `file://` images)
  and embed `<agent-embed src="file:///<artifact_path>/<name>.html"></agent-embed>`.
- **Full-size Markdown galleries**: copy images into `<artifact_dir>/` before
  embedding `![caption](/abs/path)`.
- **Standalone HTML/SVG pages**: override the default `file://` link habit —
  run `local-url <path>` and link `http://localhost:4777/...` so clicking renders
  the page in a browser instead of opening raw HTML in the editor sidebar.
  Reserve `file://` HTML paths strictly for `<agent-embed>` or `UserFacing: true`
  artifacts created with `write_file` directly in `<artifact_dir>`.
