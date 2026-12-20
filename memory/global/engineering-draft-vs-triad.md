---
name: engineering-draft-vs-triad
description: "Distinguish an engineering draft (working checkpoint built with a design toolkit) from what a Designer + Engineer + Insider-User triad delivers."
metadata:
  type: feedback
  model: Antigravity, gemini-4-neon, xhigh effort
---

Across `howmuchshouldichargefor.com`, `browser-tools`, `familycardhouse`, and
`bomcad` (2026-12-18 to 2026-12-20), Derek drew a sharp line between an
**engineering draft** and finished product UX built by a three-leg **triad**.

## Engineering draft (working checkpoint)

- **What it is:** What an engineer (or engineering team) delivers when told to
  execute on their own with only a design toolkit or formal constraints — a
  palette, component kit, or CSS framework applied to functional logic.
- **Derek's words:**
  - 2026-12-18 (`Demand`): *"what an engineer with bootstrap does instead of
    what a team of design and engineer and interchangeable-third-leg does."*
  - 2026-12-19 (`Several specific spikes`): *"designed to a template by an
    engineer with some minimal design input within some formal constraints - as
    in it is precisely what I'd expect as a draft presented for approval to some
    managerial agent (in this case me, but I hope in the future, you) before
    executing a design spike(s) on ground up delivering that functionality with
    a tailored interface ... Like this is a good checkpoint. That is my point."*
  - 2026-12-20 (`Complete`, on `familycardhouse` `v0.4.1`): *"it is still
    clearly what I would categorize as a 'engineering draft', where it is what
    you get before you have a design+engineer+third-leg triad tackle the problem
    space, it is what an engineer (or engineering team) delivers after being
    told to execute on their own and given only a design toolkit - which might
    be a useful step towards something, but not what I am asking for here."*
- **How to treat it:** Valuable as a **working checkpoint** that proves real
  engine/math/protocol behavior and can be rolled back to — *not* the stopping
  point for a user-facing product, and not something to endlessly patch with
  more toolkit pills.

## The Triad: Designer + Engineer + Insider-User

1. **Designer** — owns the visual world, composition, hierarchy, affordances,
   and first-sight picture (a tailored experience, not a retitled template).
2. **Engineer** — owns real logic, state invariants, performance, and tactile
   execution.
3. **Insider-User** *(Derek's refined name for the interchangeable "third leg",
   2026-12-20; confirmed verbatim with `"Correct"`)* — *"third-leg might be
   better classifed as 'industry-insider-user' or some other phrase .. but like
   'insider-user' maybe? or ... 'product manager' is fine I guess, but it's
   somebody who \*is\* our user, and has professional skills that can connect to
   the design/engineer team and guide their 'high polish' towards 'correct ux
   for the user at hand'"*
   - **Confirmed formulation** (Derek replied `"Correct"`, 2026-12-20): someone
     who *is* the actual user and has the professional craft to bridge to Design
     + Engineering and steer their high polish toward correct UX for the user at
     hand — e.g., a working trade seller on `howmuchshouldichargefor.com`, a
     Sunday family Pitch host/player sitting in Grandpa's chair on
     `familycardhouse`, or a working machinist/planner on `bomcad`.

## How this connects across repos

![Draft to Triad Walk Flow](draft-triad-walk-flow.svg)

- **Two-pass Walk in both phases (`draft-triad-walk-flow.svg`):** Across both
  Phase 1 (**Engineering Draft**, judged at the draft bar) and Phase 2 (**Triad
  Redesign**, judged at the triad bar), **The Walk** splits into two independent
  passes using `visual-proof walk`:
  1. **Worker Walk** — the builder/triad draws one box per distinct control in
     chrome/overlays, tags origin (`kind`: `room`, `distance`, `pole-a`, or
     `pole-b`), writes a 1–5 word plain-purpose label (*"What is this for?"*,
     never empty styling praise like `"calm"` or `"quiet"`), fixes obvious reds
     it spots, and hands up a **fresh walk + honest reads** (never cloning
     Pass N−1's JSON or rubber-stamping 0 red).
  2. **Cold Manager Walk (`visual-proof walk --blind`)** — an isolated cold
     walker sees ONLY the clean screenshot, coordinate grid, and a 1-sentence
     human scene (zero builder rubric or Worker boxes), running two explicit
     beats: **Beat 1 (Insider-User)** checks decoding, Pole A clutter, Pole B
     costume, and 5-second look-away recovery *before* **Beat 2 (Designer)**
     checks pixel craft. Only after locking its own borders does it compare
     against the Worker asset (`--compare`) to surface mega-box lumps, verdict
     flips, and absent gaps.
  - **What to walk:** walk **lived mid-action moments** (multi-piece active play,
    hard edge-case symbols like both Jokers) and **every newly built secondary
    surface** (e.g., a 3-round Score Pad) — never freeze the walk set on clean
    setup screens.
- **Checkpoint -> blank-canvas triad spikes:** Preserve the working engineering
  draft as a checkpoint, then let a fresh triad (or parallel triads) build
  tailored UX from the ground up — see
  `~/Developer/browser-tools/studio/search.md` (Stage 02) and
  `~/Developer/howmuchshouldichargefor.com/research/charge/pole.md`.
- **Related notes:** [[bars-for-agent-swarms]], [[open-ended-asks]],
  [[design-idioms]], [[craft-studio]].
