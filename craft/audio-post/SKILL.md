---
name: audio-post
description: ElevenLabs text-to-speech capture, phrase slicing, take audit, constant-gain loudness mastering, and loudness/peak/silence QA; use when making or checking narration or dialogue audio and MP4 mixes.
---

# Audio Post-Production & QA (`audio-post`)

Shared audio toolkit (`~/Developer/harness/craft/audio-post/audio-post`) running on `video-python` + `ffmpeg`/`ffprobe`, plus `lockbox` and `modal-whisper` for capture.

A script can use the same code as the CLI: run it with `video-python` and this module's `src` on `PYTHONPATH` (`PYTHONPATH=~/Developer/harness/craft/audio-post/src video-python your_script.py`), then `import harness_audio`. The shortbigwords film's audio scripts do.

## Where the defaults come from

Every default is one film's spec, not a standard: the shortbigwords film master (`shortbigwords/film/master_audio.py`). A project with its own mastering spec passes its own targets on the command line and records them next to its pipeline.

| Default | Source |
| --- | --- |
| `-16.0 LUFS`; true peak target `-2.0`, gate `<= -1.75 dBTP`; no digital silence inside the programme | shortbigwords film master |
| `-53 dBFS` room tone (`90–3200 Hz`), `-27.5 dB` early reflections, `-2.8 dB` score duck, cuts `<= -48 dBFS` | shortbigwords film master |
| Loudness tolerance (`±0.6 LU` verify, `0.5 LU` master), what counts as silence (`< -75 dBFS` for `>= 250 ms`), phase `>= +0.70`, fold-down `<= 0.6 dB`, phone presence `>= -12 dB`, phone SNR `>= +6 dB` | none: starting points, set them per project |

## Rules

- **Whole-script single takes only:** Never splice isolated pickup calls into a speaker's performance — separate TTS calls shift virtual mic distance and room acoustics. Each stream opens with a throwaway warm-up turn (`_warmup_*`) that is discarded on slice; re-record the whole stream when a line changes. Split into acts only before `eleven_v4`'s `1,400`-char / `70s` warning ceiling.
- **Natural `1.000x` speech speed:** Fit picture clocks by adjusting pauses between phrases, never time-stretching dialogue.
- **Constant-gain mastering:** No dynamic AGC `loudnorm`. One constant `volume` shift; a peak-only limiter engages only when peaks would pass the ceiling, and the result says so (`limiter_engaged`, `constant_gain_only`).
- **No digital silence unless scripted:** The shortbigwords film lays a continuous stereo-decorrelated room-tone bed across the timeline (`master --voice` does the same), so a silent span there is a hole and `verify` fails it. A film with scripted silent beats passes `--allow-digital-silence`, which reports the same spans without failing.

## Multi-Pass Procedure

### Pass 1 — Single-Take Capture (`record`, paid)

A capture is a paid ElevenLabs call that the caller wraps explicitly. Dry-run first: it is free and prints the cast, the injected warm-up, the char/duration ceilings and the billable characters.

```sh
audio-post record script.json -o out/takes --dry-run
lockbox run -e elevenlabs -- audio-post record script.json -o out/takes --takes 2
```

Without `ELEVENLABS_API_KEY` in the environment nothing is recorded: the command prints the wrapped form and exits `2`. Each take bills the whole script again; more than `3` takes needs `--allow-extra-takes`.

`script.json` is `{"streams": {"<stream>": [turn, ...]}}`, or `{"turns": [turn, ...]}` for one stream named `main`. A turn is `{"id": "p01", "speaker": "narrator", "text": "[warm] First line."}`; `speaker` defaults to `narrator` (Roger). Other voices go in `"cast": {"<speaker>": {"name": "...", "voice_id": "..."}}`. Optional top-level `model_id` (`eleven_v4`) and `output_format` (`mp3_44100_192`).

Artifacts per take: `<stream>_t<n>.mp3`, 48 kHz f32 mono `<stream>_t<n>.wav` (`soxr:precision=28`), Whisper word JSON `<stream>_t<n>.json` (via `modal-whisper`), `<stream>_t<n>.meta.json`, and `provenance.json` with SHA-256 hashes, rewritten after every take. Exit `1` means a take was recorded but its word alignment failed.

### Pass 2 — Zero-Stretch Valley Slicing (`slice`)

