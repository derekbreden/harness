# {{title}}

A voice-led film: the finished voice sets the clock, and every picture is drawn in code to land on its words.

| Path | Holds |
| --- | --- |
| [CONTEXT.md](CONTEXT.md) | the pipeline on one screen |
| `_shared/` | the factory: `design.json` (colour, type, sizes, cadence) and `cast.md` (who appears, what each stands for) |
| `01_voice/` | brief, script, the finished voice |
| `02_words/` | word timings |
| `03_cues/` | the cue sheet: what appears on which word |
| `04_scenes/` | the picture in code, its stills and their check |
| `05_render/` | the film, captions, chapters, cadence |

Status is what exists: a stage is done when its output is there and its `check.md` starts with `pass`.
Start at the first stage without a passing `check.md`, and stop at its check.
The method and the commands are in the `voice-led-film` skill.
