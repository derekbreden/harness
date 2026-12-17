# Home Soda Machine

## What This Is

A home soda machine — a kitchen appliance that dispenses flavored carbonated water from a faucet. In the prototype, refrigerated carbonated water is provided by an external carbonator (Lillium, Brio). When flow is detected, peristaltic pumps inject flavoring through a parallel line. Two flavors, each primed and valve-locked for instant dispensing. The mixing happens in the user's glass, not before.

The prototype under the counter dispenses from a Lillium-class external carbonator. The integrated soda machine under development consolidates the carbonator into the same enclosure.

See `future/README.md` for where this is going and what done looks like, and `hardware/README.md` for the machine as it stands, subsystem by subsystem.

## Why This Exists

Pepsi and Coke will not sell bag-in-box syrup to home consumers without a business license. Pepsi does sell their own brand formulations as SodaStream-compatible syrup (1:20 ratio, sucralose, no sugar) to home consumers. Diet Mountain Dew syrup made by Pepsi is Diet Mountain Dew — not an off-brand approximation.

Dispensed through chilled carbonated water, the result is indistinguishable from the canned product, with equal or better carbonation and temperature. It is the same product, colder and fizzier than a can, on tap.

There is no machine on the market that gives a home user this experience — turn the handle, soda comes out. The alternatives are hauling cans from the store every week, or home carbonation products that carbonate warm water into bottles that go flat within hours. Despite enormous initial sales, very few people stick with home carbonation because warm water cannot hold carbonation — it is flat before it reaches your glass.

See `marketing/target-market.md` for details.

## Sourcing

Two things decide where a part comes from: lead time and volume. It ships from stock and arrives in days, and it is the high-volume part for its job, the one most people buy for that job today.

Amazon Prime is the default because a Prime listing usually has both. Any other store that has both is a source I'll like: a manufacturer's or distributor's own shop that ships the part from stock, such as FWS, Digi-Key, Mouser or the maker itself. On Amazon, a listing without the Prime logo doesn't count. Do not read it. Do not mention it.

## Project memory

