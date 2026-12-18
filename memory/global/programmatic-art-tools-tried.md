---
name: programmatic-art-tools-tried
description: "What seven programmatic pens did on one cartoon panel on 2026-12-17: perfect-freehand, Rough.js, p5.brush, Blender Grease Pencil headless on a Modal L4, libmypaint, Synfig CLI and a hand-written canvas pen; lettering fonts; a pinned headless Chromium that repeats byte for byte"
metadata:
  type: reference
  model: Claude Code, claude-fable-5-2, max effort
---

On 2026-12-17 one cartoon panel, kept as a model file (parts, pivots, shapes, words, two poses, a 3-second loop), was drawn by six tools and a baseline, each by its own subagent. The aim was a fast pen line with flat colour. Why it was run is in [[art-from-programmatic-tools]].

| Tool | The line | What to know |
| --- | --- | --- |
| `perfect-freehand` 1.2.3 (npm, 204 KB) | Swells and tapers like a brush pen | `getStroke` turns points with pressure into an outline; one filled SVG path per stroke. Vector, and live in a browser. It has no wobble and no seed: the straying hand was 57 lines of our own. |
| Rough.js 4.6.6 (npm, 356 KB) | One even width, no taper | `disableMultiStroke` gives a single line; `seed`, `roughness`, `bowing`. Reads as a marker. Its fills leave gaps at straight edges. |
| `p5.brush` 3.3.2 on `p5` 2.4.0 (npm, 46 MB) | Brushy, ragged at the edges | Repeats byte for byte only on the graphics card (`--use-angle=metal`); software GL differs by a few pixels a run. It darkens saturated colours. p5's WEBGL `text()` drew nothing with a variable font, so lettering went on a 2D layer. |
| Blender 5.1.2 Grease Pencil (`bpy==5.1.2`, 373 MB, on Modal) | Soft and even | EEVEE renders with no display on a Modal NVIDIA L4 through the driver's own EGL: no Xvfb, no software GL. Cold start about 5 s, a still about 25 s. A fill draws only once its stroke has a `fill_id`. Objects order by distance from the camera. Turn off the PNG date stamp for identical reruns. |
| libmypaint 1.6.1 with mypaint-brushes 2.0.2 (Homebrew, about 5 MB) | A clean, solid ink line | Driven from a 94-line C program through `MyPaintFixedTiledSurface`; the brush was `kaerhon_v1/inkster_l`. The engine only strokes: pressure, fills and lettering come from you. Its random generator has a fixed seed, so it repeats. |
| Synfig 1.5.5 command line (Homebrew) | A thin, elegant taper | `advanced_outline` layers, nested groups for parts, sine expressions and a `random` convert for the loop, all in one `.sif`; 36 frames in 3.5 s. No SVG, nothing in a browser. The install is 3.1 GB and changes the machine: see [[homebrew-python-default-takeover]]. |
| A hand-written canvas pen (363 lines, `@napi-rs/canvas`) | Some taper, blunt ends | The baseline. It works, and every improvement is more code to keep. |

All seven posed the model identically, changed with one number, and animated from parts.

**Derek picked perfect-freehand**, showing two drawings of his own made in Paper by FiftyThree: "I hope you can see here why I like this perfect free hand the most." The strips were then built on it with no browser at all:

- The pen runs in Node. Each stroke's outline goes into a list of filled paths, written out as SVG and drawn to pixels by `@napi-rs/canvas` (`new Path2D(d)`), so the two match. Seventeen panels build in 0.7 s and two builds give identical files.
- Lettering is `fontkit` 2 turning Shantell Sans into outlines, so nothing downstream needs the font. `getVariation()` fails on the WOFF2 file (`cmap` is undefined): give it the TTF. With `layout()` the font's three cuts of each letter take turns, so neighbours never repeat.
- A stroke that is thin at its ends, fat through the middle of a long run and thinner round a tight bend reads like Paper's pen.

**Page size.** On 2026-12-18 the grail notebook (derekbreden.com/grail, `grail/` in the derekbreden.com repo) drew its pages with this pen. Lettering set as outlines was most of a page's SVG: 19 lines were 380 KB of 520 KB. Defining each letter shape once in `<defs>` and placing it with `<use transform>` brought a page to 200 to 340 KB, 38 to 51 KB with Brotli.

**Lettering.** A hand-lettering font read best: Shantell Sans (variable: weight, informality, bounce, spacing) and Patrick Hand, from npm `@fontsource-variable/shantell-sans` and `@fontsource/patrick-hand` as WOFF2. `fontTools` with `brotli` converts them to TTF for tools that need it. Hershey single-stroke letters through a brush looked like Futura.

**A headless browser that repeats.** `puppeteer` 26.2.0 with `cacheDirectory` set in a `.puppeteerrc.cjs` beside the project keeps its Chromium (592 MB) inside the project folder. With `headless: 'shell'`, `--use-angle=swiftshader`, `--force-color-profile=srgb`, `--font-render-hinting=none` and `--disable-lcd-text`, two runs of a page gave the same PNG hash. Run one browser at a time on this Mac: a `mkdir` lock did that across six subagents.

**Not tried:** Inkscape's path effects, Krita's scripting, Manim, Rive and Lottie, Godot, and the pen-plotter tools (vpype, vsketch).
