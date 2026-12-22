---
name: bomcad-living-organism
description: What Derek means by Bomcad's "living breathing software organism", what a real person's feedback is for, which framings he wants worked from, and which he leaves for last
metadata:
  type: project
  model: Claude Code, claude-fable-5-2, max effort
---

Derek's definitions, typed 2026-12-16 after an agent (Claude Code, Fable 5.2) drew the
"organism" as an inventory of Bomcad's built parts and called the in-product approval queue
his "enhanced human". He rejected both: "None of this is the organism I described."

**The organism is a loop between many users and few builders.** His words: software that
meets a broad group's needs has been "the result of ~100 humans trying to do something and
~1 humans building something to help them", and "there is a feedback loop between "user
trying to meet their need" and "builder helping them do so" - and it is that feedback loop
that I am interested in simulating." "Each user is blissfully unaware of the needs of other
users"; "the builder is necessarily considering *all* the needs - building things in a way
that makes all their users happy ... by finding that better solution that meets everyone's
needs." The simulated version is "synthetic evaluators and synthetic builders in a loop."

**A real person's feedback is multiplied, never approved.** "there is no "human approval"
here - there is human feedback, and that is what we force multiply", in three ways:

- "over delivering to the human personally on the needs of theirs we hear about";
- "over delivering on the larger platform shifts, addressing the underlying structural
  concerns their specific complaint/need was a manifestation of";
- "re-molding and refining those synthetic evaluators in the image of the needs we hear
  about".

How the feedback arrives "doesn't matter": he expects to paste each morsel to every agent
himself. Pointing the whole token supply at one real person's words is "just obviously what
will happen", so it is never an option to weigh against others.

