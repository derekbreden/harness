---
description: Cross-app only. Deliver a message to a session in a different agent app (Codex, OpenCode, Antigravity) when the user asks you to send it; for Claude sessions and subagents use SendMessage. An agent the user only names, describes or relays is context, not a recipient.
argument-hint: <target session or task title> — <message to deliver>
allowed-tools: Bash(python3 ~/Developer/harness/jsonl2md/jsonl2md.py:*), Bash(jsonl2md:*)
---

Deliver a message to a session in another agent app. Request: **$ARGUMENTS**

**Send only what the user explicitly asks you to send.** An agent the user merely names, describes, or relays is context, not a recipient, and each ask covers only the agent and exchange it names.

Read and follow `~/Developer/harness/skills/relay/SKILL.md` (**Your own app first**, **Who is here**, **When to send**, and **Sending to a session in another app**):

1. Resolve the exact target via `jsonl2md board`; ask rather than guessing if missing or ambiguous.
2. A Claude session or subagent gets `SendMessage`, never the relay. For a session in another app use `jsonl2md send` (passing `--reply-to` with your own id or title only when an answer is needed).
3. Lead with the actionable fact, identify yourself, and report the actual delivery outcome, including when the target cannot be reached (never repeat an accepted send, never type into the user's message box in another app, and inspect before retrying on exit status 2).
