# Commits and Provenance

## Commit messages

End every commit message with one contiguous trailer block:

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
