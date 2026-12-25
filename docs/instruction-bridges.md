# Bridges between instructions

Derek, 2026-12-24:

> "Instruction bridge builders need instruction engineers to model the gap being
> closed so that we can refine and validate that model."

> "Please fix the bridge ((with the engineering help you need)) that caused you to
> miss my use of opens without closes"

A bridge carries his words to what an agent does: the rules, the notes they point
to, the tools, and what one chat leaves for the next. The builder is the agent who
changes the words. The engineer is a sub agent who is told the miss, and not what the
builder thinks caused it. (These steps come from the one walked below. They are an
agent's, not his.)

**The engineer models the gap**

1. Take his message exactly as he sent it, and the line he quoted back.
2. Walk from one to the other. At each place quote what the agent had in front of it
   about this, or write "nothing". Use that chat's own record of what it was handed.
   The files have changed since.
3. Look for where it was already known and went no further: another chat, another
   file, or one direction only, such as how to write a thing and not that he
   writes it.
4. Say which one change would have changed what he got, and which would not.
5. For each, say in numbers what fresh readers will do before and after, so that it
   can turn out wrong. Say what only Derek can say.

**The builder closes it**

6. Try the words on a copy of the book. Take each sentence out in turn, and keep the
   ones whose loss brings the miss back.
7. Validate before and after, on his message and on new ones no reader has seen. Add
   some where the new words must do nothing. Where the numbers come out wrong,
   refine the model first and the words after.
8. Correct everything that already teaches the miss. Then make it live.

**When he had to say more**

Start with the short request. Read past the match to his next words. A
search for the phrase can miss the correction precisely because he said
it differently. `transcript-index show <session> --human-only` skips the
work between his turns. Replace `--human-only` with `--no-tools` to see
the reply too. If the chat ended there, look for the next attempt in
other chats around that time.

Lay the two requests side by side. Take out just what he added. Which
word or mark was supposed to carry it? What really was new? Preserve the
difference. An ordinary aside can explain an old word without becoming
a standing order.

Give the next reader the short request with the context available the
first time. Withhold the second attempt. Check the work that would change,
such as which places the reader opens. Try a new request, then move the
same word to where it ought to do something else. A typed transcript
tests the words that reached us. It cannot test what his voice carried.

**A fresh reader can reach the book and nothing else.** One that can open his
transcripts may find the answer there. In a new folder put a copy of this repository
as `harness/`, point the paths inside it at the copy, and add a `CLAUDE.md` with the
imports of `claude/CLAUDE.md`, read from the copy. From that folder:

```sh
claude -p --setting-sources project --permission-mode manual --strict-mcp-config \
  --no-session-persistence --tools "Read,Grep,Glob" < message.txt
```

With `--tools ""` it has only what every agent is handed on arrival.

Once the words are live, a Codex reader that has them and leaves no chat in his list:

```sh
/Applications/Codex.app/Contents/Resources/codex-cli/bin/codex exec --ephemeral \
  --ignore-user-config --sandbox read-only --skip-git-repo-check -m <his model> \
  -c approval_policy=never -C <an empty folder> - < message.txt
```

**One that was walked** · 2026-12-24, his second quote above. The rules told every
agent to leave a `(` open when it writes to him. Nothing said that he does it when he
writes to us. Seven chats had seen a checker call his open bracket an error, and none
fixed it. The agent that missed it had never run the checker, so mending the checker
alone would not have helped him. What closed it, with the numbers, is under "A bare
`(`" in `memory/global/charms-and-punctuation.md`.
