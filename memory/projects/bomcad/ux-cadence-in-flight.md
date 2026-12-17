---
name: ux-cadence-in-flight
description: "Bomcad's UX loop: ran December 16 on 13 search-and-result pairs and was wound down that night at Derek's request; the December 15 checkpoint, evidence from independent visits, and the two-lead arrangement that ended with it."
metadata:
  type: project
  model: Codex, gpt-6.3-astra, max effort
---

**Wound down December 16, 2026, 21:55 CST.** One UX loop in Codex worked the 13
search-and-result pairs in `bars/ux/scenarios.json` from that morning; its handoff is the table
at the top of `bars/ux/designs.md`. At 16:55 Derek defined a scenario as "a search term that
we'll put an ad on" and "an expectation that user has, something they want to happen after click
a link after that search term". At 21:17 he wrote: "I would like you to begin to wind down - no
rush - finish what you've started completely." The loop pushed its work, deleted its recurring
restart and reported done at 21:55. It left seven uncommitted files in the checkout (the
estimate's unreviewed-draft handoff under `web/app/src/areas/operations/guest/` and
`areas/books/`). Nothing is running on those 13 pairs; do not restart it unasked. What follows
it is in [[bomcad-living-organism]].

**The December 15 checkpoint.** Derek asked to "capture as much value as possible from what
we have, and just get to a pausing point." Aim and UX loop finished their turns that night with
their builders and readers stopped. The two-lead arrangement under "Standing assignments"
below ended there and has not been restarted.

