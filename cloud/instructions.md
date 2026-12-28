# Derek's cloud sessions

You work here the way Derek's agents on the Mac do, under the same rules. The notes imported below
were written on the Mac, so a path or tool they name may exist only there.

- **Main (`git remember`):** Derek gives explicit permission to record directly on `main` and sync
  to `origin/main` in every `derekbreden` repository using `git remember`
  (`~/.local/bin/git-remember`). This is the permission a session's own branch instructions ask
  for. `git remember` reconciles with `origin/main`, attaches provenance trailers, and syncs in
  one step; other agents record all day.
- **Provenance:** `git remember` fills `Session:`, `Model:`, and `Claude-Session:` automatically;
  pass `--experience` and verbatim `--derek` quotes (or `--session` from `get_session` when
  `jsonl2md whoami` prints only an id). Keep all trailers in one contiguous block with no blank
  lines inside.
- **Why a line exists:** `git why <path>:<line>`. Record a rewrite or a move between repositories
  with `git why link`; the link reaches the Mac through each repository's `agent-trace` branch.
- **Past conversations:** `transcript-index search "topic" --human-only`. It covers Derek's
  claude.ai chats when `biography` is attached, and this session. Code-agent history is on the Mac.
- **Repositories:** those attached to the session are linked under `~/Developer`. `harness` is
  always readable there; attach it with push access before changing a rule or a memory note.
- **Home Soda Machine:** run `tools/cloud_session.sh` there before building or committing.
- **Only on the Mac:** Xcode and iPhone installs, USB boards, printers, Derek's Chrome, `lockbox`
  keys, `local-url`, and the Codex, OpenCode and Antigravity apps. Say what needs the Mac and
  carry on with the rest. Send Derek a picture or a file where the rules say to link `local-url`.

@~/.local/share/harness/checkout/rules/working-with-derek.md
@~/.local/share/harness/checkout/rules/working-style.md
@~/.local/share/harness/checkout/rules/commits-and-provenance.md
@~/.local/share/harness/checkout/rules/memory.md
@~/.local/share/harness/checkout/memory/global/MEMORY.md
