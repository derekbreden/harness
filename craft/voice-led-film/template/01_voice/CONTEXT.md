# 01_voice: the finished performance

One job: settle what is said, and get it said once, finished.

## Inputs
- Reference: `../_shared/cast.md`
- Working: the person's own recording when there is one, else the script voiced in one take with `audio-post`.

## Process
1. Write `brief.md`: who watches, the one thing they should come away knowing, and the length the idea earns. A 30-second idea makes a 30-second film.
2. Write `script.md` as it will be spoken: short sentences, concrete nouns, one idea each. Performance notes go in [brackets].
3. Get the voice. A real recording of the person beats any synthetic read: their words, their stumbles cut, their opinions. A synthetic voice is recorded as one whole take with `audio-post`, never spliced.
4. Put the finished sound at `voice.wav`, or the full mix at `mix.wav` and point `../03_cues/cues.json` `audio` at it.

## Outputs
- `brief.md`, `script.md`, `voice.wav` (or `mix.wav`)

## Check
A cold reader (a fresh model, or a person, given only `script.md`) writes in `check.md` the one thing the film says and any line that reads as filler. If that is not the claim in `brief.md`, or filler is found, fix the script before recording. First line `pass` or `fail: <why>`.
