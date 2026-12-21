---
name: cold-arrival
description: "Canonical Cold Arrival standard (`cold-arrival`): clickable, spoiler-free, offline-first entry journeys starting outside the product (Google Search/Ad, Apple App Store Get -> Splash -> Welcome, Play Store, text invites, email, installers, QR) shared by Derek and isolated blind evaluator agents."
metadata:
  type: feedback
  model: Antigravity, gemini-4-neon, xhigh effort
---

A **Cold Arrival** is a single clickable, spoiler-free, offline-first artifact
that starts *outside* the product — on the real external surface where a person
begins, flanked by real competitors or ordinary noise — and clicks straight
through every transition into the live first screen and first action. Both Derek
and isolated blind evaluator agents walk the **exact same artifact**.

Origin: on 2026-12-19 (`bomcad / Expand`), Derek asked for the `3d printing cost
calculator` Google Search → Sponsored Ad → Landing click-through; walking it
cold immediately surfaced Wrench #1 (Screen-1 `"Pay myself"` bloat) and Wrench
#2 (`"$2.62 — what the hell are you asking me for?"`, unfamiliar `"grams"`
input) that builders and story-contaminated blind agents had missed. On
2026-12-20 he asked to name and canonicalize the whole class across all arrival
channels (such as Apple App Store Search → `Get` → `Open` → Launch Splash →
Welcome, where `familycardhouse / First sight` had only delivered a static PNG
strip).

## The seven channels

`google-search`, `app-store`, `play-store`, `text-invite`, `email-inbox`,
`desktop-download`, `qr-scan`.

## The five rules

1. **Start outside among real rivals or ordinary noise** — never drop a human
   or blind evaluator straight onto `landing.html` or `WelcomeView`.
2. **Every transition is genuinely clickable** — static PNG composites and
   screenshot galleries are not Cold Arrivals. Choosing a competitor stays real.
3. **Zero spoilers inside the frame** — no team banners, rubrics, or `"test our
   app"` copy. Pass `?blind=1` when handing an arrival to a blind browser agent
   to hide even outside-the-bezel replay controls.
4. **Structurally bare trigger for blind runs** — pass ONLY `{channel, trigger,
   url, device}` via `cold-arrival brief` (rejecting `story`, `scenario`,
   `rubric`, `hint` keys by construction).
5. **Offline-first via `local-url`** — open at `http://localhost:4777/...`,
   never `file://`.

## CLI & library

Lives in `~/Developer/harness/craft/cold-arrival/` (`~/.local/bin/cold-arrival`;
mount per repo with `craft-mount add cold-arrival`):

- `cold-arrival render <spec.json> -o <out.html>` — compile realistic,
  spoiler-free offline thresholds for `google-search`, `app-store`, `play-store`,
  `text-invite`, `email-inbox`, and `desktop-download`.
- `cold-arrival brief <slug | --channel ... --trigger ... --url ...>` — emit a
  structurally isolated bare-trigger packet/prompt.
- `cold-arrival eval <slug> --runner <dry-run|codex|claude|agy>` — run an
  isolated blind sequence audit via [[craft-studio]] `blind-run`.
- `cold-arrival gallery [--open]`, `list`, `show`, `sync`, `validate`.
- `cold-arrival publish [--check | --push]` — scans public repos for Git-tracked
  `.agents/arrivals.json` manifests, verifies every local static asset and
  spoiler hygiene, bundles the latest static assets to
  `https://derekbreden.com/arrivals/<slug>/` + `arrivals.json` (mirroring
  `derekbreden.com/idioms/`), and prunes retired arrivals automatically (also
  synced nightly via `.github/workflows/sync-arrivals.yml`).

Documented exemplars: `hmicf-3d-printing-search` (Google Search → Ad → Landing)
and `fch-appstore-cold-launch` (Apple App Store Search → Get → Open → Launch
Splash → Welcome → Play Solo / Always-on / Join). Live public index:
[derekbreden.com/arrivals](https://derekbreden.com/arrivals/).

Related: [[craft-studio]], [[engineering-draft-vs-triad]], [[blind-codex-readers]], [[local-url]].
