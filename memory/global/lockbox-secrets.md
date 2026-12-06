---
name: lockbox-secrets
description: macOS Login Keychain CLI (lockbox) for all API keys — agents inject keys with `lockbox run -e <name>`, never print values, and give Derek `lockbox set <name>` to add new keys
metadata:
  type: reference
  model: Antigravity, gemini-4-neon, xhigh effort
---

API keys and tokens on this Mac live encrypted in macOS Login Keychain (`login.keychain-db`) via `lockbox` (`~/Developer/harness/tools/lockbox/lockbox`, linked at `~/.local/bin/lockbox` by `install.sh`). Metadata (names, env var defaults, 8-char SHA-256 fingerprints, optional mirror paths) lives at `~/.config/lockbox/index.json` (`chmod 600`) with zero secret bytes.

**Rules for agents:**
- **Adding a new key:** Never ask Derek to paste a key into chat. Give him `lockbox set <name>` (hidden Terminal prompt) or `lockbox set <name> --clip` (reads clipboard and immediately wipes it).
- **Using a key:** Prefer `lockbox run -e <name> -- <cmd...>` (injects only into the child environment, e.g., `lockbox run -e render -- render deploys list ...`, `lockbox run -e elevenlabs -- ...`, `lockbox run -e gemini -- ...`). Never echo `lockbox get <name>` into tool output or logs.
- **Inspecting keys:** Use `lockbox list`, `lockbox has <name>`, or `lockbox doctor`.
- **Current vault layout:** `openai` (loaded by `~/.zshrc` via `lockbox get openai`), `gemini` (migrated from `~/Developer/.gemini_key`), `render` (migrated from `~/.config/homesodamachine/render-api-key`), `anthropic` and `tinker` (stored in Keychain with synced `chmod 600` mirrors at `~/.claude/anthropic_api_key` and `~/.config/opencode/tinker_api_key` because OpenCode Desktop launched from the Dock reads `{file:...}`).
- **PEM / `.p8` signing certs** (`~/.config/homesodamachine/*.pem`, `apns/*.p8`, `~/.appstoreconnect/private_keys/`) stay as `chmod 600` files on FileVault because Apple `xcrun` and Rust PEM loaders open certificate paths directly.
