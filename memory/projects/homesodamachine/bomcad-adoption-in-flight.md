---
name: bomcad-adoption-in-flight
description: "Derek's 2026-12-17 ask to move his own workbench from the site into Bomcad: what leaves the site, what stays, what he doesn't care about, and what Bomcad showed for the soda folder that night; he had approved nothing yet"
metadata:
  type: project
  model: Claude Code, claude-fable-5-2, max effort
---

Derek opened this on 2026-12-17 in the Claude Code session "Home Soda Machine Bomcad adoption". He asked what it means for the soda machine to adopt Bomcad (`~/Developer/bomcad`), whether I understood, and how I would proceed. When this was written he had seen my findings and proposal and approved nothing.

**His words (2026-12-17):**

- "I think I'm ready for us to lose a lot of the things we have on the site right now that are geared towards me and my usage - things like all of /3d ... and all of /cost".
- "I'm okay just losing it for now, because I expect us as part of this project to ensure I can get roughly the same sorts of things and capabilities in bomcad".
- He wants Bomcad as "an app on my phone", "an app on my iPad", "a website I can access anywhere" and "an app on my desktop", covering "all my needs that /3d meets right now with its print view and 3d view and component and material (3d and text) navigation/search and links to buy a part and how much stock I have and clickable coordinates and such i can take screenshots of to send to agents", plus "something that meets my needs that `/cost` does not meet very well right now".
- On the before/after change history: "not even I am using it, so we really only need to keep it as far as any use it serves to you in agents ... I expect that might be well covered by git already."
- On the manuals (PDFs): "I'd like to keep those available on the site for a while here, even as we transition in many other ways to being more customer focused".

He has not said what `/cost` fails to tell him. I found no earlier words of his on it after his 2026-11-09 planner ask.

**What I found that night (state on 2026-12-17; check again before relying on it):**

- `/3d` redirects to `/parts`. The site also does jobs that are not pages: `/objects/` is the store the machine's mesh pieces are restored from, and it serves firmware, the phone relay and push, the unit pages and the signup.
- Bomcad's engine and agent tools read this folder through the untracked `bomcad.toml` at the repo root: 1,053 parts, and `bomcad bom plan=true` gives $1,480.95 and 11 h 57 m a unit, matching the ledger. It gives no buy list and no buildable count, and a part's record carries no price, seller or stock.
- Bomcad could not draw the whole machine here: `enclosure-assembly.step.mesh` names 563 mesh objects and `.cache/meshes/scene-assets` held 18. Bomcad looks only on disk; `hsm` restores from the store.
- Bomcad has a side that reads a project folder (engine, agent tools, the Swift Mac app under `app/`) and a side that keeps a company in a database (web workbench, the Mac and Windows download, the phone app's shell, hosting). The download (`Bomcad-mac.dmg`) is the second kind. The folder-reading Mac app is built only from source, and `~/Applications/Bomcad.app` was 0.1 from Dec 11.
- In the 2.4.31 web workbench a new company opened on "No parts yet", and "Sync local CAD folder" refused this folder ("host path escapes allowed workspace or tenant roots"). The phone app's own 3D, print and materials screens call `/api/engineering…`, which no route in `crates/server` answers.
- Text copied from the site's Edge pick was not read by Bomcad's `pick` tool: its `file:` line carries `· decimation … · src …`.

**How to apply (agent reasoning, not his words):**

- Until he says otherwise, new work on the site's `/parts` workspace, `/cost`, `/build` and `/changes` is work on pages he means to drop. Ask before starting any.
- `/guides`, the document readers and the PDFs stay.
- Nothing was removed. Agents still show him geometry through `/parts` links, and `AGENTS.md` "What Counts" still names the website. Removing the pages before Bomcad shows him the machine would leave him unable to see changes.

Related: [[what-the-site-draws]], [[nothing-added-to-the-build]].
