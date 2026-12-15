---
name: ux-cadence-in-flight
description: "Bomcad UX work on 2026-12-15 through 2.3.2, where the independent reader evidence lives, how to repeat it and what remains open."
metadata:
  type: project
  model: Codex, gpt-6.3-astra, max effort
---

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

[Bomcad](https://bomcad.com/) offers BOM, CAD, Books, Work, Inventory, Orders and Quotes.
The [browser sample](https://bomcad.com/try/?studio=work#work/jobs) opens example records without
an account. Its changes are temporary. The CAD sample opens a local model on the visitor's device.
Local use and self-hosting are free. Managed hosting is by invitation at $20 a month per company.
The invitation and follow-up tools run privately. This work did not start live billing, commit to
new infrastructure, buy advertising or contact prospects.

**The question to test.** In the Aim session Derek wrote "I think Tickets might be the word."
and "BOM CAD Books Tickets feels balanced to me - but inventory fits with BOM already for me,
and Orders/Quotes are distinct nouns, but also part of the same noun family, not sure if there
is a better one (Sales?)". Treat this as exploration. In the private local study, one version
puts Stock inside BOM. A second gives Stock its own studio. Each follows a service call through
dispatch, a van reservation, a repair and an invoice. These names and van reservations are
prototype work only. Try a person who starts with a count or receipt as well as a dispatcher.
A shortcut from a ticket can obscure whether that person can find stock on their own.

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
- For another read, follow `bars/ux/journey.md`. Stage the site's browser sample with
  `bash scripts/stage-browser-sample.sh` from the matching checkout before serving `docs`.
  The short drivers in `studios-2026-12-15/tools/` expect the site on 127.0.0.1 port 3766.
  Use a matching `BOMCAD_BIN`, no `PREVIEW_DIR`, a fresh output folder, browser and company.
  Give each reader their role and the product only. GPT built this set, so use a different
  model family for the reads. Keep installer checks separate.

**Open work.** There is no independent grade for 2.3.2. Repeat across roles, including the
new ones in `bars/ux/personas.md`, and do the full copy and comparative craft reads. Check
the path from a sample into a blank company, phone density, engineering history and raw
program values in messages. Check whether Planning and purchasing agree about expediting,
and whether a quote can actually be delivered when the person expects it. The farm payroll
account fix leaves old posted journals intact. The written-fresh audit still has eight of
nineteen measures off target. No measured count rose.

Related: [[blind-codex-readers]], [[bars-for-agent-swarms]], [[archived-transcripts-in-icloud]].
