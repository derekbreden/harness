---
name: voice-led-film
description: "Make a narrated video whose picture is drawn in code and timed to the words: explainers, product films, talks over a recording, story films with dialogue. Stages the film as numbered folders (voice, words, cues, scenes, render), each with a contract and a check; draws scenes with a deterministic code kit; renders frame-exact in headless Chrome; checks cadence (no dead air), text size and caption timing. Use for 'make a video/film/explainer/animation', a YouTube video, motion graphics over someone's recording, or redrawing a film's picture."
---

# Voice-led film

The voice is finished first. Every picture is then drawn in code to land on a word of it, so something new arrives each time the voice says something new. The film lives in a folder of numbered stages, and each stage ends at a check written to disk, so any agent in any app can pick the film up where the last one stopped.

## The bar

Derek's reference (2026-12-18): Jake Van Clief's [Your AI Doesn't Need More Agents. It Needs 1970s Unix](https://youtu.be/WvBtBy011Ww). What it does that our films did not:

- **A real person is the spine.** His own voice, face and screen recording carry the talk; the animation is drawn in code on top of it. He walks through the folder that makes his videos at [14:00](https://youtu.be/WvBtBy011Ww?t=840): voice, transcript, cues, scene, render, one folder each.
- **The picture follows the words.** Word timestamps come first, then animation blocks start on words ([14:53](https://youtu.be/WvBtBy011Ww?t=893)). A new picture arrives on nearly every phrase; diagrams build piece by piece as he says each part.
- **One visual system for the whole video.** One palette with meanings, one small recurring cast, a chapter tracker, a "you are here" path, and captions with the spoken word lit. Every scene looks like the same film.
- **An art style code draws well.** Flat shapes, icons, chalkboard text and simple sprite figures: nothing that needs a walk cycle or physics to look right.
- **A check at every stage** a person can open, so a wrong turn is caught before the next stage multiplies it ([21:23](https://youtu.be/WvBtBy011Ww?t=1283)).

What Derek has said about our earlier films, which this method is built against:

- "Nothing happens. I'm just sitting there waiting for something to happen." (a 2:48 film for Short Big Words, 2026-12-08)
- "Your idea is a 30 second short not a 2:48 vignette"
- "Every single movement ... is the same ease-in-out"
- "a bunch of individual cuts got made, and some had sufficient budget to polish okay and a lot didn't and the seams between them are a crapshoot"
- "The large gaps between actor and moving object make the objects comes across as either (a) ghost object moving on its own or (b) force weilding actor"
- "It's quite dark and dreary and and impossible to see what's in the distance"
- "the yada yada yada content" and "the animation errors (moonwalking, stretching his arm to indicate knocking)" (a cartoon, 2026-12-11)

The worked example is Home Soda Machine's [How Carbonation Works, voice-led](https://github.com/derekbreden/homesodamachine/tree/main/marketing/video/how-carbonation-works-v2): the published film's sound master with a new picture. On `visual-proof cadence`, with the caption band masked, the published picture goes 12.3 s without anything new and shows new picture in 27% of moments; the voice-led one goes at most 3.6 s and shows it in 74%.

## The stages

`voice-led-film new <folder> --title "..."` copies this skeleton (and the kit) into a new film folder:

| Stage | Job | Check (writes `check.md`, first line `pass` or `fail: <why>`) |
| --- | --- | --- |
| `01_voice` | brief, script, the finished voice | a cold reader, given only the script, states the claim and flags filler and lines it could not follow |
| `02_words` | word timings on the sound's clock | `voice-led-film words` matches the script at 97% or better |
| `03_cues` | what appears on which word | `voice-led-film check`: every cue lands on a word, no stretch over `max_hold_s` without a new cue |
| `04_scenes` | the picture in code | `voice-led-film stills`: text at or above `min_px`, inside the safe area; then a look at `stills/sheet.png` |
| `05_render` | the film, captions, chapters | `voice-led-film render`: `visual-proof cadence` and lingering small text; then one full watch with sound |

Each stage folder carries its own contract (`CONTEXT.md`: inputs, process, outputs, check). Status is what exists on disk: start at the first stage without a passing `check.md`, and stop at its check. Nothing moves on until the stage before it passes. The factory (`_shared/design.json`, `_shared/cast.md`, the kit) is set once; everything else is this film.

## Craft rules

1. **Finish the voice first.** The person's own recording beats any synthetic read: their words, their opinions, their stumbles cut out. Ask for one when the film is theirs to front. A synthetic voice is one whole take through `audio-post`, never spliced. Never fit a voice to a picture.
2. **The script earns its length.** One claim, said plainly, as long as it needs and no longer. The cold reader's "could not follow" list becomes the picture's job: every line it flags gets a cue that shows what the words leave abstract.
3. **A new picture on each new idea**, every 1.5 to 4 seconds while the voice talks. `max_hold_s` in `design.json` (4 s by default) is enforced on the cue sheet and again on the rendered pixels.
4. **Build rather than replace.** One diagram that grows piece by piece in speaking order reads as one film; a string of separately made shots shows its seams. Most cues add to or change what is already on screen.
5. **Draw what the words name, on the word.** Labels say the word being spoken; numbers show their real value (1/16 in is 1.6 mm). Time everything from cue ids and phrases (`VLF.when`, `VLF.at`), never from typed seconds.
6. **One design system.** A palette where each colour means one thing, two type sizes, no visible text under 30 px at 1080p, high contrast against the stage. Check legibility at phone size on the contact sheet.
7. **A small cast.** Two to five recurring drawn characters or objects, listed in `_shared/cast.md` with what each stands for and how it moves. Eyes, mouths and posture carry reactions cheaply; reactions follow causes on screen, and nothing moves without something touching or driving it.
8. **An art style code draws well.** Flat shapes, icons, diagrams, simple faces. No limbs, walking, cloth or physics that would need hand animation to look right.
9. **Motion with intent.** Arrivals overshoot (`outBack`, springs), departures ease out quickly, loops are steady; two-part actions take two speeds. One easing everywhere is a tell.
10. **Orientation.** Chapters in a tracker, captions with the spoken word lit, and a "you are here" device whenever the film moves between places.
11. **Pauses are payoffs.** A gap in the voice gets the motion it was left for (the jet hits the water, the gauge settles), or a `hold` with its reason.

## Where people come in

Every check above runs without Derek. The cheapest place for his eye is the storyboard sheet (`04_scenes/stills/sheet.png`), one image that shows every cue before the full render; show it to him alongside the work and keep going rather than waiting on it. The films that go to him are rendered, checked, and watched once through by the agent first.

## Commands

All run from anywhere; paths are the film folder unless noted.

```sh
voice-led-film new FILM --title "..."                 # skeleton + kit; --kit-only refreshes kit.js/kit.css/stage.html
voice-led-film words FILM/01_voice/voice.wav -o FILM/02_words/words.json --script FILM/01_voice/script.md --fix-from-script
voice-led-film words --import whisper.json -o FILM/02_words/words.json --script FILM/01_voice/script.md
voice-led-film beats FILM/02_words/words.json -o FILM/03_cues/beats.json   # phrase skeleton for the cue sheet
voice-led-film check FILM                             # the cue sheet; writes 03_cues/check.md with the storyboard table
voice-led-film serve FILM                             # live preview with sound: open the printed ?play link
voice-led-film stills FILM [--at mid|cues|1.5,3.2]    # stills, metrics.json, sheet.png, 04_scenes/check.md
voice-led-film render FILM [--draft] [--start S --end S]   # film.mp4, captions.vtt, chapters.txt, cadence/, 05_render/check.md
```

`words` transcribes with `modal-whisper` (word timestamps) unless given `--import`. `render` needs Node 22+, Chrome (or `VLF_CHROME`) and `ffmpeg`, and runs `visual-proof cadence` on the result with the caption band masked. Exit codes: `0` pass, `1` usage or input error, `2` a check failed (its `check.md` says why).

## The kit

`stage.html` loads `../_shared/design.json`, `../02_words/words.json`, `../03_cues/cues.json`, then `kit.js`, then the film's scripts (`design.json` `scripts`, default `scenes.js`). A scene is `VLF.scene(id, {from, to, enter}, build)`; `build(root)` makes elements once and returns `draw(t)`, which sets everything from `t` alone, so a preview, a still and a rendered frame at one time are the same picture. The helpers document themselves at the top of each function in `kit.js`:

- time: `VLF.when(cueIdOrPhraseOrSeconds)`, `VLF.at(phrase, after)`, `VLF.end(phrase, after)`, `VLF.cue(id)`
- drawing: `VLF.svgLayer(root)`, `VLF.s(tag, attrs, parent)`, `VLF.el(tag, attrs, parent)`
- motion: `VLF.show(el, t, {at, dur, from, ease, out, to, origin})`, `VLF.place`, `VLF.drawOn(path, t, at, dur)`, `VLF.type`, `VLF.count`, `VLF.spring`, `VLF.ease.*`, `VLF.rand(seed)`, `VLF.blink(t, seed)`
- chrome from `design.json`: captions (`captions`), chapter tracker (`tracker`, chapters from `cues.json`; `hidden` chapters stay off it, a cue's `lights` lights several)
- `data-vlf-transient` on an element keeps text that is deliberately in motion (flying into the tracker) out of the size check

## What it does not do

It draws and times the picture; it does not cut camera footage (Home Soda Machine's `hsm-marketing cut` does), record or master sound (`audio-post`), or generate images or video with a model. Picture-in-picture of a real recording is a scene element like any other.

## Sources

The stage contracts, checks and status-on-disk follow [Interpretable Context Methodology](https://github.com/RinDig/icm-architect) (Van Clief and McDermott, MIT). The craft rules come from studying Jake Van Clief's videos above and from Derek's notes on our own films.
