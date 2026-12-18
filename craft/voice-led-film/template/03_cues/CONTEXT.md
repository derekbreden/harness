# 03_cues: what appears on which word

One job: decide every change of picture and pin it to the word it lands on.

## Inputs
- Working: `../02_words/words.json`, `../01_voice/brief.md`
- Reference: `../_shared/cast.md`, `../_shared/design.json`
- Optional skeleton: `voice-led-film beats 02_words/words.json -o 03_cues/beats.json`

## Process
1. Chapters first: the three to six parts a viewer should feel the film move through. They label the tracker.
2. One cue for each phrase that carries a new idea, so a new picture arrives every 1.5 to 4 seconds while the voice talks. `at` is the phrase whose first word the picture lands on; `show` says in one sentence what appears.
3. Build rather than replace: most cues add to or change the picture already on screen, and a diagram grows piece by piece in speaking order.
4. A pause in the voice is room for a payoff: give it the motion it was left for. Mark a deliberate long hold with `"hold": "<why>"`.

## Outputs
- `cues.json`: `{title, audio, start?, end?, chapters: [{id, label}], cues: [{id, at, chapter, show, hold?, lights?}]}`. `at` is a phrase, seconds, or `#<word index>`; `lights` lists chapters to light at once.

## Check
`voice-led-film check .` writes `check.md` with the storyboard table: every cue lands on a word, ids and chapters are sound, and nothing runs past `cadence.max_hold_s` without a new cue.
