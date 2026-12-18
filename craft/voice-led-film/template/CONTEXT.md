# {{title}}: the pipeline

The voice comes first. Words time it, cues say what appears on which word, scenes draw it, and the render proves it.

| Stage | Job | Check |
| --- | --- | --- |
| [01_voice](01_voice/CONTEXT.md) | brief, script, finished voice | a cold reader states the claim from the script alone |
| [02_words](02_words/CONTEXT.md) | word timings | `voice-led-film words` matches the script |
| [03_cues](03_cues/CONTEXT.md) | what appears on which word | `voice-led-film check` |
| [04_scenes](04_scenes/CONTEXT.md) | the picture in code | `voice-led-film stills`, then a look at `stills/sheet.png` |
| [05_render](05_render/CONTEXT.md) | film, captions, chapters | `voice-led-film render`, then one full watch with sound |

Factory (every run): `_shared/design.json`, `_shared/cast.md`, and the kit copied into `04_scenes/` (`kit.js`, `kit.css`, `stage.html`).
Product (this film): everything else.

Nothing moves on until the stage before it passes its check. Edit a stage's output in place; the next stage reads whatever is there.
