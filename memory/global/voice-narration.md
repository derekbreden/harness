---
name: voice-narration
description: Standard narration voice across projects — ElevenLabs Eleven v4 with Roger (1L0ubPimgT4w6tFx3EmH); Jack John as upbeat alt; Fish Audio and Voice Changer STS ruled out
metadata:
  type: feedback
  model: Antigravity, gemini-4-neon, xhigh effort
---

Use **ElevenLabs `Eleven v4`** with **`Roger - Calm, Clear and Neutral`** (`voice_id: 1L0ubPimgT4w6tFx3EmH`) as the default narration voice across projects. **`Jack John - Conversational and Upbeat`** (`Eleven v4`) is an approved brighter/upbeat alternate when a lighter commercial read is wanted.

**Ruled out (2026-12-05 audition on Home Soda Machine films):**
- **Fish Audio (`Drama 3`):** Derek rejected it as inconsistent with rough transitions and an overly chesty/"bass boost" sound. Do not recommend or reach for Fish Audio.
- **ElevenLabs Voice Changer (Speech-to-Speech):** Rejected; inherits flat source cadence and artifacts rather than delivering directed acting.

**Directing & mastering notes (verified 2026-12-05 / 2026-12-06):**
- Direct performance shifts using inline `Eleven v4` `[audio tags]` between sentences (e.g., `[warm, conversational]`, `[wryly amused]`, `[soft sigh]`, `[leaning in, inviting]`, `[warm, quiet satisfaction]`).
- **Whole-script single takes — never splice isolated pickups (Derek feedback, 2026-12-06):** Separate ElevenLabs calls synthesize slightly different virtual room acoustics and microphone distance, making spliced single-line pickups sound like they were recorded in another room. When any line needs redoing, re-record that speaker's (or dialogue cast's) entire script as one unbroken take prefixed by a throwaway warm-up sentence (trimmed on slice to avoid cold-start loudness drops). Only split at major acts when a single script would approach `Eleven v4`'s ~1,500-character / ~74s truncation ceiling.
- **Multi-voice dialogue & consistency auditing:** `POST /v1/text-to-dialogue/with-timestamps` supports `eleven_v4` multi-speaker chemistry natively (returning `voice_segments`), but its timestamps can drift 150–250 ms late relative to the waveform — always slice using `modal-whisper` word spans + acoustic RMS-valley silence guards with a `<= -48 dBFS` hot-cut check so plosives and zero-gap Whisper boundaries never split words. Audit finished stems with isolated per-character back-to-back ear reels plus automated loudness/pitch/room-tilt/speaker-embedding checks.
- Align narration to picture clocks by inserting silence between clauses rather than time-stretching speech, guarding cuts with post-word RMS silence detection so trailing syllables never split.
- Master finished narration mixes to the project's own target (the shortbigwords film: `-16.0 LUFS` / `<= -1.8 dBTP`, the `audio-post` defaults; Home Soda Machine's One Less Errand: `-17 LUFS` / `-1.5 dBTP` in `sound.rs`) with subtle per-role vocal EQ/leveling, light early-reflection room space, and gentle score ducking (`~ -2.4 dB` to `-2.8 dB`) under speech using strictly linear constant-gain loudness matching (avoiding dynamic AGC pumping on silent beats), then audition the rendered audio directly before shipping.
- **Verified API config (2026-12-05, Creator tier active — 127k chars/mo):** `model_id: "eleven_v4"`, `voice_id: "1L0ubPimgT4w6tFx3EmH"` (`Roger - Calm, Clear and Neutral`), `output_format: "mp3_44100_192"`, invoked via [[lockbox-secrets]] (`lockbox run -e elevenlabs -- ...`, injecting `ELEVENLABS_API_KEY`).