**Framings he wants worked from (2026-12-16, 20:50).** "A shelf of no-sign-up tools" ("high on my
list of things I'd like to keep working from") and "SAP for the small" ("great. It's on my
list for what we continue to work on"). He asked: "Can we build from both directions on
these and have them meet in a structurally sound way in the middle?" "Beside the tool they
keep" is "at least" an option. These are a dated sample of his list, which he has not shown
in full.

**The middle he wants met at (to Codex, 2026-12-16 22:03).** Between "one ordinary job" and
"sustained periods" he sees "a large gap", and that gap "is "the middle" I want to meet at".
Growing up from the stranger's side: "(A) we find some follow up task needed with that ordinary
job" and "(B) we find some slightly less ordinary job". His one example of (B), "NOT to be taken
as the only example": "generating same/similar quotes from a spreadsheet, which they don't know
means importing customers, but we make seamless so it is just "spreadsheet to quotes" like they
wanted from their perspective ... where data is prepped and ready for a follow up task like
"something else with those same customers"". Growing down: "some need that more complicated
business may have that is not over sustained periods". Simulating an established business over
sustained periods "is on the horizon, but not the immediate plans".

**Each person on their own merits (22:07).** When Codex got excited about two businesses linked
through one quote: "I'd like to focus more on the value we can offer to each independently than
on the combined value - it really is the wrong priority". "Be excited about providing so much
value so well for one person for one ordinary thing that they actually complete the entire
experience happy with everything that happened."

**His picks among ways the two ends could meet (22:30, to Claude Code).**

- "One order, end to end" (a free company holding one real order from quote to invoice):
  "love it! Let's keep this top of the list of things I want us to be working on".
- "Through the customer's hands" (a document the customer answers with no account): "I think I
  like this one a lot too".
- Keeping work on the device, in a file, at a link: these are one expectation, not options.
  "customers will have an expectation of flexibility here from us, that such things are just
  available and just work - a QR code available when it may be useful, links that just work for
  others as you'd expect, files available to save and to load and saved where I expect when
  installed".
- Agents migrating a company's records for them: "I'm not interested".

**His go-ahead (2026-12-16, about 23:00, to Claude Code).** He picked these to build:
- of the five-ability grid: "Please fill in the grid, as much as makes sense, and give me an
  updated grid";
- of "One order, end to end" and "The paper carries it": "Please build it";
- of "The job brings their records in": "Please build it, and tell me more things like it you
  could build".
Of the shelf and of "SAP for the small" he asked to be shown what exists: "the distinct tool
workflows we have begun to massage", and "the distinct arenas we have that I (will) need for
soda machine". Then: "These visuals have been great, please continue to tell-show me in that
manner", and "Please do all of this, manage all of this, spawn all the help you need."

**How he wants pieces shown (2026-12-17, about 00:00).** Shown the shelf as cards with personas,
reader visits and commit counts, he wrote: "I don't need the names or the visits/commits, but I
do need to know how it connects to the larger application, the arenas they connect to."

**Built, 2026-12-17 02:30.** Claude Code (Opus 5.5) merged all of it to `main` and tagged
v2.4.32:
- every no-account tool on the keep layer (`web/app/src/kept/`), with one receiver in a
  workspace;
- the estimate PDF that carries its record, and one table reader with labels;
- the 24-quotes job, and the order from quote to paid.
A fresh reader holding a customer spreadsheet wanted "a way to open my phone tomorrow and see
everyone still waiting for a price" instead. The Codex chat "The middle" went on to release
2.4.33 to 2.4.35 on December 17, the last before 12:10.

**One chain per job, 2026-12-17 23:00.** He chose the card "Make Bomcad's two sales chains one"
("Do this task here") and said "Go". Claude Code (Opus 5.5) released v2.4.36:
- an estimate is a sales quote written with one editor, Money In's included;
- service work goes from it to an invoice, and goods go through Create order;
- purchase orders, receipts, builds (work orders with one serial per unit) and shipments each
  have one writer, and Books reads what they post.
A fresh reader, an electrician returning with his estimate PDF, set up a company and billed it
unaided. The visit harness blocks file selection inside the desktop preview, so no reader has
yet brought their own file into a company.

**Returns, purchase orders and the vault, 2026-12-18 02:15.** He chose the three follow-up
cards ("Do this task here") and said "Spawn all the help you need." and "Continue until
completion." Claude Code (Opus 5.5) released v2.4.37:
- a return is one chain: Sales authorizes and receives it, and Books restocks and credits it;
  Money In's counter returns show on the same customer;
- every place that buys opens Purchasing's one drawer, a BOM short parts opens one order per
  usual supplier, and procurement is the only writer of purchase orders, agent proposals
  included;
- a company's books live only in its workspace, and the standalone vault is gone.
Two fresh readers never reached the changed screens. Austin came back with his buy list and
searched "turn BOM CSV into draft purchase orders by supplier check open POs", which the BOM
now does inside a company, but nothing on the site or in his buy list led there, so he stayed
with SAP. Jo, with a gift return, looked for Square's own store-credit help. Still doubled:
engineering corrections that make a new quote instead of a revision, purchase orders listed
again in Master Data, and the iOS app's Books still saying vault.

**Releases `v2.4.38`–`v2.4.44`, shared studio, 6th `Shop` studio, and verified `erp-kernel`
(2026-12-18–19).**
- **`v2.4.38`–`v2.4.44` (`b5413a63`–`3d7d9f4d`):** STEP part measurement, stock reservation
  protection, seller quote validity, check register/voids, receipt charges and FIFO inventory
  layers, vendor bills/credits/partial payments, and intercompany offsets.
- **Shared studio, high-demand front doors, and 6th `Shop` studio (`cc13dd0a`–`28a42967`,
  Antigravity `Expand`):** registered Bomcad in the shared studio (`~/Developer/browser-tools/studio`),
  unblocked desktop file selection in the visit harness (`bars/ux/visit/room.mjs`), added
  no-account high-demand front doors (local STEP-to-STL export, standalone OEE shift
  calculator, standalone batch-traveler workflow), and added the 6th **Shop** studio
  (discrete MES operation flow, APS overlap scheduling, downtime/scrap OEE, external-ERP
  outbox, and modular `operations/shop/` UI). Blind first-visit reads on those new doors,
  the desktop file-into-company crossing, and the `Shop` studio are still pending.
- **Consolidated verified ERP kernel (`4dbc0175`, Antigravity `Proof`):** moved invariant
  accounting, inventory/FIFO, deposit, and shop-floor laws into one zero-dependency crate
  `crates/erp-kernel` (`#![forbid(unsafe_code)]`, private-field proof-carrying types, 191
  Verus VCs verified under `--no-cheating` in CI via `scripts/verify_kernel.py`), deleted
  scattered `#[cfg(verus_only)]` code from outer crates, and wired store-level journal
  balance enforcement across `InMemoryEventStore`, `JsonlSqliteStore`, and `TenantDb`.

**What he leaves for last.** Anything that only makes sense once a company's records are in
Bomcad (a manager's view of a whole company, a preparer serving twenty clients, cross-feature
connections): "no one - absolutely no one - is going to believe you that you can actually
offer that until they see it with *their data*", and for even a small business that move is
"significant effort and time to even begin to estimate". He has seen agents "get really
excited" by something "new and novel from the combination of our features"; that is "what
keeps someone sticky". "the product we are even potentially selling is not anything novel or
new"; people experience its connections as "wow this product just works really well - they
don't notice the jobs they don't have to do".

**Why:** the agent's misreadings each turned his loop into something already built, which
let it report progress where he sees none.

**How to apply:**

- Judge a Bomcad loop by whether its builder hears many users' needs and answers them with
  one better structure, and by whether the same users come back to it. A reader who visits
  once and a patch that serves one search are not that loop.
- Offer entrances a stranger can believe with nothing of theirs in the product. Say plainly
  when an idea depends on their records already being there.
- Never present an approval step, a review queue or a dashboard as what a real person gains.
- When he names framings he likes, bring more of that kind and the ways they could join.
  See [[software-philosophy]], [[open-ended-asks]] and [[ux-cadence-in-flight]].
- When showing tools, doors or jobs, show which arenas of the larger application each one's
  work lands in, and whether it gets there today. Leave out persona names, visit counts and
  commit counts unless he asks.
