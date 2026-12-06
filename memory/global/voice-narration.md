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

**Directing & mastering notes (verified 2026-12-05):**
- Direct performance shifts using inline `Eleven v4` `[audio tags]` between sentences (e.g., `[warm, conversational]`, `[wryly amused]`, `[soft sigh]`, `[leaning in, inviting]`, `[warm, quiet satisfaction]`).
- Long single-shot `Eleven v4` generations (>1,500 characters) can silently truncate around ~74 seconds — run Whisper word-level verification on every raw take, and split long scripts at natural scene boundaries or patch with an RMS-matched pickup.
- Align narration to picture clocks by inserting silence between clauses rather than time-stretching speech, guarding cuts with post-word RMS silence detection so trailing syllables never split.
- Master finished narration mixes to `-16.0 LUFS` / `<= -1.8 dBTP` with subtle vocal EQ/leveling, light early-reflection room space, and gentle score ducking (`~ -2.4 dB`) under speech, then audition the rendered audio directly before shipping.
- API `output_format` caps by ElevenLabs plan: Starter (`$6/mo`) caps at `mp3_44100_128`; Creator (`$22/mo`) unlocks `mp3_44100_192`; uncompressed `pcm_44100` starts at Pro (`$99/mo`).
- Store and invoke the ElevenLabs API key via [[lockbox-secrets]] (`lockbox set elevenlabs` / `lockbox run -e elevenlabs -- ...`, mapping to `ELEVENLABS_API_KEY`).
