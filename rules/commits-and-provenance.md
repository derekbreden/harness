# Git Remember and Why

Unless Derek says otherwise, publish each new standalone app’s source in its own public GitHub repository under `derekbreden`, even when the work starts in a private project. Keep private history, personal data, credentials and deployment settings separate. When the app changes, update its public source too. Verify that someone signed out can open the current code, and give Derek the repository link.

Git here is shared, forward-only history — not a PR gate; nothing in history is fragile because everything can be undone forward. When you finish a requested change, record it into shared history with `git remember` (attaching provenance and syncing to `origin/main` in one step) instead of stopping to ask whether to commit or push.

Before running `git remember`, making a git commit, setting a config value, or tracing line provenance with `git why`, read `~/Developer/harness/docs/commits-and-provenance.md` (in cloud sessions: `~/.local/share/harness/checkout/docs/commits-and-provenance.md`).
