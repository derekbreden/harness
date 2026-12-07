"""Command-line router for the shared harness audio-post toolkit."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
    from harness_audio.audit import audit_voices
    from harness_audio.dsp import (
        SR,
        VOCAL_PRESETS,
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
    from harness_audio.record import record_script
    from harness_audio.slicer import slice_to_dir
    from harness_audio.verify import verify_audio
else:
    from .audit import audit_voices
    from .dsp import (
        SR,
        VOCAL_PRESETS,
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
    from .record import record_script
    from .slicer import slice_to_dir
    from .verify import verify_audio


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
    if args.premix:
        metrics = linear_master_24bit(
            args.premix,
            args.out,
            target_i=args.target_lufs,
            target_tp=args.target_tp,
            limiter_db=args.limiter_db,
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
            )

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
        if report["pitch_ladder"]["checked"]:
            pl = report["pitch_ladder"]
            print(f"  Pitch ladder: {'PASS' if pl['passed'] else 'FAIL'} ({pl['detail']})")
        for spk, b in report["baselines"].items():
            print(
                f"  {spk:10s} n={b['count']:2d} single_take={b['single_take_ok']} "
                f"RMS={b['median_rms_db']:.2f}±{b['rms_std_db']:.2f} F0={b['median_f0_hz']:.1f}Hz tilt={b['median_room_tilt_db']:+.1f}dB"
            )
        for spk, r in report["reels"].items():
            print(f"  Ear reel [{spk}]: {r['mp3']} ({r['dur']}s)")
    return 1 if report["overall_status"] == "FAIL" else 0


def _cmd_slice(args: argparse.Namespace) -> int:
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
    print(f"Sliced {len(manifest['clips'])} clips -> {args.out_dir} (1.000x natural speed, max cut <= {args.max_cut_rms} dBFS)")
    return 0


def _cmd_record(args: argparse.Namespace) -> int:
    if not args.dry_run and not os.environ.get("ELEVENLABS_API_KEY") and not os.environ.get("HARNESS_LOCKBOX_EXEC"):
        lockbox = shutil.which("lockbox") or os.path.expanduser("~/.local/bin/lockbox")
        if lockbox and os.path.exists(lockbox):
            env = {**os.environ, "HARNESS_LOCKBOX_EXEC": "1"}
            os.execvpe(lockbox, [lockbox, "run", "-e", "elevenlabs", "--", sys.executable, *sys.argv], env)

    res = record_script(
        args.script,
        args.out_dir,
        stream_filter=args.stream,
        takes=args.takes,
        add_warmup=not args.no_warmup,
        run_whisper=not args.no_whisper,
        dry_run=args.dry_run,
    )
    for w in res["warnings"]:
        print(f"WARNING: {w}", file=sys.stderr)
    print(json.dumps(res, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="audio-post", description="Shared broadcast audio post-production & QA toolkit.")
    sub = ap.add_subparsers(dest="command", required=True)

    p_pre = sub.add_parser("presets", help="List named vocal EQ presets.")
    p_pre.add_argument("--json", action="store_true")
    p_pre.add_argument("-v", "--verbose", action="store_true")
    p_pre.set_defaults(func=_cmd_presets)

    p_ver = sub.add_parser("verify", help="Run broadcast & phone-speaker QA gate on any audio or MP4 file.")
    p_ver.add_argument("input", help="Path to audio (WAV/MP3/M4A/FLAC) or MP4 video file.")
    p_ver.add_argument("-o", "--out-dir", required=True, help="Directory for audio_qa.json, PNG, and optional phone preview.")
    p_ver.add_argument("--voice-stem", help="Optional voice stem WAV for phone-band voice-to-bed SNR.")
    p_ver.add_argument("--bed-stem", help="Optional music/bed stem WAV for phone-band voice-to-bed SNR.")
    p_ver.add_argument("--phone-preview", action="store_true", help="Export mono 300-3400 Hz phone_preview.mp3.")
    p_ver.add_argument("--target-lufs", type=float, default=-16.0)
    p_ver.add_argument("--lufs-tol", type=float, default=0.6)
    p_ver.add_argument("--max-tp", type=float, default=-1.75)
    p_ver.add_argument("--min-phase", type=float, default=0.70)
    p_ver.add_argument("--max-mono-delta", type=float, default=0.6)
    p_ver.add_argument("--black-thresh", type=float, default=-75.0)
    p_ver.add_argument("--black-ms", type=float, default=250.0)
    p_ver.add_argument("--min-phone-presence", type=float, default=-12.0)
    p_ver.add_argument("--min-phone-snr", type=float, default=6.0)
    p_ver.add_argument("--fail-on-warn", action="store_true")
    p_ver.add_argument("--json", action="store_true")
    p_ver.set_defaults(func=_cmd_verify)

    p_mas = sub.add_parser("master", help="Master a premix or assemble voice + room tone + ducked score to 24-bit -16 LUFS.")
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
    p_mas.add_argument("--target-lufs", type=float, default=-16.0)
    p_mas.add_argument("--target-tp", type=float, default=-2.0)
    p_mas.add_argument("--limiter-db", type=float, default=None)
    p_mas.add_argument("-o", "--out", required=True, help="Output 24-bit mastered WAV path.")
    p_mas.set_defaults(func=_cmd_master)

    p_aud = sub.add_parser("audit", help="Audit speaker/take consistency and generate per-speaker ear reels.")
    p_aud.add_argument("source", help="Clips manifest JSON or directory of audio clips.")
    p_aud.add_argument("-o", "--out-dir", required=True)
    p_aud.add_argument("--audio", help="Optional assembled voice stem WAV when source is a timing manifest.")
    p_aud.add_argument("--pitch-ladder", help="Comma-separated speaker order expected to rise in median F0.")
    p_aud.add_argument("--soft-ids", help="Comma-separated clip IDs allowed to sit quieter (whispers/SFX).")
    p_aud.add_argument("--allow-multi-take", action="store_true")
    p_aud.add_argument("--json", action="store_true")
    p_aud.set_defaults(func=_cmd_audit)

    p_sli = sub.add_parser("slice", help="Slice a single-take WAV cleanly using Whisper spans + RMS-valley guards.")
    p_sli.add_argument("audio", help="Input single-take WAV.")
    p_sli.add_argument("--whisper", required=True, help="Whisper JSON with word timestamps.")
    p_sli.add_argument("--specs", required=True, help="Phrase specs JSON list.")
    p_sli.add_argument("-o", "--out-dir", required=True)
    p_sli.add_argument("--max-cut-rms", type=float, default=-48.0)
    p_sli.add_argument("--calibrate", action="store_true")
    p_sli.add_argument("--target-anchor-db", type=float, default=-21.5)
    p_sli.add_argument("--take-name", default="")
    p_sli.set_defaults(func=_cmd_slice)

    p_rec = sub.add_parser("record", help="Record whole-script single takes via ElevenLabs eleven_v4.")
    p_rec.add_argument("script", help="Script JSON defining cast and streams/turns.")
    p_rec.add_argument("-o", "--out-dir", required=True)
    p_rec.add_argument("--stream", help="Record only one named stream.")
    p_rec.add_argument("--takes", type=int, default=1)
    p_rec.add_argument("--no-warmup", action="store_true")
    p_rec.add_argument("--no-whisper", action="store_true")
    p_rec.add_argument("--dry-run", action="store_true")
    p_rec.set_defaults(func=_cmd_record)

    return ap


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
