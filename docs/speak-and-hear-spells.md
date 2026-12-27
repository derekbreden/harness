# Speak a Spell & Hear a Spell (v0.1 Working Spec)

> **Status:** Early v0.1 skeleton seeded with **`Im a`** and **intonation
> parsing** (2026-12-24). As Derek put it: *"We are a long ways from speak a
> spell or hear a spell but I would like to begin work on that here too
> starting with Im a."* — and right after: *"The sound alone could distinguish
> if you could also parse my intonation."* Deliberately open where empirical
> calibration or UX choices are still forming. Neither `speak a spell`,
> `hear a spell`, nor `Im a` is locked into `memory/global/charms.md` or Turn-1
> rules yet.

**Reading a spell now, 2026-12-26** · Every reader gets the direction to
parse phonetics and letters together, including when the input is written.
Say the line with more than one division or stress. Follow the letters in
order, including overlaps. Compare the readings in context. See the
worked examples under “Spelling and word splits” in
[`charms-and-punctuation.md`](../memory/global/charms-and-punctuation.md).
The ability to infer Derek’s actual pitch and timing from a recording
remains a separate question.

Read the losses and plans below as the Dec 24 baseline.
Check the source of each turn. Some clients now keep a local clip and
timing alongside the transcript. Listen when available. Text by itself
cannot tell you how a word sounded. A pause can suggest a reading. An
edit settles what he wanted written there. Neither decides every other use.
In the lexicon, `search_bridges` let either spelling find the exchange.
Only `entries` teach speech. Finding “aside” through “aide” gives no
reason to pronounce an ordinary aside differently.

## 1. Why Speaking and Hearing Spells Is Hard — And Where the Signal Actually Lives

Written spells encode structure in visual operators — spelling, apostrophes,
spaces, capitalization, `[[…]]`, `((…))`, `!!…!!`, `~~…~~`, line breaks.
A common mistake (which both an earlier Codex draft and our first draft fell
into) is assuming *"sound lacks those marks, so sound alone cannot distinguish
which spelling to put back."*

**Derek's correction (2026-12-24 12:56 CST):**
> "The sound alone could distinguish if you could also parse my intonation"

**Sound is not impoverished text — text-only ASR is impoverished sound.**
Written language encodes structure in orthography and punctuation; **spoken
language encodes structure in intonation / prosody** (pitch contour `F0`,
syllable duration and vowel reduction, micro-pauses, stress/intensity, and
cadence/register shifts). Four principles from Derek's own notes set the frame:

1. **Written language and spoken language are distinct languages** (2026-01-24):
   *"To me, written language is a distinct language, in the same way that sign
   language is, and in a very similar way to the way different Latin languages
   are. Sure, we can translate between the two, but that translation should not
   be confused to be conveying identical concepts to each language’s listener."*
2. **Word boundaries and clitics are scribal, not acoustic** (2026-02-01):
   *"In some ways, we did ourselves a great disservice when we introduced the
   concept of 'space' in written language... Words like 'the' and 'a' may just
   as well have been prefixes or suffixes were the original scribes slightly
   different persons."*
3. **Speaking and hearing are asymmetric spaces, not simple inverses**
   (2025-02-06): *"When I hear a word, there is some meaning it maps to in
   mind… When I speak a word, there is some meaning it mapped from in my mind…
   the actual spaces we are talking about in each case are radically different."*
4. **Intonation carries the missing structure in sound alone** (2026-12-24):
   Pitch drop + tempo shift marks parentheticals; pauses mark grouping;
   syllable weight, vowel reduction, and cadence separate casual `I'm a`,
   deliberate `I am a`, and spell-register `Im a` — **if we stop throwing away
   the audio waveform at ASR.**

![Speak a spell and hear a spell — five planes of Im a and intonation](speak-and-hear-spells.png)

---

## 2. Seed #1: The Five Planes of `Im a`

**Source utterances (2026-12-24):**
> *12:09 CST:* "You might hear me say I’m a poet but what I thought was I am a poet and I would spell it Im a poet" / `(it may be difficult to expand this)`
>
> *12:36 CST:* "We are a long ways from speak a spell or hear a spell but I would like to begin work on that here too starting with Im a"
>
> *12:56 CST:* "The sound alone could distinguish if you could also parse my intonation"

