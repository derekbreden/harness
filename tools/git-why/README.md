# git-why

Follows a line's history past commits where `git blame` stops (rewrites, language
ports, extracted rules, cross-repo promotions) using
[Agent Trace](https://agent-trace.dev) JSON records stored in
`refs/notes/agent-trace`, and annotates each hop with the app, model (`Model:`
trailer or `refs/notes/model` note), `Experience:`, and `Derek:` quotes.

## Usage

```sh
git why path/to/file.rs '/^const EXAMPLE/'
git why PATH:LINE
git why PATH LINE --rev REV --json
git why link COMMIT:PATH:LINE[-END] FROM-COMMIT:FROM-PATH:LINE[-END] [--from-repo PATH] [--note TEXT] [--no-push]
git why link COMMIT:PATH:LINE[-END] https://github.com/OWNER/REPO/blob/SHA/PATH#LSTART[-LEND] [--note TEXT] [--no-push]
git why origin COMMIT:PATH:LINE[-END] --note TEXT [--no-push]
```

## Where links are kept

Links live in `refs/notes/agent-trace`. A Claude cloud session can push only branches, so every
link is also pushed to an ordinary `agent-trace` branch holding the same notes commits. Each trace
merges both copies from origin first, and works from the local ones when offline. Leave the
branch in place: it is the copy every machine can write.

A trace in a shallow clone downloads the rest of the history first. Without it, blame credits
every older line to the oldest commit present.

## Cross-repo tracing

`derived_from` links store GitHub blob permalinks. When a link points to another
GitHub repository, `git why` looks for a local checkout whose `origin` matches
`<owner>/<repo>` (case-insensitively) in:

1. colon-separated paths in `GIT_WHY_REPOS` (each checked as a checkout path and
   as a parent directory containing `<repo>`),
2. `<parent-of-current-repo>/<repo>`,
3. `~/Developer/<repo>`.

When a local checkout is found, `git why` fetches its notes and continues
tracing in that repository. When no local checkout exists, `git why` stops on
the last hop, prints `derived from <url>`, and includes the target `repo`,
`url`, and `"unresolved": true` in `--json` output.

`git why link` validates cross-repo targets against `--from-repo PATH` (building
the permalink from that repo's `origin`), or accepts a full GitHub permalink URL
directly (validating commit/path/line whenever the target repo resolves locally,
and otherwise recording the URL as given).

## Build and install

`~/Developer/harness/install.sh` builds and installs `git-why` to
`~/.local/bin/git-why`. To build directly:

```sh
cargo build --release --manifest-path ~/Developer/harness/tools/git-why/Cargo.toml
cp ~/Developer/harness/tools/git-why/target/release/git-why ~/.local/bin/git-why
```