- [HowdyBrewer blacklisted](vendor-howdybrewer-blacklisted.md) — never recommend howdybrewer.com
- [Meter aft shoulder in flight](meter-aft-shoulder-in-flight.md) — the Nov 15 corbel exchange, read two ways
- [Thimble insertion step](thimble-insertion-step.md) — soda tube + TPU thimble go into the bare Westbrass at the bench
- [Finding recent purchases](finding-recent-purchases.md) — Gmail category:purchases + Amazon order history
- [Viz pages past 16 panels](viz-page-webgl-limit.md) — one WebGL context per 3D panel
- [iOS tooling on this Mac](ios-simulator-not-ready.md) — Xcode 27.2 + iOS 27.2 & iPhone Duo simulators; physical iPhone/iPad on 27.2.1; Duo screenshot caveats
- [Defects before thickness](defects-before-thickness.md) — "slivers/defects" means visible bumps, smears, crescents
- [Publish lock can be held](publish-lock-can-be-held.md) — one script holding .cache/publish-now.lock parks every publish
- [Upload port wipes builds](pio-upload-port-wipes-builds.md) — `PLATFORMIO_UPLOAD_PORT` or a platformio.ini edit empties .pio/build for every env
- [iPad UI driver](ipad-ui-driver.md) — XCUITest from the shell on the bench iPad: rebuild-for-testing after app edits
- [Profiling a generator](profiling-a-generator.md) — macOS `sample` on the pid shows OCCT frames
- [cad-venv runs hide from pgrep](cad-venv-runs-hide-from-pgrep.md) — the venv's python re-execs as Python.app
- [Scoring "more agents"](more-agents-goal.md) — the goal is in AGENTS.md ## Speed; how to score it from Codex rollouts
- [The active-process line](active-process-line.md) — the product, install guides and the tools that make them stay on the build; finished trials live in Git
- [Render deploy status & CLI](render-deploy-status.md) — `render` CLI + `lockbox run -e render` (`RENDER_API_KEY`) for logs, deploys, env vars; APNs `.p8` backups in `~/.config/homesodamachine/apns/`
- [Kernel checks on fine models](kernel-checks-on-fine-models.md) — measure on what /3d shows; some PLANE records are off their triangles; ray-cast inside overlaps
- [What the site draws](what-the-site-draws.md) — the site lists cad-artifacts.json's website selection
- [Reuse recorded before-numbers](reuse-recorded-before-numbers.md) — a step's before is usually in the commit that made it; measure only the after
- [What an edit reruns](what-an-edit-reruns.md) — `hsm-build-plan affected --path` lists the producers an edit reruns
- [Retiring published members](retiring-published-members.md) — a deleted part stays in cad-artifacts.json until its lines go; `hsm-pack --prune` has no dry run
- [Bench console sessions](bench-console-sessions.md) — `hsm-peripheral console-session`
- [Installed machine typed rewrite](installed-machine-typed-rewrite.md) — Derek's 2026-11-12 task, paused
- [Print footage analysis](print-footage-analysis.md) — full-rate camera segments stay on the printer under /ipcam
- [McCann's tank evaluation](mccanns-tank-evaluation.md) — his 2026-11-12 questions on a bought McCann's carbonator
- [First-start sweep in flight](first-start-sweep-in-flight.md) — Derek's 2026-11-12 CO2 sweep; no reed says "empty"
- [Carbonator reed bands](carbonator-reed-bands.md) — reeds close in several bands; heights unmeasured
- [Nothing added to the build](nothing-added-to-the-build.md) — the measure is time from a change to Derek seeing it
- [Site build script is the print build](site-build-script-is-the-print-build.md) — `npm run build` in web/ runs the whole print build and publishes
- [Machine display host render](machine-display-host-render.md) — the display's LVGL screens render on this Mac as the panel draws them; how to rebuild
- [Site status marks](site-status-marks.md) — the site says broken with a small green check / red x that covers and pushes nothing; issues behind a click
- [Say "is not routed"](say-is-not-routed.md) — never "can't be" routed or made
- [Print book](print-book-sample.md) — "Printing the Machine"; he has not read it; what is unwritten
- [Published H2C head models](published-h2c-head-models.md) — no whole H2C/H2D toolhead model exists
- [Float PETG jacket](float-petg-jacket.md) — sealing the Aero float in PETG; September's unprinted shell
- [PancakeSlicer engine](pancakeslicer-nonplanar-engine.md) — the faucet video's slicer, run here: CLI recipe
- [Shapes, not bytes](shapes-not-bytes.md) — never a byte-matching goal
- [Derived-file leftovers](derived-file-leftovers.md) — local print builds and the derive workflow write different bytes
- [Reading a plate recipe](reading-a-plate-recipe.md) — the cooling-stage marker in plate G-code
- [Display redesign proposal in flight](display-redesign-proposal-in-flight.md) — UX review and clickable mock-up shown 2026-11-14; his reaction; nothing decided
- [Garage valve making in flight](garage-valve-making-in-flight.md) — the Codex balanced concept beside the direct head valve (2026-11-19); which valve stays is undecided
- [Slim tree stands under its roof](slim-tree-stands-under-its-roof.md) — where Tree Slim puts a trunk and foot
- [Print tab at a layer](print-tab-at-a-layer.md) — the playback page's scrub slider id, its default camera
- [Say what was held still](say-what-was-held-still.md) — squeezing a feature between parts: measure what a shift would buy, say what was held
- [Printer send from a Claude session](printer-send-from-claude-session.md) — works since Screen Recording went on for the `claude` row; what to check if it stops
- [Retiring a fitted coupon](retiring-a-fitted-coupon.md) — evidence commit first, then the fitted row
- [Republishing a print plan](republishing-a-print-plan.md) — re-slice and publish after a mesh change: stale-plan check
- [ELP camera, tested](elp-camera-tested-behavior.md) — 2026-11-22 live tests: sizes and rates, focus, tone, zoom
- [Callouts on render pictures](render-callouts.md) — scratch payloads need `--payload`; `--json` gives the camera matrix
- [Silicone printer for the funnel](silicone-printer-for-funnel.md) — his 2026-11-28 ask; no Silicone 40A printer fits the 215 × 190 mm funnel flat; Form 4 $2,625, Form Studio 1 $699, Form 4L $7,125 (no Silicone 40A)
- [Concerns told 2026-11-28](concerns-told-2026-11-28.md) — four told; wet tests landed, two unanswered
- [Interactive 3D artifact recipe](interactive-3d-artifact-recipe.md) — scene-asset meshes, Blender thinning, base64 .txt for the host
- [Checking a board's Gerbers](pcb-gerber-check.md) — `gerber-check --netlist` on `out/<board>.gerbers.zip`; copper groups are not nets; all three boards pass at `51eb16d1d`; what the two built `pcba` batches lack; which venvs have shapely
- [Apple App Store Connect API](apple-appstoreconnect-api.md) — Admin API key (`9F3Z5BJBXL`) in `~/.appstoreconnect/private_keys/` + metadata in `~/.config/homesodamachine/appstoreconnect.json` for `xcrun altool`, `xcodebuild`, and REST API
- [Modal Blender cloud renders](modal-blender-render.md) — `hsm-marketing` defaults to Modal `L40S` (`hsm-blender` in `derekbreden`, `bpy==5.1.2`, GPU snapshots) via `~/.local/share/hsm/modal-venv` + lockbox `modal-token-id`/`modal`
- [Bomcad adoption in flight](bomcad-adoption-in-flight.md) — his 2026-12-17 ask: /3d and /cost leave the site for Bomcad on phone, iPad, web and desktop; manuals stay; changes feed unwanted; nothing approved
