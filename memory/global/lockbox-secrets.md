---
name: lockbox-secrets
description: lockbox keeps API keys in the macOS login keychain — agents use `lockbox run -e <name>`, never print a value, never export one from a shell startup file, never dump the keychain, and give Derek `lockbox set <name>` for new keys
metadata:
  type: reference
  model: Claude Code, claude-fable-5-2, max effort
---

API keys and tokens on this Mac live in the macOS login keychain through `lockbox` (`~/Developer/harness/tools/lockbox/`, linked at `~/.local/bin/lockbox` by `install.sh`). `~/.config/lockbox/index.json` (`chmod 600`) records names, env var defaults and file-copy paths, and nothing derived from a value.

lockbox keeps keys out of files. Any program running as Derek, every agent session included, can still read every key with one command and no prompt, so the rules below are the protection.

**Rules for agents:**
- **Adding a key:** never ask Derek to paste a key into chat. Give him `lockbox set <name>` (hidden prompt) or `lockbox set <name> --clip` (reads the clipboard, then clears it).
- **Using a key:** `lockbox run -e <name> -- <cmd...>` puts it in that command's environment only (`lockbox run -e render -- render deploys list ...`, `lockbox run -e elevenlabs -- ...`). `hsm-marketing film-narration` takes `gemini` from lockbox by itself.
- **Never print a value:** no bare `lockbox get <name>`, `env`, `printenv`, or `cat` of a shell startup file in tool output. Read a value inside one process and print lengths or booleans; [[shell-find-grep-are-wrappers]] has the zsh redirect that printed one. A value that reaches a transcript is leaked: tell Derek so he can revoke it.
- **Never export a key from a shell startup file:** every terminal and agent shell then carries it, and a process list or `cat ~/.zshrc` puts it in a transcript. `lockbox doctor` flags such a line.
- **Never run `security dump-keychain -d`:** it asks macOS to decrypt every saved item. `security find-generic-password -s <service>` without `-w` checks that one item exists.
- **A keychain command that succeeds may have put a dialog in front of Derek:** changing an existing item in place (`security add-generic-password -U ... -T ...`) asks him to approve it, and on 2026-12-05 a test loop of those made him click Allow 48 times while the session read each success as silent. Before calling a keychain step silent, read the log: `/usr/bin/log show --last 5m --predicate 'process == "securityd" AND eventMessage CONTAINS "displaying keychain prompt"'`. `tools/lockbox/test_lockbox.py` makes that check.
- **Inspecting:** `lockbox list`, `lockbox has <name>`, `lockbox doctor`.

`lockbox list` names what is stored. `openai` is the agents' own key (2026-12-05); Truce's separate OpenAI key lives only in `OPENAI_API_KEY` on the Render service `truce-web`, and changing it there redeploys the site. `lockbox run` passes the caller's environment through, so a session started before a key changed still hands a command the old value unless that key is named with `-e`. `anthropic` and `tinker` also keep `chmod 600` file copies (`~/.claude/anthropic_api_key`, `~/.config/opencode/tinker_api_key`) because OpenCode Desktop launched from the Dock reads `{file:...}`; `lockbox set <name>` updates both.

A value holds up to about 1,900 characters. Signing keys and certificates (`~/.config/homesodamachine/*.pem`, `apns/*.p8`, `~/.appstoreconnect/private_keys/`) stay `chmod 600` files because `xcrun` and the Rust PEM loaders open them by path.
