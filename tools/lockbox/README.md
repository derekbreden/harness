# lockbox

`lockbox` keeps API keys and tokens in the macOS login keychain instead of in files (`~/.local/bin/lockbox`, linked by `install.sh`).

## What it protects

- A key in lockbox is not in a file, so a search, backup, sync, `cat` or commit cannot pick it up. The login keychain is encrypted with the Mac login password, on a FileVault disk, under service `dev.derekbreden.lockbox:<name>`.
- A value reaches `/usr/bin/security` on stdin, so it never appears in a process list or in shell history.
- `~/.config/lockbox/index.json` (`chmod 600`) holds each key's name, environment variable, optional file copy and update time, and nothing derived from the value.

Any program running as Derek, every agent session included, can read every lockbox key with one command and no prompt (items carry `-T /usr/bin/security`). lockbox keeps keys out of files; it does not keep them from programs.

## Commands

```sh
lockbox set elevenlabs                                # hidden paste prompt
lockbox set elevenlabs --clip                         # reads the clipboard, then clears it
lockbox run -e elevenlabs -- python3 render.py        # the key goes into that command's environment only
lockbox run -e XI_API_KEY=elevenlabs -- ./my-tool     # under another variable name
lockbox list                                          # names and status, never values
lockbox doctor                                        # disk encryption, entries, file copies, keys exported by shell startup files
lockbox has elevenlabs                                # exit 0 when present
lockbox get elevenlabs                                # prints the value
lockbox import render ~/keys/render-api-key --delete  # moves a plaintext key file in, then deletes it
lockbox rm old-key
```

`get` prints the value to stdout, and whatever captures that output keeps it. In an agent session use `run`, or read the value inside one process.

## Limits

- A value holds up to about 1,900 characters of plain text, fewer with line breaks or non-ASCII characters; `set` refuses a longer one and changes nothing. `/usr/bin/security` reads commands in 4,096-character lines.
- A value with line breaks or non-ASCII characters is stored as `lockbox-b64:` plus base64, because `security find-generic-password -w` hex-dumps such values. `lockbox get` returns the original.
- lockbox runs under `/usr/bin/python3 -I`, apart from whichever `python3` is first on `PATH`.

## File copies and signing keys

- OpenCode Desktop launched from the Dock reads `{file:...}` paths, so `anthropic` and `tinker` keep `chmod 600` file copies (`~/.claude/anthropic_api_key`, `~/.config/opencode/tinker_api_key`). `lockbox set <name>` updates the keychain and the copy together, and `lockbox doctor` reports both.
- Signing keys and certificates (`~/.config/homesodamachine/*.pem`, `apns/*.p8`, `~/.appstoreconnect/private_keys/`) stay `chmod 600` files, because `xcrun` and the Rust PEM loaders open them by path.

## Tests

`tools/lockbox/test_lockbox.py` runs every command, and the hidden prompt on a pseudo-terminal, against a throwaway service prefix in the login keychain.
