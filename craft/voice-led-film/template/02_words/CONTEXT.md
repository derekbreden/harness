# 02_words: word timings

One job: time every spoken word on the finished sound's clock.

## Inputs
- Working: `../01_voice/voice.wav` (or `mix.wav`), `../01_voice/script.md`

Do NOT load: the scenes or the design.

## Process
1. From the film folder: `voice-led-film words 01_voice/voice.wav -o 02_words/words.json --script 01_voice/script.md --fix-from-script`. With existing Whisper JSON, pass `--import <file>` instead of transcribing.
2. Read the differences listed in `check.md`. A wrong word here becomes a wrong caption and a cue that lands late.

## Outputs
- `words.json`: `[{word, start, end}]`, seconds on the sound's clock.

## Check
`voice-led-film words` writes `check.md`: `pass` when the words match the script at 97% or better.
