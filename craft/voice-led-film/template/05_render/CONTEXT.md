# 05_render: the film

One job: render every frame on the sound's clock and prove the result.

## Inputs
- Working: the whole film folder.

## Process
1. From the film folder: `voice-led-film render .` (`--draft` for a quick look; `--start`/`--end` for one stretch).
2. Watch `film.mp4` once with sound, start to finish.

## Outputs
- `film.mp4`, `captions.vtt`, `chapters.txt`, `cadence/cadence.png`

## Check
`voice-led-film render .` writes `check.md`: `visual-proof cadence` finds no stretch with nothing new longer than the limit, and no text renders under the floor. The full watch is the last part of the check: write what you saw below the first line.
