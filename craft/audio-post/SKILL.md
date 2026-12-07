---
name: audio-post
description: Broadcast voice recording, zero-stretch RMS-valley slicing, ear-reel consistency auditing, strictly constant-gain -16 LUFS mastering, and mono phone-speaker QA for narration and dialogue audio/MP4 mixes.
---

# Audio Post-Production & QA (`audio-post`)

Shared broadcast audio toolkit (`~/Developer/harness/craft/audio-post/audio-post`) running on `video-python` + `ffmpeg`/`ffprobe` + `lockbox` + `modal-whisper`.

## Architectural Rules

- **Whole-script single takes only:** Never splice isolated pickup calls into a speaker's performance — separate TTS calls shift virtual mic distance and room acoustics. Prefix each stream with a throwaway warm-up turn (`_warmup_*`), discard it on slice, and re-record the whole stream when a line changes. Split into acts only before `eleven_v4`'s `1,400`-char / `70s` warning ceiling.
- **Natural `1.000x` speech speed:** Fit picture clocks by adjusting pauses between phrases, never time-stretching dialogue.
- **Strictly constant-gain mastering:** Never fall back to dynamic AGC `loudnorm` on mixes with intentional quiet pauses; apply a peak-only ceiling limiter only when peaks exceed target headroom, followed by one constant `volume` shift.
- **Zero sterile digital black:** Lay a continuous stereo-decorrelated room-tone bed (`-53 dBFS`, `90–3200 Hz`) across the full timeline.

## Multi-Pass Procedure

### Pass 1 — Single-Take Capture (`record`)

Dry-run to verify cast, automatic `_warmup_*` injection, and char/duration ceilings, then record via `lockbox`:

```sh
audio-post record script.json -o out/takes --dry-run
lockbox run -e elevenlabs -- audio-post record script.json -o out/takes --takes 2
```

Artifacts: `<stream>_t<n>.mp3`, 48 kHz f32 mono `<stream>_t<n>.wav` (`soxr:precision=28`), Whisper word JSON, and SHA-256 `provenance.json`.

### Pass 2 — Zero-Stretch Valley Slicing (`slice`)

Slice phrases from Whisper word spans with delayed final-plosive (`/t/k/p/d/b/g/`) protection and a hard `<= -48 dBFS` hot-cut assertion:

```sh
audio-post slice out/takes/narrator_t1.wav \
  --whisper out/takes/narrator_t1.json \
  --specs specs.json \
  -o out/clips --calibrate
```

### Pass 3 — Speaker & Take Consistency Audit (`audit`)

Generate per-speaker back-to-back ear reels (`reel_<speaker>.mp3`) and verify single-take provenance, F0 pitch-ladder ordering, room tilt, and adjacent-turn loudness deltas:

```sh
audio-post audit out/clips/clips_manifest.json -o out/audit --pitch-ladder narrator,older,younger
```

Listen to every generated `reel_<speaker>.mp3` back-to-back to catch mic-distance shifts or unnatural cadence before mixing.

### Pass 4 — Strictly Linear 24-Bit Mastering (`master`)

Inspect presets (`audio-post presets -v`), then master either dry stems or an assembled stereo premix to `-16.0 LUFS` / `<= -2.0 dBTP`:

```sh
audio-post master --voice out/voice.wav --preset roger-baritone --score out/score.wav -o out/mix-master.wav
# Or linear-master an existing stereo premix:
audio-post master --premix out/premix.wav -o out/mix-master.wav
```

### Pass 5 — Broadcast & Phone-Speaker QA Gate (`verify`)

Run zero-coupling verification on the mastered WAV or final muxed MP4:

```sh
audio-post verify out/final.mp4 -o out/qa --phone-preview
# Optional voice/bed phone-band SNR check:
audio-post verify out/mix-master.wav -o out/qa --voice-stem out/voice.wav --bed-stem out/bed.wav --phone-preview
```

## Falsifiable Verification Gates

Every release passes all gates in `out/qa/audio_qa.json` (exit code `0`) and visual inspection of `out/qa/audio_diagnostics.png`:

1. **Integrated loudness:** `-16.0 ± 0.6 LUFS` (configurable via `--target-lufs` / `--lufs-tol`).
2. **True peak:** `<= -1.75 dBTP`.
3. **Zero digital-black dropouts:** `0` intervals `< -75 dBFS` lasting `>= 250 ms` inside active program bounds.
4. **Mono phase compatibility:** `L·R / (||L|| ||R||) >= +0.70` and stereo-to-mono fold-down loudness loss `<= 0.6 dB`.
5. **Phone-speaker translation:** Mono 4th-order Butterworth `300–3400 Hz` speech-band presence `>= -12 dB` (and voice-to-bed SNR `>= +6 dB` when stems are passed); audition `phone_preview.mp3`.
6. **Zero hot cuts & zero splices:** All sliced cuts `<= -48 dBFS` RMS; every speaker's clips share one single take in `voice_audit.json`.
