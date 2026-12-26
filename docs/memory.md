# Memory

Shared across Claude Code, Codex, OpenCode, and Antigravity under
`~/Developer/harness/memory/`:

- **Global**: `memory/global/` (`MEMORY.md` + `TOOLING.md` + topic notes) — durable
  facts about this Mac, tools, and harnesses.
- **Public project**: `memory/projects/<project>/` (`MEMORY.md` + topic notes).
- `[[slug]]` wikilinks resolve across `memory/global/` and the active project's
  memory dir.

## Public-only precedent

`derekbreden/harness` is **public**. Exclude private repos (such as the working
`biography` repository, which holds third-party names/letters, raw imports, and
private chats, even though Derek's edited biography and health history are now
published at `derekbreden.com/biography/`) and personal folders from what gets
**written** here — keep private notes in untracked
`~/.claude/projects/<encoded-cwd>/memory/`. Never write secrets, API
keys, passwords, home street addresses, financial/tax details, third-party
personal data, or private-repo content into `~/Developer/harness/memory/`. This
is a write boundary, not a read restriction: reading `~/Developer/biography`
(`WORLDVIEW.md`, `claude-chats/`) when Derek's perspective, taste, or prior
thinking is relevant is encouraged.

## What to store and note format

Store ground truth about this Mac, tools, external references, and dated
in-flight state not in the repo; verify named files, functions, or flags before
relying on them. One topic per file:

```markdown
---
name: <short-kebab-case-slug>
description: <one-line summary>
metadata:
  type: user | feedback | project | reference
  model: <app, model, effort>
---

<fact; date in-flight state and separate Derek's words from agent reasoning; link [[other-note]]>
```

Set `model` from `jsonl2md whoami` (without `Model:`). Keep one
`- [Title](file.md) — hook` line in the matching `MEMORY.md` (or
`memory/global/TOOLING.md` for Mac, toolchain, media, print, and craft quirks);
update existing notes instead of duplicating, and delete obsolete ones.

## Recording memory changes

When recording a change under `~/Developer/harness/memory/`, run
`git -C ~/Developer/harness remember` on the changed paths with subject
`memory(<global|project>): <concise summary>` (plus body, `--experience`, and
`--derek` following `commits-and-provenance.md`). `git remember` reconciles
with `origin/main`, attaches provenance, and syncs to shared history in one
step.
