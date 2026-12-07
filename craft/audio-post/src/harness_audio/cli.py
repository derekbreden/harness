"""Command-line router for the shared harness audio-post toolkit."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import sys
import tempfile

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
    from harness_audio.audit import audit_voices
    from harness_audio.dsp import (
        SR,
        VOCAL_PRESETS,
        MasterTargetError,
        active_rms,
        apply_score_ducking,
        apply_studio_er,
        fade_edges,
        linear_master_24bit,
        load_audio_f64,
        polish_vocal,
        synthesize_room_tone,
        write_wav_f32,
    )
    from harness_audio.record import MAX_TAKES, record_script
    from harness_audio.slicer import HotCutError, PhraseAlignmentError, slice_to_dir
    from harness_audio.verify import verify_audio
else:
    from .audit import audit_voices
    from .dsp import (
        SR,
        VOCAL_PRESETS,
        MasterTargetError,
        active_rms,
        apply_score_ducking,
        apply_studio_er,
        fade_edges,
        linear_master_24bit,
        load_audio_f64,
        polish_vocal,
        synthesize_room_tone,
        write_wav_f32,
    )
    from .record import MAX_TAKES, record_script
    from .slicer import HotCutError, PhraseAlignmentError, slice_to_dir
    from .verify import verify_audio

SBW = "shortbigwords film master"

VERIFY_EPILOG = f"""\
where the defaults come from:
  --target-lufs -16.0, --max-tp -1.75 and the rule that a mix holds no digital silence are the
  {SBW}'s spec. They are one film's targets, not a standard: a project with
  its own mastering spec passes its own values, and --allow-digital-silence if it has silent beats.
  --lufs-tol, --black-thresh, --black-ms, --min-phase, --max-mono-delta, --min-phone-presence
  and --min-phone-snr have no source film or recorded standard behind them. They are starting
  points; set them from the project.

statuses:
  integrated_lufs, true_peak, mono_phase, mono_folddown   PASS or FAIL
  digital_black        FAIL with each gap's time and channel; WARN with --allow-digital-silence
  phone_presence       WARN within 4 dB below --min-phone-presence, FAIL beyond
  phone_voice_bed_snr  WARN within 3 dB below --min-phone-snr, FAIL beyond (needs both stems)

exit codes:
  0  every gate PASS, or WARN without --fail-on-warn
  1  any gate FAIL, or any WARN with --fail-on-warn
  2  usage error
"""

MASTER_EPILOG = f"""\
--target-lufs -16.0 and --target-tp -2.0 are the {SBW}'s spec, as are the mix levels used
with --voice (-27.5 dB early reflections, -53 dBFS room tone, -2.8 dB duck, score 19.2 dB under
the voice). Pass the project's own. --lufs-tol 0.5 is a starting point, not a standard.

exit codes: 0 master written; 1 the result missed --target-lufs by more than --lufs-tol or
passed the true-peak ceiling (no file is written); 2 usage error.
"""

RECORD_EPILOG = f"""\
A capture is a paid ElevenLabs call, so the caller wraps it explicitly:
  audio-post record script.json -o out/takes --dry-run        (free: cast, warm-up, billable characters)
  lockbox run -e elevenlabs -- audio-post record script.json -o out/takes
Without ELEVENLABS_API_KEY in the environment nothing is recorded and the exit code is 2.
Each take bills the whole script again; more than {MAX_TAKES} takes needs --allow-extra-takes.
provenance.json is rewritten after every take.

