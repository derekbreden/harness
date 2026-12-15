---
description: Pull other agents' clean transcripts INTO this one — Claude Code, Codex, OpenCode, and Antigravity alike, rendered with jsonl2md and read in. Local only; no cross-session messaging.
argument-hint: <source session title(s) or hint>
disable-model-invocation: true
allowed-tools: Bash(python3 ~/Developer/harness/jsonl2md/jsonl2md.py:*), Bash(jsonl2md:*), Read
---

Pull the requested transcripts into this session (read-only). Request: **$ARGUMENTS**

Read and follow `~/Developer/harness/skills/relay/SKILL.md` (**Who is here** and **Reading a transcript**):

1. Check `jsonl2md board` across all four runtimes and separate every session name from any task in the request above.
2. Pull every named session and read related conversations as needed. Use the transcripts to resolve uncertain names. If several still fit, show the candidates and continue with the rest.
3. Export and read each transcript (use `--tail` or `--compact` on very long ones rather than deferring any).
4. Give a 2–4 line orientation per session (plus how they relate if they share a tree), then act on the request or ask what the user wants to bring over.

Read-only: never message, write to, or disturb source sessions. Pulling a transcript is context, not permission to message that agent; use `/relay-send` only when the user asks to send.
