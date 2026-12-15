---
name: relay
description: "Cross-app only. Read transcripts in other agent apps as needed. Send messages only when the user asks. For sessions in your own app, use its own tools."
---

# Relay

Four agent apps share this Mac: **Claude Code**, **Codex**, **OpenCode**, and **Antigravity**.
Relay crosses from one app to another. It is not how you reach a session in your own app.

## Your own app first

| You are in | To message another session or agent in the same app |
| --- | --- |
| Claude Code | `SendMessage` (find the peer with `ListAgents`) |
| Codex | `send_message_to_thread` in the `codex_app` tools (find the task with `list_threads`); `followup_task` or `send_message` for your own subagents |
| OpenCode | the `subagent` tool, for your own children; OpenCode has no tool that reaches an unrelated session |
| Antigravity | `send_message` with the conversation id as `Recipient` (ids from `ConversationService/ListConversations`); it reaches any Antigravity conversation, not only your subagents |

Never point `jsonl2md send` at a session in your own app.

```sh
J=~/Developer/harness/jsonl2md/jsonl2md.py
```

## Who is here

Check the shared roster across all four apps before concluding an agent is missing:

```sh
python3 $J board
```

Pass `--cwd <path>` when the session lives in another project.

Read the `RUNTIME` and `STATUS` columns. **Each app has its own roster** — a title absent
from one can live in another, and a title can exist in more than one at once. Check `board`
before reporting anything absent.

## Reading a transcript

Search across apps, projects and archives with `jsonl2md search 'topic' --human-only`.
Read around a match with `transcript-index show <id> --around <seq> --no-tools` and follow
references to related sessions. Use an exact title or id for export. If the conversation
is still ambiguous after reading the matches, show the candidates.

| App | List | Full export (prints `.md` path) | Tail to stdout |
| --- | --- | --- | --- |
| Claude Code | `python3 $J list-sessions` | `python3 $J export-session "<title>" --out /tmp` | `python3 $J delta "<title>" --tail 40` |
| Codex | `python3 $J list-codex-sessions` | `python3 $J export-codex-session "<title>" --out /tmp` | `python3 $J export-codex-session "<title>" --tail 40` |
| OpenCode | `python3 $J list-opencode-sessions` | `python3 $J export-opencode-session "<title>" --out /tmp` | `python3 $J export-opencode-session "<title>" --tail 40` |
| Antigravity | `python3 $J list-antigravity-sessions` | `python3 $J export-antigravity-session "<title>" --out /tmp` | `python3 $J export-antigravity-session "<title>" --tail 40` |

OpenCode and Antigravity list and export verbs also accept `--all-projects` when a
conversation lives outside `--cwd`.

Read the emitted Markdown **completely**. If it exceeds one file read, continue in sequential
chunks until EOF. Do not substitute a summary, a tail, or a claimed representative sample when
the user asked for the entire conversation. To carry a long transcript whole rather than only
its end, add `--compact` to any export or `delta` command: the user's own turns come through
intact and each run of consecutive agent turns is cut in the middle, marked with what it
removed.

Every export contains user-authored messages and visible agent prose in order. Reasoning,
thinking blocks, commands, tool calls and outputs, developer/system context, synthetic
updates, and peer delivery envelopes are omitted. In particular, `export-codex-session` is
dialogue-only and omits tool outputs and attachment messages — inspect the thread's raw
rollout JSONL when you need those.

## When to send

**Send only what the user asks you to send.** "Ask iOS what the header chevron was for", "send it
to Readiness", "coordinate with Snap fits", and a yes to your own "May I message Snap fits?" are
asks. Each covers the agent and the exchange it names, not later work.

Everything else the user says about another agent is context: "your peer 'Readiness' is working
on the PCB move", a relay of its transcript, a note on whose files those are. The user is
telling you what else is going on so you can work with them, not handing you a channel, and a
"don't message it" holds for the whole session, whatever you find later. When something you find
matters to another agent — you are about to commit a file it is mid-edit in, you found the bug
it is hunting — tell the user and let them decide whether it goes further. Each agent is in its
own conversation with the user; a message lands there as a turn the user did not write and pulls
that agent off what the user is saying to it.

When a message from another agent asks you something, answer that question through the route it
gives. The answer is the whole exchange: no acknowledgement follows it, and a correction, a status
or a request of your own goes to the user first.

## Sending to a session in another app

```sh
python3 $J send "<exact title or id>" "<message>" --from "<your session title>"
```

What that does today, by the app the target lives in:

| Target app | What `jsonl2md send` does | What to tell the user |
| --- | --- | --- |
| Claude Code | Posts to the open session's inbox, where it arrives marked as coming from another session. It labels itself a bypass-mode sender, and Claude Code holds such a message in any session not running in bypass mode; the desktop app cannot show that approval, so the message expires after about five minutes while `send` reports success. | Delivery is unconfirmed until that session acts on it. |
| OpenCode | Submits through the running service as a turn the user typed, under an `Agent message from …` header. Fails if the service is stopped. | It arrived as their own turn. |
| Codex | Tries the desktop socket (`~/.codex/ipc/ipc.sock`), which has refused every send since 2026-11-27 (`Errno 61`). | It cannot be reached from another app right now. |
| Antigravity | Nothing; relay has no route into Antigravity. | It cannot be reached from another app. |

When a send fails or cannot be made, say so and stop. Do not work around it: never type into
the user's message box in another app, and never repeat an accepted send while waiting for an
answer.

- Exit `0`: accepted by the target app; the agent reading it is not confirmed.
- Exit `1`: nothing was sent (no route, unknown or ambiguous target, or a same-app target).
- Exit `2`: outcome uncertain; inspect the receiver before retrying.

A title that exists in more than one app fails loud rather than guessing; pass
`--kind claude|codex|opencode|antigravity` or a stable id to disambiguate.

No route shares your conversation history. Lead with the fact that changes what the receiver
does, and identify agent-authored messages as coming from the agent.

### If you want an answer back

With `jsonl2md send`, **`--reply-to` is your OWN address, not the target's**. Prefer your stable
id; an exact, unambiguous title also works:

```sh
python3 $J send "<target>" "<message>" --from "<your title>" --reply-to "<your id or title>"
```

If you are an Antigravity conversation, relay cannot deliver a reply to you: omit `--reply-to`
and read the receiver's answer from its transcript after it responds. Continue independent work
while waiting; acceptance is not evidence the receiver has read the message. A reply does not
itself need `--reply-to`.
