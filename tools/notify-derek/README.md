# notify-derek

Send actionable alerts from LaunchAgents, background tools, and coding agents
straight to the user's Gmail inbox (Inbox Zero todo workflow) instead of
macOS Notification Center banners.

Uses Python stdlib `smtplib` over TLS (`smtp.gmail.com:465`) authenticated by
a Google App Password stored in the macOS login keychain via `lockbox`
(`gmail-app-password`). Never posts macOS banners.

## Setup

1. Configure your recipient address (stored outside Git in `~/.config/notify-derek/config.json`):
   ```sh
   notify-derek --init you@gmail.com
   ```
2. Create a Google App Password at https://myaccount.google.com/apppasswords and store it in `lockbox`:
   ```sh
   lockbox set gmail-app-password --env GMAIL_APP_PASSWORD
   ```
3. Verify delivery:
   ```sh
   notify-derek --test
   ```

## Usage

```sh
notify-derek \
  --source "Claude Chat Sync" \
  --subject "Sign in to claude.ai in Chrome" \
  --action "Open claude.ai in Chrome and sign in; daily sync will resume automatically." \
  --body "Last successful sync was 2026-12-20." \
  --dedup-key claude-chat-sync:auth \
  --cooldown-hours 24

# Clear a cooldown key once recovered
notify-derek --clear-key claude-chat-sync:auth

# Check status or flush offline outbox
notify-derek --status
notify-derek --flush
```

If the Mac is offline or the keychain secret is not set yet, alerts queue in
`~/.local/state/notify-derek/outbox.jsonl` (deduplicated by `--dedup-key`) and
flush automatically on the next successful send or `--flush`.

Run tests with `python3 tools/notify-derek/test_notify_derek.py`.
