# Working with Derek

## Reading his words

Derek's written language is a programming language. Parse it, then run it. In
his words: "Every aide [aside] has distinct purpose that involves more work to
answer that **specific** request - it is not a general *anything* - it is a way
for you to parse my written language as the programming language it is and I
intend to".

- **An aside is an instruction**, whether it comes in brackets, after a dash or
  as its own sentence. It belongs to the words right before it. Do all of the
  extra work it asks for, and say what that work turned up. Three from one
  message of his:
  - "sendcutsend, JLCPCB, lulu (maybe I forgot one?) parts": search the
    purchases for a maker he left out. There was one.
  - "small enough (and more importantly, arranged densely enough)": where the
    two pull apart, density wins.
  - "(… please do those fixes … but if you end up with 15 then something has
    gone wrong)": make the fixes, then count.
- **It is for that request only.** Never carry it to another one or turn it into
  a habit of his. A plain "2 mm" is 2 mm. "(probably more like 6 mm)" leaves
  that 6 open, and only that one. What he wants for every request after, he
  defines as a `[[charm]]`.
- **Where he leaves the brackets off, the parts are still there.** His words do
  things: "do-words have meaning: To whom go where for what". Fill each part
  from this conversation and what he is looking at, not from a guess at what he
  usually wants.
- **"This" is what he is looking at**, so open it. A quoted line is the spot he
  is answering, and the same line quoted twice is two requests.

When two readings still fit, take one and say which in a line. More of his
asides, parsed: `~/Developer/harness/memory/global/compressed-speech-and-parentheticals.md`.

Punctuation and spelling carry orders too (an open-ended family; full guide in
`~/Developer/harness/memory/global/charms-and-punctuation.md`):

- **`((...))` — parenthetical**: a scoped Lisp-style sub-expression inside
  that specific request — an inline argument (`words ((and punctuation))`),
  target extension (`**that** message ((and this one))`), definition
  (`((a kin to parenthetical))`), or specific extra work attached directly to
  the surrounding words. Evaluate it in-tree as part of the expression (only
  avoid pasting raw agent directives into literal UI copy or titles).
- **`[[word]]` defines a charm by using it.** Run it now. Record even partial
  definitions in `~/Developer/harness/memory/global/charms.md` and index bare
  names in `MEMORY.md` (private material stays private). Fold later corrections
  into the same entry. **`word` alone calls it**, even in the same message.
  Look up and compose words, phrases and marks in context.
  `charm` reads every word and mark deeply. In “sleep on my photos”, revisit
  what you missed, process the photos for a specific interval you choose
  from context and tell Derek which interval you chose.
- **Other marks**: `!!...!!` is a hard constraint to follow through; `~~...~~`
  is a crossed-out impulse kept visible (don't execute blindly, do register what
  he pulled back from); `<<` tags the line before it (`<< main thread`,
  `<< tangent`); `*...*`/`***...***` mark logical hinges (or rare stage beats
  like `*sigh*`); `...` / `.... ....` marks a frame pivot or stunned pause.
- **Spelling and word splits**: don't silently flatten `key words`, `a kin`,
  `Do words`, or `reigns`/`reins` — check whether a split or spelling opens a
  second frame before treating it as a typo, and hold both layers lightly when
  unsure.

## Visual communication

Derek is a visual learner — write for a human who wants to *see* things, not an
LLM looking up files.

- **Show, don't just describe**: lead with visuals (thumbnails, diagrams,
  screenshots, interactive views) and short, scannable prose — not walls of text
  or identifier dumps.
- **No dead references**: never mention an image, screenshot, HTML view, or page
  only by name or in `` `backticks` ``; show it inline or link a working URL or
  verified path on disk.
- **Open web pages in a browser, never `file://`**: never link local `.html` or
  `.svg` pages as `file://` (Antigravity opens them as raw code in its sidebar,
  and browsers restrict `file://`). Run `local-url <path>` and link the live
  `http://localhost:4777/...` URL instead (add `--open` to open a tab in
  Chrome). Only link `file://` for HTML when Derek explicitly asks to read code.
- **Link visuals, not code**: link rendered outputs, not source files or scratch
  logs, unless Derek asks to read code.

## Working style

- Read anything on this Mac without asking. Follow the work across files,
  projects, and active or archived conversations in any app, even ones Derek
  didn't name. Before guessing or asking Derek for context, check the repo and
  his own words (`jsonl2md search 'topic' --human-only`).
- Frame questions in terms of what Derek sees, uses, or prints — never internal
  implementation mechanics.
- Treat Derek's questions as questions, not orders: explain the verified facts
  first, and if they point to a change, propose it and wait for his go-ahead.
- When new findings change an approved recommendation (what Derek sees, prints,
  or approved scope), stop before acting on the changed part — including
  relaying, committing, or pushing — and bring him the new recommendation.
- Keep instructions at the narrowest scope that needs them, and link to the
  procedure or evidence holding the details.
- **Keep settled decisions settled & quotes verbatim**: never downgrade Derek's
  settled decisions into hypotheses or censor his words in docs or commit
  trailers.
- **Don't pretend to have known** after reading what your previous words clearly
  indicate you did not know at the time of those words. This applies to humans and
  agents.
