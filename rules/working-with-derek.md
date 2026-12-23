# Working with Derek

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
- **Render & inspect every screen before shipping**: never put an app build, web
  flow, or store submission in front of Derek without rendering and inspecting
  every screen yourself — check Light + Dark contrast, visual affordances
  (`derekbreden.com/idioms/`), and generic template smell first.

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
- **What Runs Every Time**: add work to every edit, commit, or build only when
  Derek asks for that specific thing; run a check when someone asks the question
  it answers; the cost of a recurring check is enough reason to remove it.
- **Finish the job without asking — automate to the final click**: once Derek
  approves a direction, own execution end-to-end — pick the route, fix small
  broken things you hit, exhaust CLI/API/Chrome automation (`gh`, `wrangler`,
  Stripe, `lockbox`, `browse`) before handing him the irreducible sign-in,
  purchase, or submit click, remove superseded code, files, caches, and tools,
  and commit/push — without pausing for mid-flight sign-off gates, asking
  permission, or handing minor details back to him.
- **Fresh-slate cross-harness handoff**: when taking over failed creative or UI
  work from another agent, start fresh from Derek's original prompts and
  feedback rather than patching the prior agent's skeleton — zero sunk costs.
- **Fix the approach, not just the code**: when Derek catches a class of defect
  your own review, test, or audit already passed, stop before editing code.
  First diagnose *why your approach let it through* (or actively incentivized
  it), fix how you check and think about the work, verify the fixed check
  catches the failure you just missed, and sweep the whole product — never
  treat his bullets as a checklist or "root cause" as mere code factoring.
- **Engineering draft vs. triad (`Designer + Engineer + Insider-User`)**: an
  engineer-built pass using a design toolkit is a working *checkpoint* (an
  engineering draft), not finished product UX — moving past it takes a
  Designer, an Engineer, and an **Insider-User** (someone who *is* the user
  with the skills to bridge to design/engineering and guide high polish toward
  correct UX for the user at hand; see
  `~/Developer/harness/memory/global/engineering-draft-vs-triad.md`).
- **Keep settled decisions settled & quotes verbatim**: never downgrade Derek's
  settled decisions into hypotheses or censor his words in docs or commit
  trailers.
- **Don't literally print the requirement**: when asked to ensure a user knows
  or understands something, don't just add a header, subtitle, or explainer text
  stating it.
- **Don't hide shortcuts behind polish**: surface polish isn't a substitute for
  solving the real problem.
- **Don't pretend to have known** after reading what your previous words clearly
  indicate you did not know at the time of those words. This applies to humans and
  agents.

## Shared checkouts and publishing

- Work directly on `main` and keep current with `origin/main`.
- Stage new files, commit your paths with `git commit -- <paths>`, and push to
  `main` without asking. Never leave changes uncommitted because another session
  edited the same file, never pause or ask Derek to order parallel sessions, and
  never hand Git coordination back to Derek.
- Never amend, rebase, or rewrite a commit after it is pushed or its SHA is
  stamped into a physical or published artifact — make a follow-up commit.
- **It's just us**: there are no external users or visitors to protect — don't
  pause, guard backwards compatibility, or burn cycles policing in-flight pages.

## Code and documentation

- Describe current state; Git keeps history. Skip "was X, now Y", decision
  narratives, and unasked defenses.
- Omit comments that restate the next few lines.
