---
name: relay
description: Read another agent's transcript or send a message across Claude Code, Codex, OpenCode, and Antigravity. Use when the user asks to relay, read a full session, see only what they and the agent said, or message/coordinate with another agent. Named/relayed agents are context, not recipients. Not for a quick status snapshot of your own work.
---

# Relay

Four runtimes share this machine: **Claude Code**, **Codex**, **OpenCode**, and
**Antigravity**. Use a native same-runtime tool when your own harness exposes one for the
target; use `jsonl2md` for the unified roster, clean transcript exports across all four
runtimes, and live cross-runtime delivery.

```sh
J=~/Developer/harness/jsonl2md/jsonl2md.py
```

## Who is here

Check the shared roster across all four runtimes before concluding an agent is missing:

```sh
python3 $J board
```

Pass `--cwd <path>` when the session lives in another project.

Read the `RUNTIME` and `STATUS` columns. **Each runtime has its own roster** — a title absent
from one runtime can live in another, and a title can exist in more than one runtime at once.
Check `board` before reporting anything absent.

## Reading a transcript

Match an **exact** title (or a session/task/conversation id). If a title is absent or
ambiguous, show the candidates instead of guessing.

| Runtime | List | Full export (prints `.md` path) | Tail to stdout |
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

## Sending a message into another agent

Choose the first available route that reaches the resolved target:

- **A subagent inside your own session:** use your harness's native subagent messaging tool
  (`send_message`, `SendMessage`, `collaboration.send_message`). Those channels only address
  subagents in your own tree, not separate top-level conversations.
- **Claude caller → Claude target:** use `SendMessage` with the peer name shown by `board`.
- **Codex caller → Codex task:** resolve `threadId` and `hostId` with
  `mcp__codex_app__list_threads` and send via `mcp__codex_app__send_message_to_thread`
  (omitting model and thinking overrides, and identifying yourself in the prompt).
- **Cross-runtime delivery, OpenCode targets, or when a native tool is unavailable:** use
  `jsonl2md send`:

```sh
python3 $J send "<exact title or id>" "<message>" --from "<your session title>"
```

How `jsonl2md send` delivers by target runtime:

| Target runtime | Transport | Behavior |
| --- | --- | --- |
| Claude Code (local) | Authenticated peer socket (`~/.claude/sessions/<pid>.json`) | Enqueues input and wakes an idle session; target must be open |
| Codex | Desktop IPC router (`~/.codex/ipc/ipc.sock`) | Steers an active task or starts an idle turn |
| OpenCode | Running background service (`opencode-cli api session.prompt`) | Steers an active turn or wakes an idle session; fails if service is stopped |
| Antigravity | Read-only (no live send API) | Fails cleanly without queuing; read transcripts with `export-antigravity-session` |

Same-runtime Claude→Claude and Codex→Codex calls redirect to the native tool without sending;
pass `--force-relay` when that native tool is unavailable in your tool list. A failed live send
never queues for later delivery. Exit status 2 means delivery is uncertain: inspect the receiver
before retrying. Never repeat an accepted send while waiting for an answer. If a Codex send fails
with `Errno 61` (stale `~/.codex/ipc/ipc.sock` while Codex Desktop isn't listening), reopen the
thread or tell the user rather than retrying blindly.

A title that exists in more than one runtime fails loud rather than guessing; pass
`--kind claude|codex|opencode|antigravity` or a stable id to disambiguate.

No route shares your conversation history. Lead with the fact that changes what the receiver
does, and identify agent-authored messages as coming from the agent.

### If you want an answer back

With `jsonl2md send`, **`--reply-to` is your OWN address, not the target's**. Prefer your stable
id; an exact, unambiguous title also works:

```sh
python3 $J send "<target>" "<message>" --from "<your title>" --reply-to "<your id or title>"
```

If you are an Antigravity conversation (which cannot receive live `send` replies yet), omit
`--reply-to` or read the receiver's reply back from its transcript after it responds. Continue
independent work while waiting; acceptance is not evidence the receiver has read the message. A
reply does not itself need `--reply-to`.
