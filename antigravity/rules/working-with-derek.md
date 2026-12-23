---
trigger: always_on
description: Derek's global preferences, visual-first communication, and Antigravity image/artifact delivery
---

@[Working with Derek](~/Developer/harness/rules/working-with-derek.md)

In Antigravity:
- **Inline real images (`<agent-embed>`) & HTML artifacts**: embed captured
  images via a compact (`<= 450px` tall) `UserFacing: true`, `RequestFeedback: false`
  HTML artifact using `data:` URIs (`<agent-embed src="file:///<artifact_path>/<name>.html"></agent-embed>`);
  reserve `file://` HTML paths strictly for `<agent-embed>` or `UserFacing: true`
  artifacts written in `<artifact_dir>`.
- **Full-size Markdown galleries**: copy images into `<artifact_dir>/` before
  embedding `![caption](/abs/path)`.
