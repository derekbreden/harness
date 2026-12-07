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

Each mounted directory carries a `.craft-managed` marker holding the digest of
the module it was copied from. That marker is what lets `craft-mount`:

- leave a mount alone when it already matches `harness/craft/<module>/`;
- refuse, before writing anything, to mount over a hand-authored skill or a
  real `.claude/skills/<module>` directory of the same name (`--force` does not
  override this — move or rename the skill);
- report a mounted copy that was edited in place as `modified` and keep those
  edits until `--force` discards them (the fix belongs in `harness/craft/`);
- prune a module that was removed from `.agents/craft.json`.

## Commands

```sh
craft-mount list                         # list available craft modules
craft-mount add <module...>              # add to .agents/craft.json and sync
craft-mount remove <module...>           # remove and prune managed files
craft-mount sync [repo...]               # bring declared modules up to date
craft-mount sync --all-under ~/Developer # sync every repo declaring .agents/craft.json
craft-mount status [repo]                # one state per mount; exits 1 unless all are ok
```

Run `add`, `remove`, `sync`, and `status` from inside the product repository,
or name it (`--repo <dir>` for `add`/`remove`, a positional path otherwise).
`sync` prints `updated:` only for the modules it rewrote, and with several
repositories it reports each failure, carries on, and exits 1 at the end.

| `status` state | Meaning | What clears it |
| --- | --- | --- |
| `ok` | Copy matches the module and the Claude link is in place | — |
| `missing` | Declared but not mounted | `craft-mount sync` |
| `drifted` | `harness/craft/<module>/` changed since the mount | `craft-mount sync`, then commit the repo |
| `modified` | The mounted copy was edited in place | Move the edit into `harness/craft/<module>/`, or `sync --force` |
| `missing-claude-link`, `stale-claude-link` | `.claude/skills/<module>` is absent or points elsewhere | `craft-mount sync` |
| `unmanaged` | A hand-authored skill occupies the module's path | Move or rename it |
| `undeclared` | Mounted but no longer in `.agents/craft.json` | `craft-mount sync` |
| `unknown` | No such module under `harness/craft/` | Fix `.agents/craft.json` |
