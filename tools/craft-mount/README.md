# craft-mount

Mounts shared craft modules from `~/Developer/harness/craft/` into individual
product repositories so **Claude Code**, **Codex**, **OpenCode**, and
**Antigravity** each discover **only** the craft skills that repository uses—
keeping global Turn-1 context clean.

## How mounting works across all four clients

Each product repository declares `.agents/craft.json`:

```json
{
  "mount": ["visual-proof", "print-press", "direct-shop"]
}
```

`craft-mount sync` writes:
- Real, repo-confined files into `<repo>/.agents/skills/<module>/` (satisfies
  Antigravity workspace confinement, Codex repo skill discovery, and OpenCode).
- An intra-repo relative symlink `<repo>/.claude/skills/<module> -> ../../.agents/skills/<module>`
  (satisfies Claude Code; OpenCode deduplicates by skill `id`).

Managed directories carry a `.craft-managed` digest marker so `craft-mount`
detects upstream drift, prunes removed modules cleanly, and never touches
hand-authored repo-local skills.

## Commands

```sh
craft-mount list                         # list available craft modules
craft-mount add <module...>              # add to .agents/craft.json and sync
craft-mount remove <module...>           # remove and prune managed files
craft-mount sync [repo...]               # re-sync declared modules
craft-mount sync --all-under ~/Developer # sync every repo declaring .agents/craft.json
craft-mount status [repo]                # check mounted state and upstream drift
```
