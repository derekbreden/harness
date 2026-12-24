# Git Remember and Why

## Recording work (`git remember`)

Git across Derek's repositories is shared, forward-only history (`git remember`
on the write side, `git why` on the read side). Use `git remember`
(`~/.local/bin/git-remember`) to record finished work and its provenance into
shared history (`origin/main`) in one step:

```sh
git remember -m "area: concise subject" \
  --body "Optional explanation." \
  --experience "I was asked to ..., so I ..." \
  --derek "Derek's verbatim words" \
  -- path/a path/b
```

Or pipe a multi-paragraph message on stdin (`git remember -F - --experience ... --derek ... -- path/a`).

- **Path-scoped:** pass the exact paths you changed after `--` so unrelated
  edits or staged files from parallel sessions stay untouched.
- **Provenance automatic:** `git remember` calls `jsonl2md whoami` for `Session:`
  and `Model:` and formats one contiguous trailer block readable by `git why`.
  If the lookup fails, it records the conversation's id and says what is
  missing. The id leads to the rest, so the commit needs no repair.
- **Forward-only:** never amend, rebase, or rewrite a commit after it is on
  `origin/main` or stamped into a published or physical artifact — make a
  follow-up `git remember` instead.
- **Repo checks stay in the repo:** run any check required by a repository's
  own `AGENTS.md` (such as `npm test` in `truce-web`) before `git remember`.
- **Offline:** if `origin` is unreachable, `git remember` keeps the commit locally
  and exits non-zero; run `git remember` with no arguments once back online to sync.

## Commit messages

End every commit message with one contiguous trailer block (`git remember` assembles
this automatically from `jsonl2md whoami` plus `--experience` and `--derek`):

```text
Session: <session title>
Model: <app, model, effort>
Experience: I was asked to <the request as you read it>, so I <what you did>.
Derek: "<his words, exactly as typed>"
Co-Authored-By: <the harness's line, when it adds one>
```

- Run `jsonl2md whoami` for `Session:` (marks unnamed titles `(auto-generated)`)
  and `Model:`. In cloud sessions, add `Claude-Session:` to the block.
- Quote Derek verbatim for each request answered (`...` for cuts; wrap long
  passages onto space-indented lines; repeat `Derek:` per passage). Omit when he
  did not request the commit.
- `Experience:` is one terse first-person line in your own words — never copying
  Derek's — showing how he was read. Name who asked when not Derek, and name the
  defect when fixing an earlier commit.

## Settings, instructions, and memory as commits

- A commit setting a value states what it does and its evidence.
- An instruction or memory commit states: (1) **what happened** (naming app and
  model when agent-triggered), (2) **why** it belongs in this file/scope (or
  what was seen on removal), and (3) **what changes** for future sessions.
- A move carries Derek's original words and records `git why link` when a rewrite
  breaks `git blame`.

## Following a line past a rewrite (`git why`)

Use `git why` (`~/.local/bin/git-why`) instead of `git blame` to trace past
rewrites and cross-repo moves via Agent Trace (`refs/notes/agent-trace`) and
`refs/notes/model`. Record rewrites with `git why link` (`--from-repo` across
repos) or `git why origin`; see `~/Developer/harness/tools/git-why/README.md` or
`git why --help`.
