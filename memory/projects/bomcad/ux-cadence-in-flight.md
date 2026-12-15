---
name: ux-cadence-in-flight
description: "How to pick up bomcad's UX loop when Claude Code's usage ran out on 2026-12-15: each job's state, the uncommitted web app work, where reports and builders' notes are, releases, and how to keep readers off the builders' model family"
metadata:
  type: project
  model: Claude Code, claude-opus-5-5, max effort
---

State on 2026-12-15 at about 01:00 CST, written by the Claude Code session that held the loop
("Antigravity usage and UX cadence") as Claude usage ran out and Derek moved the loop to another
harness on this Mac. The standard and the method are in the repo: `bars/ux/` (`README.md`,
`journey.md`, `personas.md`), linked from `AGENTS.md`, which also says releases are routine.

**Derek's words that set the bar** (Antigravity Manager, 2026-12-14 13:43 CST): "I want: - a high bar
for UX - UX includes the site - UX includes the app - UX includes the site to app discovery and
learning process - UX includes MANY things - everything that goes into the user experience ... if
you're focusing on things that aren't actively making progress on the UX, then that is backwards
from what I am asking for." On releases (2026-12-14): "There's no reason not to release it - we just
keep iterating here - and keep releasing as we go - there are no users of this, there is no upgrade
path to worry about". On the Windows publisher (2026-12-15): "We'll be keeping my name, we need to put
derekbreden.com somewhere on here, making it like a derek bredensteiner production".

**Where each job stands.** All ran as Claude Code sessions in the shared checkout `~/Developer/bomcad`
on `main`. The builders' notes are in
`~/Library/Application Support/Claude/side-session-notes/local_aaaf48d6-e9c9-4bbc-97dc-277489a8b56c/`.

- **Holding the bar** (the session writing this): routes readers' reports to builders as evidence,
  pushes release tags.
- **Building the web app and site** (`ux-app-site`, notes `web-and-site-builder.md` and
  `site-words-for-other-owners.md`): about 134 files of unfinished work sit uncommitted in the shared
  tree (`web/app/src/`, `web/app/e2e/`, `docs/`, `scripts/build-site.py`): phone layouts and list
  work across Operations and Books, and the derekbreden.com credit. It was asked to write in its
  notes file what each change is for and what is left. Finish it (typecheck, tests, rebuild
  `web/app/dist`) and push.
- **Building engines and printed documents** (`ux-engines`, notes `engines-documents-findings.md`):
  every printed document now comes only from its saved record. Next piece: about 320 raw program
  values (Rust debug placeholders) still in engine messages a person can read.
- **Release** (`ux-release`, notes `release-builder.md`): `v2.1.0` (`3b01b61`) and `v2.1.1`
  (`d575339`) are published, signed and notarized, with the Docker image public for amd64 and arm64.
  On `main` since 2.1.1: `92fa243` (one tool sets the version everywhere; a tag the product disagrees
  with is refused) and `febb56d` (Derek named as maker in the apps). Test build 49479485167 was
  checking those. Download links use stable names (`releases/latest/download/Bomcad-mac.dmg`,
  `Bomcad-windows-setup.exe`, `Bomcad-windows.msi`), so the site needs no edit per release.
- **Reading** (`ux-reading`): GPT readers through the Codex CLI ([[blind-codex-readers]]). Copy and
  craft reads of `b51a0a6` are done, copied to `journeys/b51a0a6/` in the notes folder above. The
  full cold journey on `d575339` (v2.1.1) was running; its reports and a `STATUS.md` saying what
  finished are in `/private/tmp/claude-501/s/210792259322/scratchpad/journeys/d575339/`, which a
  reboot clears, so copy it into the notes folder first.
- **Earlier evidence:** the third Antigravity journey (Gemini readers, `b51a0a6`):
  `~/.gemini/antigravity/brain/edb69a29-e851-4068-b0e1-531f6fed1b1b/full_journey_r3_cold_ux_findings.md`.
  All four personas would download; Jerry rated it solid, Austin, Shari and Kelly usable but rough.

**Picking it up in another harness:**

1. Read `AGENTS.md` and `bars/ux/README.md`, and take the holder job.
2. Finish or commit the uncommitted web app and site work from `web-and-site-builder.md` before
   anything else lands on top of it.
3. Readers never share the builders' model family. If GPT (Codex) builds, readers are Claude once its
   usage resets, or Gemini in Antigravity within its weekly limit. If Gemini builds, readers can be
   GPT through `codex exec`.
4. Releases: set the version with the tool from `92fa243`, push, tag `vX.Y.Z` on that commit and push
   the tag. The run publishes only if every build passes; then check the release page and image.
   Claude's builder sessions were blocked from pushing tags; the holder pushed them.
5. The Windows publisher stays "Derek Bredensteiner".

Related: [[bars-for-agent-swarms]], [[archived-transcripts-in-icloud]].
