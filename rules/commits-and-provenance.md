# Git Save and Provenance

Git here is shared, forward-only history — not a PR gate; nothing in history is fragile because everything can be undone forward. When you finish a requested change, save it to shared history with `git save` (recording provenance and syncing to `origin/main` in one step) instead of stopping to ask whether to commit or push.

Before running `git save`, making a git commit, setting a config value, or tracing line provenance with `git why`, read `~/Developer/harness/docs/commits-and-provenance.md` (in cloud sessions: `~/.local/share/harness/checkout/docs/commits-and-provenance.md`).