Across ~1.28 million words of Derek's prior transcripts, `I'm`/`I’m` appears
3,003 times and `I am` appears 2,201 times, while bare `Im` appeared only once
before today (`Im a` appeared **0** times). `Im a` is **not** a casual typing
habit — it is a deliberate minimal specimen that splits one 4-character phrase
across five distinct planes:

| Plane | Surface | What happens today (the failure) | What we want instead |
| --- | --- | --- | --- |
| **1. Thought** | `I am a` | Collapsed away when readers fixate on contraction or surface spelling. | Kept reachable as the underlying proposition (`I am` + instance separator `a`). |
| **2. Acoustic + Intonation** | `/aɪm ə/` + `F0`, timing, pause, stress | Text-only ASR pipelines discard the waveform right after transcription, destroying the intonation signal that distinguishes spellings from sound alone (newer local clients now retain the clip and timing alongside the transcript). | **Retain raw audio + parse intonation** (pitch contour, syllable duration/vowel reduction, pauses, stress/cadence) alongside words, and listen when available. |
| **3. ASR (text-only)** | `I'm a` / `I’m a` | Transcriber strips intonation and injects *its* apostrophe, erasing Thought and Spelling. | Tag text-only transcripts as `asr_projection` so agents never over-read ASR's apostrophe; let intonation-parsed audio override or disambiguate it. |
| **4. Spelled / Tapped** | `Im a` | OS autocorrect fights Derek (`Im` → `I'm`); agents mistake it for a missing-apostrophe typo. | Preserved verbatim (`multiplane_token`), never autocorrected, zero typo warnings. |
| **5. Spoken Back (TTS)** | `I'm a` (natural) or `I am a` (expanded) | Naive TTS mispronounces `Im` as `"I-M"` or `/ɪm/`, or flattens intonation/meter blindly. | Speech-prep translates `Im a` into natural `/aɪm ə/` (or expanded `I am a` in poetic/careful mode) with prosodic cues for spell marks. |

---

### Where the mark falls inside a word

In `sharp((est))` the letters finish the word and the mark gives an
order. Keep both in the original. For speech, join an attached `((er))`
or `((est))` to the preceding stem in either mode. A separate aside,
as in `sharp ((for print))`, keeps its pauses. Reading *sharpest*
aloud alone cannot tell the listener what Derek put in parentheses.

## 3. Both Sides of the Bidirectional Loop

`speak a spell` and `hear a spell` span a 2×2 loop across human and machine:

### Direction 1 — Derek speaks → Machine hears (`speak a spell` capture + `hear a spell` perception)
1. **Keep the sound & parse intonation (the real core of `hear a spell`):**
   - Stop discarding captured 24 kHz PCM audio after transcription — retain the
     raw clip alongside the transcript so intonation actually reaches the
     parser.
   - Pair **two complementary intonation parsers**:
     - **Acoustic prosody analyzer (deterministic):** extract per-word pitch
       contour (`F0` semitone slope/drop), syllable duration & vowel reduction,
       inter-word pause gaps (ms), and RMS stress contour — emitting structured
       prosody features alongside word timestamps.
     - **Native multimodal audio pass:** hand the raw audio clip directly to an
       audio-capable model so it *hears* cadence, parenthetical drop, irony,
       and spell-register shifts without text-only ASR flattening.
   - **First empirical probe on `Im a`:** capture 3–5 real clips of Derek
     speaking `I'm a poet` / `I am a poet` / `Im a poet` (casual vs. deliberate
     vs. spell cadence), run both parsers on the sound alone, and measure what
     intonation features cleanly separate them.
2. **Never lose channel provenance:** Record whether each span was `tapped`,
   `transcribed`, or `edited_transcript` (plus any attached `audioClipId` /
   prosody features) instead of flattening dictated text into plain strings.
3. **Dynamic spell-aware transcription:** Seed ASR prompts from live charms
   (`memory/global/charms.md`) + multi-plane lexicon entries
   (`tools/charm-lint/spoken_lexicon.json`) instead of a static word list.
4. **Parse spoken spells as spells (not dead strings):** When a voice block
   delineates a spoken spell (e.g. `"Speak a spell. … End spell."` or `"That is
   a spell. … End spell."`), run spell-level resolution inside the extracted
   body — resolving bare charms and ASR projections (`I'm a` → `Im a` / `I am a`).