exit codes: 0 recorded (or dry run); 1 a take was recorded but its word alignment failed;
2 nothing recorded (missing key, takes above the cap, bad script).
"""


def _cmd_presets(args: argparse.Namespace) -> int:
    if args.json:
        print(json.dumps(VOCAL_PRESETS, indent=2))
        return 0
    for name, info in VOCAL_PRESETS.items():
        print(f"{name:16s}  {info['description']}")
        if args.verbose:
            print(f"  af: {info['filtergraph']}")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    report = verify_audio(
        args.input,
        args.out_dir,
        voice_stem_path=args.voice_stem,
        bed_stem_path=args.bed_stem,
        phone_preview=args.phone_preview,
        target_lufs=args.target_lufs,
        lufs_tol=args.lufs_tol,
        max_tp_dbtp=args.max_tp,
        min_phase_corr=args.min_phase,
        max_mono_delta_db=args.max_mono_delta,
        black_thresh_dbfs=args.black_thresh,
        black_min_ms=args.black_ms,
        min_phone_presence_db=args.min_phone_presence,
        min_phone_snr_db=args.min_phone_snr,
        allow_digital_silence=args.allow_digital_silence,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        m = report["metrics"]
        print(f"=== AUDIO VERIFY: {report['overall_status']} ({os.path.basename(args.input)}) ===")
        print(
            f"  LUFS={m['integrated_lufs']:.2f}  TP={m['true_peak_dbtp']:.2f} dBTP  LRA={m['lra_lu']:.1f} LU  "
            f"Phase={m['mono_phase_correlation']:+.3f}  MonoDelta={m['mono_folddown_delta_db']:.2f} dB  "
            f"Phone={m['phone']['speech_band_presence_pct']:.1f}% ({m['phone']['speech_band_presence_db']:+.1f} dB)"
        )
        for gname, g in report["gates"].items():
            print(f"  [{g['status']:4s}] {gname:20s} {g['detail']}  (gate: {g['threshold']})")
        print(f"  QA JSON: {report['artifacts']['qa_json']}")
        print(f"  Diagnostics PNG: {report['artifacts']['diagnostics_png']}")
        if report["artifacts"]["phone_preview_mp3"]:
            print(f"  Phone Preview MP3: {report['artifacts']['phone_preview_mp3']}")
    if report["overall_status"] == "FAIL":
        return 1
    if args.fail_on_warn and report["overall_status"] == "WARN":
        return 1
    return 0


def _cmd_master(args: argparse.Namespace) -> int:
    try:
        if args.premix:
            metrics = linear_master_24bit(
                args.premix,
                args.out,
                target_i=args.target_lufs,
                target_tp=args.target_tp,
                limiter_db=args.limiter_db,
                lufs_tol=args.lufs_tol,
            )
        else:
            if not args.voice:
                raise SystemExit("master requires either --premix <wav> or --voice <wav>")
            voice_raw = load_audio_f64(args.voice, sr=SR, stereo=False)
            voice_pol = polish_vocal(voice_raw, preset=args.preset, sr=SR) if args.preset != "none" else voice_raw
            v_rms = active_rms(voice_pol, sr=SR)
            target_v = 10.0 ** (-19.5 / 20.0)
            voice_pol = voice_pol * (target_v / (v_rms + 1e-12))
            v_pk = float(np.max(np.abs(voice_pol)) + 1e-9)
            if v_pk > 10.0 ** (-2.0 / 20.0):
                voice_pol *= (10.0 ** (-2.0 / 20.0)) / v_pk

            n = len(voice_pol)
            if args.no_er:
                bus = np.stack([voice_pol, voice_pol], axis=1)
            else:
                bus = apply_studio_er(voice_pol, wet_db=args.er_wet_db, sr=SR)

            if not args.no_room_tone:
                bus = bus + synthesize_room_tone(n, level_dbfs=args.room_tone_db, sr=SR)

            if args.score:
                score_raw = load_audio_f64(args.score, sr=SR, stereo=True)
                if len(score_raw) < n:
                    score_raw = np.pad(score_raw, ((0, n - len(score_raw)), (0, 0)))
                else:
                    score_raw = score_raw[:n]
                score_ducked = apply_score_ducking(score_raw, voice_pol, duck_db=args.duck_db, sr=SR)
                target_m = 10.0 ** ((-19.5 + args.score_rel_db) / 20.0)
                score_ducked *= target_m / (active_rms(score_ducked, sr=SR) + 1e-12)
                bus = bus + score_ducked

            bus = fade_edges(bus, fi_s=0.10, fo_s=0.40, sr=SR)
            with tempfile.TemporaryDirectory(prefix="harness_premix_") as td:
                pm_wav = os.path.join(td, "premix.wav")
                write_wav_f32(pm_wav, bus, sr=SR)
                metrics = linear_master_24bit(
                    pm_wav,
                    args.out,
                    target_i=args.target_lufs,
                    target_tp=args.target_tp,
                    limiter_db=args.limiter_db,
                    lufs_tol=args.lufs_tol,
                )
    except MasterTargetError as exc:
        print(f"audio-post master: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(metrics, indent=2))
    return 0


def _cmd_audit(args: argparse.Namespace) -> int:
    ladder = [s.strip() for s in args.pitch_ladder.split(",") if s.strip()] if args.pitch_ladder else None
    soft_ids = {s.strip() for s in args.soft_ids.split(",") if s.strip()} if args.soft_ids else set()
    report = audit_voices(
        args.source,
        args.out_dir,
        audio_path=args.audio,
        pitch_ladder=ladder,
        soft_ids=soft_ids,
        enforce_single_take=not args.allow_multi_take,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"=== VOICE CONSISTENCY AUDIT: {report['overall_status']} ===")
        print("  Summary:", report["summary"])
        pl = report["pitch_ladder"]
        if pl["checked"]:
            print(f"  Pitch ladder: {'PASS' if pl['passed'] else 'FAIL'} ({pl['detail']})")
        elif pl.get("detail"):
            print(f"  Pitch ladder: {pl['detail']}")
        for note in report.get("provenance_notes", []):
            print(f"  [WARN] {note}")
        for spk, b in report["baselines"].items():
            single = "unknown" if b["single_take_ok"] is None else b["single_take_ok"]
            print(
                f"  {spk:10s} n={b['count']:2d} single_take={single} "
                f"RMS={b['median_rms_db']:.2f}±{b['rms_std_db']:.2f} F0={b['median_f0_hz']:.1f}Hz tilt={b['median_room_tilt_db']:+.1f}dB"
            )
        for spk, r in report["reels"].items():
            print(f"  Ear reel [{spk}]: {r['mp3']} ({r['dur']}s)")
    if report["overall_status"] == "FAIL":
        return 1
    if args.fail_on_warn and report["overall_status"] == "WARN":
        return 1
    return 0


def _cmd_slice(args: argparse.Namespace) -> int:
    try:
        manifest = slice_to_dir(
            args.audio,
            args.whisper,
            args.specs,
            args.out_dir,
            max_cut_rms_db=args.max_cut_rms,
            calibrate=args.calibrate,
            target_anchor_db=args.target_anchor_db,
            take_name=args.take_name or "",
        )
    except (HotCutError, PhraseAlignmentError) as exc:
        print(f"audio-post slice: {exc}", file=sys.stderr)
        return 1
    print(f"Sliced {len(manifest['clips'])} clips -> {args.out_dir} (1.000x natural speed, max cut <= {args.max_cut_rms} dBFS)")
    return 0


def _cmd_record(args: argparse.Namespace) -> int:
    if not args.dry_run and not os.environ.get("ELEVENLABS_API_KEY", "").strip():
        wrapped = shlex.join(["lockbox", "run", "-e", "elevenlabs", "--", "audio-post", *args.raw_argv])
        print(
            "audio-post record: ELEVENLABS_API_KEY is not in the environment, so nothing was recorded.\n"
            "A capture is a paid ElevenLabs call that the caller wraps explicitly:\n"
            f"  {wrapped}\n"
            "Add --dry-run first to see the cast, the warm-up line and the billable characters for free.",
            file=sys.stderr,
        )
        return 2

    try:
        res = record_script(
            args.script,
            args.out_dir,
            stream_filter=args.stream,
            takes=args.takes,
            add_warmup=not args.no_warmup,
            run_whisper=not args.no_whisper,
            dry_run=args.dry_run,
            allow_extra_takes=args.allow_extra_takes,
        )
    except ValueError as exc:
        print(f"audio-post record: {exc}", file=sys.stderr)
        return 2
    for w in res["warnings"]:
        print(f"WARNING: {w}", file=sys.stderr)
    print(json.dumps(res, indent=2))
    return 1 if any(t.get("whisper_error") for t in res["takes"]) else 0


def build_parser() -> argparse.ArgumentParser:
    raw = argparse.RawDescriptionHelpFormatter
    ap = argparse.ArgumentParser(prog="audio-post", description="Shared broadcast audio post-production & QA toolkit.")
    sub = ap.add_subparsers(dest="command", required=True)

    p_pre = sub.add_parser("presets", help="List named vocal EQ presets.")
    p_pre.add_argument("--json", action="store_true")
    p_pre.add_argument("-v", "--verbose", action="store_true")
    p_pre.set_defaults(func=_cmd_presets)

    p_ver = sub.add_parser(
        "verify",
        help="Run loudness, true-peak, silence, mono and phone-speaker QA on any audio or MP4 file.",
        epilog=VERIFY_EPILOG,
        formatter_class=raw,
    )
    p_ver.add_argument("input", help="Path to audio (WAV/MP3/M4A/FLAC) or MP4 video file.")
    p_ver.add_argument("-o", "--out-dir", required=True, help="Directory for audio_qa.json, PNG, and optional phone preview.")
    p_ver.add_argument("--voice-stem", help="Optional voice stem WAV for phone-band voice-to-bed SNR.")
    p_ver.add_argument("--bed-stem", help="Optional music/bed stem WAV for phone-band voice-to-bed SNR.")
    p_ver.add_argument("--phone-preview", action="store_true", help="Export mono 300-3400 Hz phone_preview.mp3.")
    p_ver.add_argument("--target-lufs", type=float, default=-16.0, help=f"Integrated loudness target (default -16.0: {SBW}).")
    p_ver.add_argument("--lufs-tol", type=float, default=0.6, help="Allowed distance from the target in LU (default 0.6: starting point).")
    p_ver.add_argument("--max-tp", type=float, default=-1.75, help=f"True-peak ceiling in dBTP (default -1.75: {SBW}).")
    p_ver.add_argument("--min-phase", type=float, default=0.70, help="Minimum L/R correlation (default 0.70: starting point).")
    p_ver.add_argument("--max-mono-delta", type=float, default=0.6, help="Maximum mono fold-down loss in dB (default 0.6: starting point).")
    p_ver.add_argument("--black-thresh", type=float, default=-75.0, help="Level counted as digital silence, dBFS (default -75: starting point).")
    p_ver.add_argument("--black-ms", type=float, default=250.0, help="Shortest silence reported, ms (default 250: starting point).")
    p_ver.add_argument(
        "--allow-digital-silence",
        action="store_true",
        help="Report digital silence inside the programme as WARN instead of FAIL, for a film with scripted silent beats.",
    )
    p_ver.add_argument("--min-phone-presence", type=float, default=-12.0, help="Minimum share of energy in 300-3400 Hz, dB (default -12: starting point).")
    p_ver.add_argument("--min-phone-snr", type=float, default=6.0, help="Minimum phone-band voice-to-bed SNR, dB (default 6: starting point).")
    p_ver.add_argument("--fail-on-warn", action="store_true", help="Exit 1 when any gate is WARN.")
    p_ver.add_argument("--json", action="store_true")
    p_ver.set_defaults(func=_cmd_verify)

    p_mas = sub.add_parser(
        "master",
        help="Master a premix, or assemble voice + room tone + ducked score, to a 24-bit constant-gain master.",
        epilog=MASTER_EPILOG,
        formatter_class=raw,
    )
    p_mas.add_argument("--premix", help="Existing stereo premix WAV to strictly linear-master.")
    p_mas.add_argument("--voice", help="Dry mono voice stem WAV.")
    p_mas.add_argument("--preset", default="roger-baritone", choices=[*sorted(VOCAL_PRESETS), "none"])
    p_mas.add_argument("--score", help="Optional stereo music bed WAV (band-limited 40-7300 Hz + ducked).")
    p_mas.add_argument("--duck-db", type=float, default=-2.8)
    p_mas.add_argument("--score-rel-db", type=float, default=-19.2)
    p_mas.add_argument("--er-wet-db", type=float, default=-27.5)
    p_mas.add_argument("--no-er", action="store_true")
    p_mas.add_argument("--room-tone-db", type=float, default=-53.0)
    p_mas.add_argument("--no-room-tone", action="store_true")
    p_mas.add_argument("--target-lufs", type=float, default=-16.0, help=f"Integrated loudness target (default -16.0: {SBW}).")
    p_mas.add_argument("--target-tp", type=float, default=-2.0, help=f"True-peak ceiling in dBTP (default -2.0: {SBW}).")
    p_mas.add_argument("--lufs-tol", type=float, default=0.5, help="Fail when the master lands further than this from the target, LU (default 0.5: starting point).")
    p_mas.add_argument("--limiter-db", type=float, default=None, help="Force the peak limiter ceiling in dBFS (default: only when peaks need it).")
    p_mas.add_argument("-o", "--out", required=True, help="Output 24-bit mastered WAV path.")
    p_mas.set_defaults(func=_cmd_master)

    p_aud = sub.add_parser(
        "audit",
        help="Audit speaker/take consistency and generate per-speaker ear reels.",
        epilog="exit codes: 0 PASS or WARN; 1 any FAIL (or any WARN with --fail-on-warn); 2 usage error.",
    )
    p_aud.add_argument("source", help="Clips manifest JSON or directory of audio clips.")
    p_aud.add_argument("-o", "--out-dir", required=True)
    p_aud.add_argument("--audio", help="Optional assembled voice stem WAV when source is a timing manifest.")
    p_aud.add_argument("--pitch-ladder", help="Comma-separated speaker order expected to rise in median F0.")
    p_aud.add_argument("--soft-ids", help="Comma-separated clip IDs allowed to sit quieter (whispers/SFX).")
    p_aud.add_argument("--allow-multi-take", action="store_true")
    p_aud.add_argument("--fail-on-warn", action="store_true", help="Exit 1 when the audit is WARN.")
    p_aud.add_argument("--json", action="store_true")
    p_aud.set_defaults(func=_cmd_audit)

    p_sli = sub.add_parser(
        "slice",
        help="Slice a single-take WAV cleanly using Whisper spans + RMS-valley guards.",
        epilog="exit codes: 0 clips written; 1 a phrase did not line up with the transcript or a cut landed on speech; 2 usage error.",
    )
    p_sli.add_argument("audio", help="Input single-take WAV.")
    p_sli.add_argument("--whisper", required=True, help="Whisper JSON with word timestamps.")
    p_sli.add_argument("--specs", required=True, help="Phrase specs JSON: a list, or an object with 'specs' or 'turns' (a record *.meta.json works).")
    p_sli.add_argument("-o", "--out-dir", required=True)
    p_sli.add_argument("--max-cut-rms", type=float, default=-48.0, help=f"Loudest level a cut may land on, dBFS (default -48: {SBW}).")
    p_sli.add_argument("--calibrate", action="store_true")
    p_sli.add_argument("--target-anchor-db", type=float, default=-21.5)
    p_sli.add_argument("--take-name", default="")
    p_sli.set_defaults(func=_cmd_slice)

    p_rec = sub.add_parser(
        "record",
        help="Capture whole-script single takes with ElevenLabs eleven_v4 text-to-speech (paid).",
        epilog=RECORD_EPILOG,
        formatter_class=raw,
    )
    p_rec.add_argument("script", help="Script JSON defining cast and streams/turns.")
    p_rec.add_argument("-o", "--out-dir", required=True)
    p_rec.add_argument("--stream", help="Record only one named stream.")
    p_rec.add_argument("--takes", type=int, default=1, help=f"Takes per stream; each bills the whole stream again (cap {MAX_TAKES}).")
    p_rec.add_argument("--allow-extra-takes", action="store_true", help=f"Allow --takes above {MAX_TAKES}.")
    p_rec.add_argument("--no-warmup", action="store_true")
    p_rec.add_argument("--no-whisper", action="store_true")
    p_rec.add_argument("--dry-run", action="store_true", help="Print the plan and billable characters without calling ElevenLabs.")
    p_rec.set_defaults(func=_cmd_record)

    return ap


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(raw_argv)
    args.raw_argv = raw_argv
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
