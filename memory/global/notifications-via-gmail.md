---
name: notifications-via-gmail
description: "Send actionable human-required alerts to Derek's Gmail inbox via `notify-derek` (Inbox Zero todo workflow), never macOS Notification Center banners"
metadata:
  type: feedback
  model: Antigravity, gemini-4-neon, xhigh effort
---

Derek practices **Inbox Zero** in Gmail and uses his inbox as a real to-do list. macOS Notification Center banners on this Mac are noisy and ephemeral, so things that genuinely require Derek's action should be emailed to him — never sent via `osascript display notification`.

Use `~/.local/bin/notify-derek` (`~/Developer/harness/tools/notify-derek/`), which sends plain-text email over Gmail SMTP (`smtp.gmail.com:465`) using the `gmail-app-password` secret in `lockbox` and the recipient configured locally in `~/.config/notify-derek/config.json`:

```sh
notify-derek \
  --source "<Tool or Agent>" \
  --subject "<short actionable title>" \
  --action "<one-line statement of what needs Derek's action>" \
  --body "<concise context>" \
  --dedup-key "<stable-key>" \
  --cooldown-hours 24
```

- Only email Derek for items that **actually belong to him to act on** (sign-in, purchase, physical intervention, unresolved critical disk pressure) — never routine progress or completions.
- Always pass `--dedup-key` + `--cooldown-hours` from recurring jobs (`disk-watch`, `claude-chat-sync`, etc.) so his inbox stays clean.
- Check readiness with `notify-derek --status` and verify delivery with `notify-derek --test`.

Related: [[lockbox-secrets]], [[disk-on-this-mac]].
