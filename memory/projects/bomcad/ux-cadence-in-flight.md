---
name: ux-cadence-in-flight
description: "Bomcad UX work on 2026-12-15 through 2.2.7, where the independent reader evidence lives, how to repeat it and what remains open."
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

**State on 2026-12-15.** The web and site work in the Claude handoff is committed. Codex and its
builders worked on main. The site follows a sample order through sales, planning and engineering in
[the product tour](https://bomcad.com/erp/). [2.2.7](https://github.com/derekbreden/bomcad/releases/tag/v2.2.7)
(`cc1109a`) is published. Local checks matched the downloads to the checksum file, verified update
signatures and Mac notarization, and found both Linux architectures in the public Docker image.
The signed Apple silicon server reproduced the split order CSV and printed list.
The Windows publisher stays Derek Bredensteiner. For releases, use `scripts/version.py`, build and
commit `web/app/dist`, then tag the commit that includes the bundle. The release jobs publish the
installers, update manifest and Docker images. GitHub cancelled several Apple silicon jobs when
hosted runners were unavailable. The annotations identify those jobs. Retrying the affected jobs
after each run finished let all three releases publish.

**Local evidence.** The folder below survives reboots. Keep the reader transcripts and their
screenshots there.

`~/Library/Application Support/Claude/side-session-notes/local_aaaf48d6-e9c9-4bbc-97dc-277489a8b56c/journeys/`

- `b51a0a6/` and `d575339/` hold the earlier evidence, including the four 2.1.1 reader reports.
- `reader-tools/README.md` describes how to start a fresh journey against a local copy of the site
  and a blank server using the embedded web app. Each role gets a new browser and company. The
  reader receives the README capability list only after submitting the main report.
- Keep builders and readers on different model families. GPT built this set. Claude Sonnet via
  Antigravity read as Austin, Jerry, Kelly and Shari for `2.1.2-candidate`, `v2.2.1`, `v2.2.2`,
  `v2.2.3`, `v2.2.5` and `v2.2.6`. See `journey-*/report.md`, `report-8.md` and `reader-folder/`.
  External downloads were outside those browsers. Installer checks were separate.
- All four 2.2.6 readers chose to download and rated the experience “usable but rough.”
  On 2.2.7 one fresh Sales reader chose to download and called the work she tried “solid.”
  She found the shortage, logged an escalation, reopened it and produced a quote. She did not
  try the split export. `v2.2.7/verification/` holds the separate split order, print and export
  checks. `v2.2.7/release/` holds package checks.

**Open questions from the work.** The full UX bar remains open. Read the actual reports before
choosing work. A purchase order can offer Expedite while Planning shows no demand for that receipt.
The farm sample’s $2,400 co-op amount includes $1,450 cash and $950 qualified equity in Money In →
Farm registers → Co-op patronage. Jerry could not trace that from Schedule F or tell that depreciation
was unposted. Kelly could approve her own engineering change as local administrator. The quote list
can record Mark sent. The reader looked for a way to send a quote from the drawer, and the quote
count was stale in the configurator. Keep approval policy and outbound delivery separate from display
issues. Check what costs assume when no machining process is assigned.

The 2.2.6 copy and craft reads are samples. The copy capture includes browser messages and sample
data entered by readers. Check the product before attributing those words to Bomcad. Dense phone
views, engineering history labels and the remaining raw program values in engine messages still
warrant a look. A full side-by-side craft comparison and an independent repeat across every role
remain open.

Related: [[blind-codex-readers]], [[bars-for-agent-swarms]], [[archived-transcripts-in-icloud]].