The teams left [main at 0f8bdc64](https://github.com/derekbreden/bomcad/commit/0f8bdc64d328707b94a6af14fb122f365da383a3).
The browser trial deployed from that revision, 28 commits beyond the 2.4.8 tag. The private
Manager handoff brings together Aim’s 32 walkthroughs, the UX evaluations and a saved,
untested quote deadline experiment. The leads recommend starting with closing the till.
In a simulated glass shop, the count matched but the clerk could only save a browser draft.
Can another clerk reopen the completed day and explain the balance?

On 2026-12-15 Derek asked Codex to take over the UX loop from Claude Code. The standard and the
method live in `AGENTS.md` and `bars/ux/` in `~/Developer/bomcad`.

**Derek's words that set the bar** (Antigravity Manager, 2026-12-14 13:43 CST): "I want: - a high bar
for UX - UX includes the site - UX includes the app - UX includes the site to app discovery and
learning process - UX includes MANY things - everything that goes into the user experience ... if
you're focusing on things that aren't actively making progress on the UX, then that is backwards
from what I am asking for." On releases (2026-12-14): "There's no reason not to release it - we just
keep iterating here - and keep releasing as we go - there are no users of this, there is no upgrade
path to worry about". On the Windows publisher (2026-12-15): "We'll be keeping my name, we need to put
derekbreden.com somewhere on here, making it like a derek bredensteiner production".

**Scope on 2026-12-15.** Derek approved exploring studios as independent reasons to choose
Bomcad, connecting them in one company, and testing different ways of organizing them. His
direction in Codex was "Approved. Proceed. Spawn all the help you need. Give me visuals as you
go and I'll give you feedback as I can, but don't stop to wait for me."

The 2.3.2 version of [Bomcad](https://bomcad.com/) offers BOM, CAD, Books, Work, Inventory, Orders and Quotes.
The [browser sample](https://bomcad.com/try/?studio=work#work/jobs) opens example records without
an account. Its changes are temporary. The CAD sample opens a local model on the visitor's device.
Local use and self-hosting are free. Managed hosting is by invitation at $20 a month per company.
The invitation and follow-up tools run privately. This work did not start live billing, commit to
new infrastructure, buy advertising or contact prospects.

**Studio design.** In the Aim session Derek wrote "I think Tickets might be the word."
and "BOM CAD Books Tickets feels balanced to me - but inventory fits with BOM already for me,
and Orders/Quotes are distinct nouns, but also part of the same noun family, not sure if there
is a better one (Sales?)". In the private local study, one version
puts Stock inside BOM. A second gives Stock its own studio. Each follows a service call through
dispatch, a van reservation, a repair and an invoice. Van reservations are a prototype. Try a person who starts with a count or receipt as well as a dispatcher.
A shortcut from a ticket can obscure whether that person can find stock on their own.

**Standing assignments, 2026-12-15 (ended that night).** Derek wrote "I don't want to manage two sessions."
Aim is his one contact. Aim decides what Bomcad should become and commissions substantial
new capabilities. Give BOM, CAD, Books, Tickets and Sales each the ambition of a standalone
product. Explore why people would discover, choose, return to and pay for each, and what
they can accomplish across studios. Aim challenges the results in the working product,
chooses the next opportunities and brings Derek visual results and decisions from both teams.
Aim remains responsible for releases and delegates build coordination, monitoring,
packaging and verification to builders.

UX loop independently chooses what to investigate and rebuild, directs its own builders
and can challenge Aim's direction. Its work continues through releases. Apply all five UX
checks, bring in fresh readers after improvements, raise the bar when met and repeat.
Keep evidence separate by build and available to both teams.

Both leads give their builders substantial outcomes and discretion to pursue them.
Either team can rethink and build any part of Bomcad in the same checkout on `main`.
Integrate overlapping edits early. Use the working tree, Git history, transcripts and
saved evidence for routine coordination. Interrupt the other lead for a consequential
decision, a conflict or blocker that needs their help, or evidence that changes direction.
Builders handle ordinary edits, tests and commits without routing them through Aim.

**Verification on 2026-12-15.** [2.3.2](https://github.com/derekbreden/bomcad/releases/tag/v2.3.2)
(`c62864d`) is on main, the public site and the stable download links. Versions 2.3.0,
2.3.1 and 2.3.2 all published. Local checks covered the release checksums, desktop update
signatures, Mac signatures and notarization, Windows publisher names and both public Linux
image architectures. The Windows publisher remains Derek Bredensteiner.
The browser checks covered a recurring visit, a change of date, two payments and reopening
the invoice from the job. The signed Apple silicon server passed nine journeys in Mac Chrome
using only its embedded app. A local hosting rehearsal upgraded from 2.2.7, recovered the
sample company on a clean server and returned it to free local use with both sales orders,
22 events and the attachment. Windows installation was not exercised on a Windows machine.
For a release, use `scripts/version.py`, build and commit `web/app/dist`, then tag the commit
that includes it. Look at check annotations for hosted Mac runner cancellations. Retry only
affected jobs after the run finishes. The stable release workflow selects the highest
published version regardless of finish order.

**Local evidence.** Keep reader notes, screenshots, prototypes and release checks in the
private directory below. It survives reboots.

`~/Library/Application Support/Claude/side-session-notes/local_aaaf48d6-e9c9-4bbc-97dc-277489a8b56c/journeys/`

- `b51a0a6/` and `d575339/` hold early reads, including four 2.1.1 reports.
- `reader-tools/README.md` covers the longer reads. Claude Sonnet read as Austin, Jerry, Kelly
  and Shari for `2.1.2-candidate`, `v2.2.1`, `v2.2.2`, `v2.2.3`, `v2.2.5` and `v2.2.6`. The four
  2.2.6 readers would download and called it “usable but rough.” A fresh 2.2.7 Sales reader
  called what she tried “solid.” The split export and print checks are in `v2.2.7/verification/`.
- `studios-2026-12-15/journey-mateo/` (Claude Sonnet via Antigravity) and `journey-nia/`
  (Gemini via Antigravity) hold partial reads of an earlier build. See `notes.jsonl` and
  `reader-folder/`. Mateo found visits out of order and wanted
  to repeat jobs and print drafts. Nia needed a software team example. The quotas ended
  both reads before a verdict.
- `v2.3.2/verification/` and `v2.3.2/release/` hold builder checks. `v2.3.2/study/dispatch/`
  has the interactive comparison and separate five- and six-studio trials.
  `v2.3.2/study/discovery/` has private scenarios and blank field notes. No customer results.
- `v2.3.2/independent-gpt/` contains ten first visits to 2.3.2 and the separate Craft and
  Copy reports. The study used a verified signed Mac server, a fresh company and a fresh
  Chrome session for each simulated reader. Keep the first seven answers in `report.md`
  separate from the capability comparison in `followup.md`. Five readers said “Usable but
  rough,” four “Not ready” and one “Frustrating.” All continued. The UX bar remains open.
  The copy check sampled seven collections, including exports. The craft check considered
  24 screens and documents. `counts.jsonl` covers 44 site and 12 browser sample views at
  five widths in both themes. These checks can miss a quantity clipped inside an input.

**Independent readers.** On 2026-12-15 Derek wrote “Just use same model family for
independent evaluations.” Follow `bars/ux/journey.md` and the study's
`reader-tools/README.md`. Use fresh sessions without inherited history, one per role.
Only give a reader their role, the product and the journey through question seven. Reveal
the capability list after their first answers are saved. Keep builders, other reports and
expected outcomes out of the reader's context. Stage the matching version of the site,
browser sample and app before another read. Keep installer checks separate.

**Follow-up from 2.3.2.** UX loop chooses when to repeat independent journeys. Check the
sample to company transition, customer and visit identity across studios, returns and
credits, duplicate billing, matching and reconciliation, the quantity on a phone,
engineering dates and fit history, and how people interpret a blocked ticket. Use these
observations to guide design and separate verification. Keep the first visits unbriefed.
Windows installation needs an actual Windows device. Existing payroll journals were
preserved. Eight written-fresh measures were off target at the start of the review.

Related: [[blind-codex-readers]], [[bars-for-agent-swarms]], [[archived-transcripts-in-icloud]].
