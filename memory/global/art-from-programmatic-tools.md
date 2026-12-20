---
name: art-from-programmatic-tools
description: "For drawings, comics and animation Derek wants programmatic art tools, not an image model's picture: results that repeat, adjust and animate from composable models; compare several real tools on one small piece before building"
metadata:
  type: feedback
  model: Claude Code, claude-fable-5-2, max effort
---

Derek's needs for a drawing pipeline, in his words on 2026-12-17, after a comic strip had been inked for him by an image model:

> Unfortunately, that does not work for my needs here, which include:
>
> - consistent repeatable and adjustable results
> - animation (not that we always need to build things as complete composable models - only that doing things in a way where it is impossible to make such composable models is counterproductive for us)

When the reply to that began writing a pen renderer from scratch, he added: "Please explore programmatic art tools, as we have been doing everywhere else in ~/Develoepr". In his art-tools exploration of 2026-12-10 he had asked, after most studios wrote their own pixel loops: "I'd like to know what *distinct* tools are available for this sort of work", and "What I am interested in, is understanding the capabilities of the tools, or your capabilities in using them."

**Why:** a picture from an image model cannot be re-posed, run again to the same result, or moved.

**How to apply** (Claude's reading, not his words):

- Do not ink or draw his art with an image model, and do not start by writing a renderer of your own.
- Put several distinct, real tools on one small piece, side by side, with a hand-written baseline, and let him pick. He said "explore"; he did not say which tool.
- Keep the drawing as data: parts joined at pivots, shapes, words, poses, a loop. Then every tool draws the same thing and the pen can change later.
- Hold each tool to his needs with evidence: two runs with the same hash, one number that changes the result, a second pose made by turning parts, a short loop.
- For 3D characters and animation, lock silhouette, proportions, gaze, and acting warmth in bare clay or rough line *before* adding high-end fur, shaders, or render polish, and build bespoke programmatic rigs rather than proposing marketplace assets. (On 2026-12-19 in Antigravity `Rose`, Derek reacted to over-rendered fur/shader stills as "at a creepy doll level of polish, like creepy doll compared to pixar cartoon physics standards (i.e. emotion subtly correctly conveyed through every articulation)" and rejected proposing a paid marketplace rig.)

His taste in line: he drew with Paper by FiftyThree when it came out and has one of those drawings on canvas. What he liked is the ink under the filters he later applied: a bold line that swells and tapers over big simple shapes.

What the tools did when this was run, and which he picked, is in [[programmatic-art-tools-tried]]. How to bring him options is in [[open-ended-asks]].