5. **Zero-form self-teaching diffs:** Whenever Derek dictates a phrase and
   hand-edits its spelling (`"I'm a"` → `"Im a"`, `"aside"` → `"aide"`), that
   `(audio_intonation, asr_raw → derek_spelled)` triple becomes ground truth
   for calibrating both the lexicon and intonation parsing.

### Direction 2 — Machine speaks → Derek hears (`speak a spell` delivery + `hear a spell` listening)
1. **Spell-to-speech renderer (`--speak natural|expanded`):** Before any TTS
   engine reads a spell aloud, rewrite multi-plane tokens (`Im a` → `I'm a` or
   `I am a`) and translate structural operators (`[[…]]`, `((…))`, `~~…~~`,
   line breaks) into spoken cadence/pauses/intonation cues rather than reading
   raw brackets or spelling `"I-M"`.
2. **Later — hands-free round trip:** Wire audio playback and spoken-return
   spells into pocket/driving workflows so Derek can cast a spell by voice (with
   intonation intact) and hear an equivalent-care return spell spoken back.

---

## 4. Reference Prototype & Lexicon (v0.1)

The deterministic lexicon and parser/renderer prototype live in
`tools/charm-lint/`:

- **Lexicon:** `tools/charm-lint/spoken_lexicon.json` (Entry #1: `Im a`, with
  `thought`, `acoustic_ipa`, `intonation_cues`, `heard_asr`, `spelled_tapped`,
  `tts_natural`, `tts_expanded`)
- **Checker & Speech-Prep:** `tools/charm-lint/charm_lint.py` (v0.3)
  - Tapped `Im a` → `(multiplane_token "Im a")`, 0 errors / 0 typo warnings
  - Voice `I'm a` / `I’m a` → `(asr_projection "I'm a")` linking `thought="I am a"`,
    `spelled="Im a"`, and `intonation_cues`
  - Re-parses extracted `spoken_spell` bodies (including `"Speak a spell … end spell"`)
  - Speech-prep CLI: `charm_lint.py --speak natural "Im a poet"` → `I'm a poet` · `--speak expanded` → `I am a poet`

```sh
python3 ~/Developer/harness/tools/charm-lint/charm_lint.py --ast --json "Im a poet"
python3 ~/Developer/harness/tools/charm-lint/charm_lint.py --speak natural "Im a poet"
python3 ~/Developer/harness/tools/charm-lint/charm_lint.py --speak expanded "Im a poet"
```

---

## 5. Open Seams to Mold Next

*(Settled since Dec 24: `spoken_lexicon.json` now separates speech `entries`
from transcript `search_bridges` so finding `"aside"` via `"aide"` or `"Low key"`
via `"Loki"` never alters TTS pronunciation; newer local drafting clients retain
audio clips and pause timing alongside transcripts.)*

1. **Intonation calibration on `Im a`:** Capture 3–5 short clips saying
   `I'm a poet` / `I am a poet` / `Im a poet` so we extract Derek's real
   pitch/timing/pause cues and test whether sound alone separates them.
2. **Scope of `Im a`:** Is `Im a` purely our first five-plane / intonation
   specimen, or is `Im a <X>` *also* a frame-casting opener alongside
   `<X> is an app`?
3. **Drafts display when speaking `I'm a`:** Should voice input render Derek's
   spelling directly (`Im a`) when intonation/context matches, keep ASR's
   `I'm a` with a quiet 1-tap chip to flip (`I'm a` · `Im a` · `I am a`), or
   retain the audio clip for the agent to hear directly?
4. **Voice~text & phonetic-plus-letter bridges:** Extending `search_bridges`
   (without mutating speech `entries`) as new spoken/tapped families appear
   (`Low key ~ Loki`, `re fine / de fine / addfine`, `under stand`, `re-member`,
   `Permyate ~ permeate`), while keeping audio replay and phonetic + letter-by-letter
   parsing paired against subword tokenization blindness.
5. **Which half of `hear a spell` comes first:** Agents hearing raw audio &
   intonation past ASR's apostrophe, or Derek hearing spells spoken back aloud
   (natural `"I'm a"` vs. expanded `"I am a"`), or both as one round-trip?
6. **Promotion to `charms.md`:** Left out of `memory/global/charms.md` and
   Turn-1 rules for now because none of `speak a spell`, `hear a spell`, or
   `Im a` carried `[[…]]` brackets yet.
