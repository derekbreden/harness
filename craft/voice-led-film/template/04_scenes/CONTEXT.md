# 04_scenes: the picture in code

One job: draw what each cue says, on its word.

## Inputs
- Working: `../03_cues/cues.json`, `../02_words/words.json`
- Reference: `../_shared/design.json`, `../_shared/cast.md`, `kit.js` (each helper documents itself)

Do NOT load: `../05_render/`, other films.

## Process
1. Write `scenes.js` (split into more files listed in `design.json` `scripts` as it grows). `VLF.scene(id, {from, to}, build)`: `build(root)` makes the elements once and returns `draw(t)`, which sets every one of them from `t` alone.
2. Time everything from the cue sheet and the words (`VLF.when("cue-id")`, `VLF.at("phrase", after)`), never from typed seconds.
3. Watch it with sound: `voice-led-film serve .` and open the `?play` link it prints.
4. `voice-led-film stills .`, then look at `stills/sheet.png`: does each still show what its cue says, readable at phone size?

## Outputs
- `scenes.js`, `film.css`, `stills/` (`still-NNN.png`, `metrics.json`, `sheet.png`)

## Check
`voice-led-film stills .` writes `check.md`: no visible text under `type.min_px` and nothing outside the safe area. Then a person or a model compares `stills/sheet.png` with the cue sheet and notes what it saw below the first line.