Slice phrases from Whisper word spans with delayed final-plosive (`/t/k/p/d/b/g/`) protection and a hard `<= -48 dBFS` hot-cut assertion:

```sh
audio-post slice out/takes/narrator_t1.wav \
  --whisper out/takes/narrator_t1.json \
  --specs specs.json \
  -o out/clips --calibrate
```

`specs.json` lists the phrases in spoken order: a list, an object with `specs`, or a take's `*.meta.json`. A phrase is `{"id": "p01", "speaker": "narrator", "text": "First line."}`. `text` must start and end on its own words in the transcript; if it does not, `slice` names the phrase and the transcript words it found and exits `1` instead of cutting the wrong audio. For a sound Whisper cannot spell, give the phrase explicit `"ws"`/`"we"` word indices. Optional keys: `warmup` (discarded), `keep_breath`, `cut_after_sec`, `start_sec`, `end_sec`.

### Pass 3 — Speaker & Take Consistency Audit (`audit`)

Generate per-speaker back-to-back ear reels (`reel_<speaker>.mp3`) and check single-take provenance, F0 pitch-ladder ordering, room tilt, and adjacent-turn loudness deltas:

```sh
audio-post audit out/clips/clips_manifest.json -o out/audit --pitch-ladder narrator,older,younger
```

Clips with no take name cannot prove a single take: `single_take_ok` is `null` and the audit is `WARN`. Listen to every `reel_<speaker>.mp3` back-to-back to catch mic-distance shifts or unnatural cadence before mixing.

### Pass 4 — Constant-Gain 24-Bit Mastering (`master`)

Inspect presets (`audio-post presets -v`), then master dry stems or an assembled stereo premix:

```sh
audio-post master --voice out/voice.wav --preset roger-baritone --score out/score.wav -o out/mix-master.wav
# Or linear-master an existing stereo premix, with a project's own targets:
audio-post master --premix out/premix.wav -o out/mix-master.wav --target-lufs -16 --target-tp -2
```

If the result lands more than `--lufs-tol` (`0.5 LU`) from the target, or over the true-peak ceiling, `master` exits `1` and writes no file.

### Pass 5 — Loudness, Peak, Silence & Phone-Speaker QA (`verify`)

Run on the mastered WAV or the final muxed MP4, with the project's targets:

```sh
audio-post verify out/final.mp4 -o out/qa --phone-preview
# A film with scripted silent beats and its own targets:
audio-post verify out/final.mp4 -o out/qa --target-lufs -17 --max-tp -1.4 --allow-digital-silence
# Optional voice/bed phone-band SNR check:
audio-post verify out/mix-master.wav -o out/qa --voice-stem out/voice.wav --bed-stem out/bed.wav --phone-preview
```

## Verification Gates

`verify` writes `out/qa/audio_qa.json` and `out/qa/audio_diagnostics.png`. Exit `0` = every gate `PASS` or `WARN`; exit `1` = any `FAIL` (or any `WARN` with `--fail-on-warn`); `audit` uses the same codes.

| Gate | Default | Status |
| --- | --- | --- |
| Integrated loudness | `-16.0 ± 0.6 LUFS` (`--target-lufs`, `--lufs-tol`) | `PASS` / `FAIL` |
| True peak | `<= -1.75 dBTP` (`--max-tp`) | `PASS` / `FAIL` |
| Digital silence | no span `< -75 dBFS` for `>= 250 ms` inside the programme, in both channels or either one (`--black-thresh`, `--black-ms`) | `FAIL` with each span's time and channel; `WARN` with `--allow-digital-silence` |
| Mono compatibility | `L·R / (‖L‖‖R‖) >= +0.70`; fold-down loss `<= 0.6 dB` | `PASS` / `FAIL` |
| Phone-speaker presence | mono `300–3400 Hz` share `>= -12 dB`; audition `phone_preview.mp3` | `WARN` down to `-16 dB`, then `FAIL` |
| Phone voice-to-bed SNR | `>= +6 dB` (only with both stems) | `WARN` down to `+3 dB`, then `FAIL` |

Hot cuts and splices are checked earlier, not here: `slice` refuses any cut above `-48 dBFS`, and `audit` fails a speaker whose clips come from more than one take or jump in level. `verify` does not look for clicks, hard edits or level jumps inside a finished mix.
