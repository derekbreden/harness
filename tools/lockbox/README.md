# lockbox

macOS Login Keychain secret store for Derek's cross-harness setup (`~/.local/bin/lockbox`, linked by `install.sh`).

- **Encrypted at rest:** Secrets live inside macOS `login.keychain-db` (encrypted with your Mac login password on top of FileVault full-disk encryption) under service `dev.derekbreden.lockbox:<name>`.
- **Zero leakage:** Secrets are written via `/usr/bin/security -i` (`-X <hex>` over stdin) so they never appear in `argv`, `ps`, shell history, or plaintext manifests. `~/.config/lockbox/index.json` (`chmod 600`) stores only key names, default env var names, 8-char SHA-256 fingerprints, timestamps, and optional mirror paths.
- **No Keychain popups while logged in:** Items are added with `-T /usr/bin/security`, allowing silent reads during an unlocked login session.

## Commands

```sh
# Add or rotate a key (hidden paste prompt — never hits shell history)
lockbox set elevenlabs

# Or read from clipboard and immediately clear clipboard
lockbox set elevenlabs --clip

# Run a command with key(s) injected ONLY into the child process environment
lockbox run -e elevenlabs -- python3 render.py
lockbox run -e render -- render deploys list srv-d7oqj0og4nts7384fgog --output json
lockbox run -e XI_API_KEY=elevenlabs -- ./my-tool

# Inspect registered keys and health (never prints secret values)
lockbox list
lockbox doctor

# Read a raw key value (for shell substitution or tools expecting an env var)
lockbox get elevenlabs
lockbox has elevenlabs

# Migrate an existing plaintext key file safely (verifies round-trip before deleting)
lockbox import render ~/.config/homesodamachine/render-api-key --delete

# Remove a key
lockbox rm old-key
```

## Keychain vs. PEM / Dock-App Mirrors

- **API keys & tokens** (`elevenlabs`, `openai`, `gemini`, `render`, `anthropic`, `tinker`) live canonically in `lockbox`.
- **Dock apps requiring `{file:...}`** (OpenCode Desktop's `opencode.jsonc` reads `~/.config/opencode/tinker_api_key` and `~/.claude/anthropic_api_key` directly when launched from the Dock) register those `chmod 600` paths as `file_mirror` entries; rotating the key via `lockbox set <name>` updates both Login Keychain and the mirror atomically, and `lockbox doctor` verifies SHA-256 parity.
- **PEM / `.p8` signing certificates** (`~/.config/homesodamachine/*.pem`, `apns/*.p8`, `~/.appstoreconnect/private_keys/`) remain `chmod 600` files on FileVault because Apple `xcrun` and Rust PEM loaders open certificate files directly by path.
