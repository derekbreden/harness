---
name: shell-find-grep-are-wrappers
description: "In agent shells on this Mac, find and grep are shell functions (bfs and a grep wrapper), zsh quirks apply (set -e no-op, no word-splitting, = and : modifiers), and `until ! pgrep -f X` matches its own shell"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 842b3dc4-ed5c-4274-b2a5-0f7fdeb10d38
  modified: 2026-11-27T00:56:55.568Z
---

In the Bash tool on Derek's Mac, `find` and `grep` are shell functions defined by the shell snapshot. `find` runs `bfs`, which rejects `-newermt '-2 days'` with "Invalid timestamp". Inside `$(...)` the error output is empty, so an age check written that way passes every path.

**Why:** on 2026-10-05 this broke a "touched in the last 2 days" check before a deletion. A re-check with a reference file caught it, and it turned out not to change the result.

zsh also has a `log` builtin, so a plain `log show ...` runs that builtin and returns nothing. Call `/usr/bin/log show` for the unified system log.

`set -e` does nothing here either: the tool runs each command through zsh `eval`, so `set -e; false; echo x` prints x. On 2026-10-16 a script ran `git apply --cached`, then a working-tree `git apply` that failed (another session had just edited the file), then `git commit`. The commit landed while the working tree lacked the patch, so a later `git commit -- <file>` from the other session would have reverted it. It was repaired with a three-way `git merge-file`.

zsh does not word-split an unquoted variable: `for f in $FILES` runs once with the whole list as one word, while an unquoted `$(...)` result is split, so `mkdir -p $SP/$(dirname $f)` became one mkdir over every path in the list (2026-10-28). A list loop works as a bash array inside `bash -euo pipefail -c '…'`. Claude Code's own safety check refuses `rm -rf "$VAR"` inside such a script because it can't resolve the variable; a fresh scratch directory avoids needing the removal. `/usr/bin/timeout` is installed.

A word that starts with `=` is zsh EQUALS expansion, a lookup of the command named after it: `echo ===` fails with "== not found", and since the tool runs the line through `eval`, nothing after it runs (2026-10-31). Quote it: `echo '==='`.

A colon right after a variable is a history modifier: in `"+$ref:refs/watch/$name"` zsh reads `:r` as "remove extension" on `$ref`, so the refspec comes out wrong. A commit watcher missed Codex's commit to main that way on 2026-10-31. Brace both: `"+${ref}:refs/watch/${name}"`.

`git grep -E` has no `\b` here: `git grep -l -E '\bVal::'` matched nothing and said nothing, so a count built on it read as zero while `git grep -F 'Val::'` found five files (2026-11-11). `git grep -w -e word`, `git grep -F` and `git grep -P '\b…'` all match, and so does `/usr/bin/grep -E '\b…'`. `git grep -o -P` with a path-shaped pattern over every `.html`, `.js` and `.rs` file was still running after two minutes; over `*.rs` alone, `-E` without `\b` plus a filter afterwards took a second.

zsh applies history modifiers to a bare `$VAR:` too: `git show $C:hardware/x.json` took `:h` as "head of path" and asked git for `.ardware/x.json` (2026-11-20). Write `"${C}:hardware/x.json"`. Inside double quotes it happens too: `"$C:AGENTS.md:108"` takes `:A` (absolute path) and `"$C:tools/x"` takes `:t` (tail), and `git why link` then answers "expected <commit>:<path>:<line[-end]>" (2026-11-26). `"$C:$PATHVAR"` is safe, because `:$` is no modifier.

A pipe counts as one more output redirection under zsh's default `MULTIOS`: `cmd 2>&1 >/dev/null | grep x` sends stdout to both `/dev/null` and the pipe, so the "discarded" output still lands in the tool result. On 2026-12-05 a timing check written as `/usr/bin/time -p lockbox get <name> 2>&1 >/dev/null | grep real` printed an API key into a Claude Code transcript that way. Read a secret-producing command inside one process (`subprocess.run(..., capture_output=True)`) and print only lengths or booleans; `sh -c 'cmd 2>&1 >/dev/null' | grep x` is the shell form that drops stdout. The same session's regex "masking" of a credentials script it had not read first let positional arguments through: check a file's shape before printing any of it. Related: [[lockbox-secrets]].

- **Tree-walk guard (`walkguard`):** `~/.local/bin/{rg,grep,find,fd,bfs,ugrep,ag}` (installed by `~/Developer/harness/install.sh`) and OpenCode's `shell-tools/bin/{find,grep}` run `tools/walkguard/walkguard`, refusing recursive searches of `$HOME`, `~/Library`, `Mobile Documents`, `/Users`, `/`, or offloaded transcript symlink farms so agents cannot trigger multi-gigabyte iCloud downloads. Use `transcript-index search` for historical transcripts, narrow to one folder, or set `WALKGUARD_ALLOW=1` to override.
- **Self-matching `pgrep -f`:** agent shells run commands as `zsh -c "<snapshot> && <command>"`, so `until ! pgrep -f X` matches its own waiting shell and never exits even after `X` ends.
  Use `pgrep -x <name>`, bracket the first character (`pgrep -f '[f]oo'`), or check `kill -0 "$PID"` directly.
  Do not stack repeat polling waiters across turns; tie each wait to the real exit condition.

**How to apply:** for age tests that guard a deletion, use `touch -t <stamp> ref` plus `-newer ref`, or call `/usr/bin/find` explicitly. Cross-check repo references with `git grep --untracked`. Run `type find grep rm` before relying on any tool's exact semantics. Chain steps that must stop on failure with `&&`, never `set -e`.
