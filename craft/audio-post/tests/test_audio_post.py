"""Automated unit and integration tests for the shared harness audio-post module."""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
from PIL import Image

AUDIO_POST_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(AUDIO_POST_ROOT, "src")
CLI_BIN = os.path.join(AUDIO_POST_ROOT, "audio-post")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from harness_audio import record as record_module
from harness_audio.audit import audit_voices
from harness_audio.dsp import (
    SR,
    VOCAL_PRESETS,
    MasterTargetError,
    active_rms,
    bandpass,
    apply_score_ducking,
    apply_studio_er,
    linear_master_24bit,
    load_audio_f64,
    measure_lufs,
    polish_vocal,
    synthesize_room_tone,
    write_wav_f32,
)
from harness_audio.record import MAX_TAKES, prepare_script, record_script
from harness_audio.slicer import (
    HotCutError,
    PhraseAlignmentError,
    assert_cold_cut,
    resolve_word_spans,
    slice_phrases,
    slice_to_dir,
    trim_and_fade,
)
from harness_audio.verify import panel_spectrogram, verify_audio


def _synth_voice_tone(dur_s: float, f0: float = 150.0, amp: float = 0.14, sr: int = SR) -> np.ndarray:
    """Synthesize a speech-like multi-harmonic formant burst with gentle envelope."""
    n = int(round(dur_s * sr))
    t = np.arange(n) / float(sr)
    sig = np.zeros(n, dtype=np.float64)
    for k, gain in [(1, 0.55), (2, 0.45), (3, 0.35), (4, 0.28), (5, 0.22), (7, 0.16), (10, 0.10)]:
        if k * f0 < sr * 0.45:
            sig += gain * np.sin(2.0 * math.pi * k * f0 * t)
    # Slow syllabic amplitude modulation (~4 Hz) so it behaves realistically under loudness gating.
    env = 0.65 + 0.35 * np.sin(2.0 * math.pi * 3.8 * t)
    sig *= env
    sig /= float(np.max(np.abs(sig)) + 1e-12)
    return sig * amp


def _synth_program_with_room_tone(sr: int = SR) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build a 6s stereo premix with two speech bursts, a quiet room-tone pause, and a soft bed."""
    dur_s = 6.0
    n = int(dur_s * sr)
    voice = np.zeros(n, dtype=np.float64)
    v1 = _synth_voice_tone(1.6, f0=145.0, amp=0.14, sr=sr)
    v2 = _synth_voice_tone(1.6, f0=155.0, amp=0.14, sr=sr)
    voice[int(0.4 * sr) : int(0.4 * sr) + len(v1)] = v1
    voice[int(3.6 * sr) : int(3.6 * sr) + len(v2)] = v2

    t = np.arange(n) / float(sr)
    bed_mono = 0.015 * (np.sin(2.0 * math.pi * 293.66 * t) + 0.6 * np.sin(2.0 * math.pi * 440.0 * t))
    bed = np.stack([bed_mono, bed_mono * 0.95], axis=1)

    room = synthesize_room_tone(n, level_dbfs=-53.0, sr=sr, fi_s=0.1, fo_s=0.1)
    voice_er = apply_studio_er(voice, wet_db=-27.5, sr=sr)
    bed_ducked = apply_score_ducking(bed, voice, duck_db=-2.8, sr=sr)
    premix = voice_er + bed_ducked + room
    return premix, voice, bed_ducked


class TestAudioPostDSPAndMaster(unittest.TestCase):
    def test_presets_and_polish_vocal(self) -> None:
        self.assertEqual(set(VOCAL_PRESETS.keys()), {"roger-baritone", "kid-older", "kid-younger", "neutral-vo"})
        dry = _synth_voice_tone(1.2, f0=140.0, amp=0.15)
        for preset in VOCAL_PRESETS:
            pol = polish_vocal(dry, preset=preset)
            self.assertEqual(len(pol), len(dry))
            self.assertTrue(np.isfinite(pol).all())
            self.assertGreater(active_rms(pol), 1e-4)

    def test_room_tone_and_score_ducking(self) -> None:
        n = 4 * SR
        rt = synthesize_room_tone(n, level_dbfs=-53.0, fi_s=0.05, fo_s=0.05)
        self.assertEqual(rt.shape, (n, 2))
        mid = rt[SR : 3 * SR]
        rms_db = 20.0 * math.log10(float(np.sqrt(np.mean(mid**2))))
        self.assertAlmostEqual(rms_db, -53.0, delta=0.8)
        # Decorrelated stereo (positive correlation, neither mono nor anti-phase)
        corr = float(np.sum(mid[:, 0] * mid[:, 1]) / (math.sqrt(float(np.sum(mid[:, 0] ** 2) * np.sum(mid[:, 1] ** 2))) + 1e-12))
        self.assertGreater(corr, 0.35)
        self.assertLess(corr, 0.85)

        # Ducking attenuates score during active speech relative to quiet spans
        voice = np.zeros(n)
        voice[2 * SR : 3 * SR] = _synth_voice_tone(1.0, f0=180.0, amp=0.20)
        t = np.arange(n) / float(SR)
        score = np.stack([0.05 * np.sin(2.0 * math.pi * 440.0 * t)] * 2, axis=1)
        ducked = apply_score_ducking(score, voice, duck_db=-2.8)
        rms_open = float(np.sqrt(np.mean(ducked[int(0.5 * SR) : int(1.2 * SR)] ** 2)))
        rms_under = float(np.sqrt(np.mean(ducked[int(2.3 * SR) : int(2.8 * SR)] ** 2)))
        drop_db = 20.0 * math.log10(rms_under / rms_open)
        self.assertLess(drop_db, -2.0)
        self.assertGreater(drop_db, -3.4)

    def test_linear_master_hits_target_with_strictly_constant_gain(self) -> None:
        premix, _, _ = _synth_program_with_room_tone()
        with tempfile.TemporaryDirectory() as td:
            in_wav = os.path.join(td, "premix.wav")
            out_wav = os.path.join(td, "master.wav")
            write_wav_f32(in_wav, premix, sr=SR)

            res = linear_master_24bit(in_wav, out_wav, target_i=-16.0, target_tp=-2.0)
            self.assertTrue(res["constant_gain_only"])
            self.assertAlmostEqual(res["I"], -16.0, delta=0.3)
            self.assertLessEqual(res["TP"], -1.8)

            # Verify strictly constant gain across BOTH active speech and quiet room-tone pause (no AGC pumping!)
            pre_arr = load_audio_f64(in_wav, sr=SR, stereo=True)
            mas_arr = load_audio_f64(out_wav, sr=SR, stereo=True)
            s_speech = slice(int(0.6 * SR), int(1.6 * SR))
            s_quiet = slice(int(2.3 * SR), int(3.2 * SR))
            g_speech_db = 20.0 * math.log10(
                float(np.sqrt(np.mean(mas_arr[s_speech] ** 2)) / np.sqrt(np.mean(pre_arr[s_speech] ** 2)))
            )
            g_quiet_db = 20.0 * math.log10(
                float(np.sqrt(np.mean(mas_arr[s_quiet] ** 2)) / np.sqrt(np.mean(pre_arr[s_quiet] ** 2)))
            )
            self.assertAlmostEqual(g_speech_db, res["applied_gain_db"], delta=0.15)
            self.assertAlmostEqual(g_quiet_db, res["applied_gain_db"], delta=0.15)
            self.assertAlmostEqual(g_speech_db, g_quiet_db, delta=0.1)


class TestAudioPostVerify(unittest.TestCase):
    def test_verify_passes_clean_master_and_emits_artifacts(self) -> None:
        premix, voice, bed = _synth_program_with_room_tone()
        with tempfile.TemporaryDirectory() as td:
            in_wav = os.path.join(td, "premix.wav")
            master_wav = os.path.join(td, "master.wav")
            voice_wav = os.path.join(td, "voice.wav")
            bed_wav = os.path.join(td, "bed.wav")
            qa_dir = os.path.join(td, "qa")
            write_wav_f32(in_wav, premix)
            write_wav_f32(voice_wav, voice)
            write_wav_f32(bed_wav, bed)
            linear_master_24bit(in_wav, master_wav, target_i=-16.0, target_tp=-2.0)

            rep = verify_audio(
                master_wav,
                qa_dir,
                voice_stem_path=voice_wav,
                bed_stem_path=bed_wav,
                phone_preview=True,
            )
            self.assertEqual(rep["overall_status"], "PASS", json.dumps(rep["gates"], indent=2))
            self.assertEqual(rep["digital_black_dropouts"], [])
            self.assertGreaterEqual(rep["metrics"]["mono_phase_correlation"], 0.90)
            self.assertLessEqual(rep["metrics"]["mono_folddown_delta_db"], 0.3)
            self.assertGreater(rep["metrics"]["phone"]["voice_to_bed_snr_db"], 10.0)

            self.assertTrue(os.path.exists(os.path.join(qa_dir, "audio_qa.json")))
            self.assertTrue(os.path.exists(os.path.join(qa_dir, "phone_preview.mp3")))
            png_path = os.path.join(qa_dir, "audio_diagnostics.png")
            self.assertTrue(os.path.exists(png_path))
            with Image.open(png_path) as im:
                self.assertEqual(im.size, (1800, 980))

    def test_verify_fails_out_of_phase_stereo(self) -> None:
        sig = _synth_voice_tone(3.0, f0=160.0, amp=0.18)
        out_of_phase = np.stack([sig, -sig], axis=1)
        with tempfile.TemporaryDirectory() as td:
            wav_p = os.path.join(td, "oop.wav")
            write_wav_f32(wav_p, out_of_phase)
            rep = verify_audio(wav_p, os.path.join(td, "qa"))
            self.assertEqual(rep["overall_status"], "FAIL")
            self.assertEqual(rep["gates"]["mono_phase"]["status"], "FAIL")
            self.assertLess(rep["metrics"]["mono_phase_correlation"], -0.95)
            self.assertEqual(rep["gates"]["mono_folddown"]["status"], "FAIL")

    def test_verify_fails_clipped_track(self) -> None:
        sig = _synth_voice_tone(3.0, f0=220.0, amp=1.0)
        clipped = np.clip(np.stack([sig * 2.5, sig * 2.5], axis=1), -0.999, 0.999)
        with tempfile.TemporaryDirectory() as td:
            wav_p = os.path.join(td, "clipped.wav")
            write_wav_f32(wav_p, clipped)
            rep = verify_audio(wav_p, os.path.join(td, "qa"))
            self.assertEqual(rep["overall_status"], "FAIL")
            self.assertEqual(rep["gates"]["true_peak"]["status"], "FAIL")
            self.assertGreater(rep["metrics"]["true_peak_dbtp"], -1.0)

    def test_verify_flags_digital_black_gap(self) -> None:
        n = 5 * SR
        audio = np.zeros((n, 2), dtype=np.float64)
        v1 = _synth_voice_tone(1.2, f0=150.0, amp=0.16)
        v2 = _synth_voice_tone(1.2, f0=150.0, amp=0.16)
        audio[int(0.3 * SR) : int(0.3 * SR) + len(v1), 0] = v1
        audio[int(0.3 * SR) : int(0.3 * SR) + len(v1), 1] = v1
        # Pure digital-black gap from 1.5s to 3.2s (1700 ms < -75 dBFS!)
        audio[int(3.2 * SR) : int(3.2 * SR) + len(v2), 0] = v2
        audio[int(3.2 * SR) : int(3.2 * SR) + len(v2), 1] = v2
        with tempfile.TemporaryDirectory() as td:
            wav_p = os.path.join(td, "gapped.wav")
            write_wav_f32(wav_p, audio)
            rep = verify_audio(wav_p, os.path.join(td, "qa"))
            self.assertEqual(rep["gates"]["digital_black"]["status"], "FAIL")
            self.assertGreaterEqual(len(rep["digital_black_dropouts"]), 1)
            gap = rep["digital_black_dropouts"][0]
            self.assertGreaterEqual(gap["dur_ms"], 1000.0)
            self.assertEqual(gap["channels"], "L+R")
            detail = rep["gates"]["digital_black"]["detail"]
            self.assertIn(f"{gap['start_sec']:.2f}-{gap['end_sec']:.2f}s", detail)
            self.assertIn("--allow-digital-silence", detail)

            # A film with scripted silent beats opts out: same spans, reported without failing.
            rep_allowed = verify_audio(wav_p, os.path.join(td, "qa_allowed"), allow_digital_silence=True)
            self.assertEqual(rep_allowed["gates"]["digital_black"]["status"], "WARN")
            self.assertEqual(rep_allowed["digital_black_dropouts"], rep["digital_black_dropouts"])
            self.assertIn("allowed by --allow-digital-silence", rep_allowed["gates"]["digital_black"]["detail"])


class TestAudioPostSlicerAuditRecord(unittest.TestCase):
    def test_slicer_preserves_plosive_and_enforces_cold_cut(self) -> None:
        # Build synthetic 3.0s take: word 0 (0.3..0.8s) + delayed /t/ burst at 0.90..0.93s + silence + word 1 (1.6..2.2s)
        n = 3 * SR
        take = np.zeros(n, dtype=np.float64)
        take[int(0.30 * SR) : int(0.80 * SR)] = _synth_voice_tone(0.50, f0=160.0, amp=0.20)
        # Delayed voiceless stop release burst 100ms after Whisper end
        rng = np.random.default_rng(7)
        take[int(0.90 * SR) : int(0.93 * SR)] = rng.standard_normal(int(0.03 * SR)) * 0.04
        take[int(1.60 * SR) : int(2.20 * SR)] = _synth_voice_tone(0.60, f0=165.0, amp=0.20)

        words = [
            {"word": "Wait.", "start": 0.30, "end": 0.80},
            {"word": "Listen.", "start": 1.60, "end": 2.20},
        ]
        specs = [
            {"id": "p1", "ws": 0, "we": 0, "speaker": "narrator", "canon": "Wait."},
            {"id": "p2", "ws": 1, "we": 1, "speaker": "narrator", "canon": "Listen."},
        ]
        clips = slice_phrases(take, words, specs, sr=SR, max_cut_rms_db=-48.0)
        self.assertEqual(set(clips.keys()), {"p1", "p2"})
        # Plosive release at 0.90..0.93s must stay inside p1, NOT leak into p2!
        self.assertGreaterEqual(clips["p1"]["src_end"], 0.93)
        self.assertGreater(clips["p2"]["src_start"], 0.95)
        self.assertEqual(clips["p1"]["speed_ratio"], 1.0)

        # Hot cut directly through continuous speech MUST raise HotCutError!
        hot_take = _synth_voice_tone(2.5, f0=160.0, amp=0.25)
        with self.assertRaises(HotCutError):
            assert_cold_cut(hot_take, int(1.0 * SR), sr=SR, max_rms_db=-48.0)
        with self.assertRaises(HotCutError):
            slice_phrases(hot_take, words, specs, sr=SR, max_cut_rms_db=-48.0)

    def test_audit_detects_cross_take_splice_and_pitch_ladder(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            c1 = os.path.join(td, "nar_1.wav")
            c2 = os.path.join(td, "nar_2.wav")
            c3 = os.path.join(td, "kid_1.wav")
            c4 = os.path.join(td, "kid_2.wav")
            write_wav_f32(c1, _synth_voice_tone(1.0, f0=125.0, amp=0.14))
            write_wav_f32(c2, _synth_voice_tone(1.0, f0=128.0, amp=0.14))
            write_wav_f32(c3, _synth_voice_tone(1.0, f0=250.0, amp=0.14))
            write_wav_f32(c4, _synth_voice_tone(1.0, f0=255.0, amp=0.14))

            # Clean single-take manifest passes & generates ear reels
            clean_manifest = [
                {"id": "n1", "speaker": "narrator", "take": "nar_t1", "scene": "s1", "path": c1},
                {"id": "n2", "speaker": "narrator", "take": "nar_t1", "scene": "s1", "path": c2},
                {"id": "k1", "speaker": "kid", "take": "dlg_t1", "scene": "s1", "path": c3},
                {"id": "k2", "speaker": "kid", "take": "dlg_t1", "scene": "s1", "path": c4},
            ]
            m_clean = os.path.join(td, "clean.json")
            with open(m_clean, "w") as f:
                json.dump(clean_manifest, f)
            rep_ok = audit_voices(m_clean, os.path.join(td, "out_ok"), pitch_ladder=["narrator", "kid"])
            self.assertEqual(rep_ok["overall_status"], "PASS")
            self.assertTrue(rep_ok["pitch_ladder"]["passed"])
            self.assertTrue(os.path.exists(os.path.join(td, "out_ok", "reel_narrator.mp3")))
            self.assertTrue(os.path.exists(os.path.join(td, "out_ok", "reel_kid.mp3")))

            # Spliced second take for narrator MUST fail provenance check
            spliced_manifest = list(clean_manifest)
            spliced_manifest[1] = {**spliced_manifest[1], "take": "nar_pickup_t2"}
            m_bad = os.path.join(td, "bad.json")
            with open(m_bad, "w") as f:
                json.dump(spliced_manifest, f)
            rep_bad = audit_voices(m_bad, os.path.join(td, "out_bad"), pitch_ladder=["narrator", "kid"])
            self.assertEqual(rep_bad["overall_status"], "FAIL")
            self.assertFalse(rep_bad["baselines"]["narrator"]["single_take_ok"])

    def test_record_prepare_script_warmup_and_ceiling_warnings(self) -> None:
        long_text = " ".join(["clarify"] * 220)  # >1400 chars and >70s estimated
        script = {
            "turns": [
                {"id": "l1", "speaker": "narrator", "text": f"[warm] {long_text}"},
            ]
        }
        prep = prepare_script(script, add_warmup=True)
        turns = prep["streams"]["main"]
        self.assertTrue(turns[0]["id"].startswith("_warmup"))
        self.assertTrue(turns[0]["warmup"])
        self.assertEqual(len(turns), 2)
        self.assertGreaterEqual(len(prep["warnings"]), 2)

    def test_cli_wrapper_presets_and_verify(self) -> None:
        res = subprocess.run([CLI_BIN, "presets", "--json"], capture_output=True, text=True, check=True)
        data = json.loads(res.stdout)
        self.assertIn("roger-baritone", data)


def _tone(dur_s: float, level_db: float = -16.0, hz: float = 997.0, sr: int = SR) -> np.ndarray:
    """Stereo sine whose BS.1770 loudness equals level_db LUFS by construction (997 Hz, both channels)."""
    t = np.arange(int(round(dur_s * sr))) / float(sr)
    x = (10.0 ** (level_db / 20.0)) * np.sin(2.0 * math.pi * hz * t)
    return np.stack([x, x], axis=1)


def _run_cli(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([CLI_BIN, *args], capture_output=True, text=True, env=env)


def _offline_env() -> dict[str, str]:
    """Environment for CLI tests that must never reach ElevenLabs, whatever the caller's shell holds."""
    env = {k: v for k, v in os.environ.items() if k != "ELEVENLABS_API_KEY"}
    env["HARNESS_AUDIO_NO_NETWORK"] = "1"
    return env


class TestLoaderKeepsLevels(unittest.TestCase):
    def test_channel_conversion_does_not_change_level(self) -> None:
        rng = np.random.default_rng(5)
        left = (rng.standard_normal(SR // 2) * 0.1).astype(np.float32).astype(np.float64)
        right = (rng.standard_normal(SR // 2) * 0.1).astype(np.float32).astype(np.float64)
        with tempfile.TemporaryDirectory() as td:
            mono_p = os.path.join(td, "mono.wav")
            stereo_p = os.path.join(td, "stereo.wav")
            write_wav_f32(mono_p, left)
            write_wav_f32(stereo_p, np.stack([left, right], axis=1))

            np.testing.assert_array_equal(load_audio_f64(mono_p, stereo=False), left)
            as_stereo = load_audio_f64(mono_p, stereo=True)
            np.testing.assert_array_equal(as_stereo[:, 0], left)
            np.testing.assert_array_equal(as_stereo[:, 1], left)
            np.testing.assert_array_equal(load_audio_f64(stereo_p, stereo=True), np.stack([left, right], axis=1))
            np.testing.assert_array_equal(load_audio_f64(stereo_p, stereo=False), 0.5 * (left + right))


class TestBandLimitIsTwoFilters(unittest.TestCase):
    def test_band_limit_is_a_high_pass_then_a_low_pass(self) -> None:
        from scipy.signal import butter, filtfilt

        rng = np.random.default_rng(11)
        x = rng.standard_normal((2 * SR, 2)) * 0.1
        got = bandpass(x, 90.0, 3200.0, sr=SR, order=2)

        # The shortbigwords film band-limits this way: one Butterworth per edge, each run both directions.
        nyq = SR / 2.0
        b, a = butter(2, 90.0 / nyq, btype="high")
        ref = filtfilt(b, a, x, axis=0)
        b, a = butter(2, 3200.0 / nyq, btype="low")
        ref = filtfilt(b, a, ref, axis=0)
        self.assertLess(float(np.max(np.abs(got - ref))), 1e-9)

        # Each edge is its own filter, so a tone at either edge is 6 dB down and mid-band is untouched.
        t = np.arange(2 * SR) / float(SR)
        for hz, expected_db in ((90.0, -6.02), (3200.0, -6.02), (600.0, 0.0)):
            tone = np.sin(2.0 * math.pi * hz * t)
            out = bandpass(tone, 90.0, 3200.0, sr=SR, order=2)
            mid = slice(SR // 2, 3 * SR // 2)
            gain_db = 20.0 * math.log10(float(np.sqrt(np.mean(out[mid] ** 2)) / np.sqrt(np.mean(tone[mid] ** 2))))
            self.assertAlmostEqual(gain_db, expected_db, delta=0.15, msg=f"{hz} Hz")


class TestLoudnessMeter(unittest.TestCase):
    def test_meter_is_order_independent_and_matches_bs1770(self) -> None:
        # The same two passages in either order have one integrated loudness. A meter that
        # weights the end of the file twice reads these two files 0.8 LU apart.
        expected = -16.0 + 10.0 * math.log10((1.0 + 10.0 ** (-8.0 / 10.0)) / 2.0)
        with tempfile.TemporaryDirectory() as td:
            cal = os.path.join(td, "cal.wav")
            loud_first = os.path.join(td, "loud_first.wav")
            quiet_first = os.path.join(td, "quiet_first.wav")
            write_wav_f32(cal, _tone(10.0))
            write_wav_f32(loud_first, np.vstack([_tone(10.0), _tone(10.0, -24.0)]))
            write_wav_f32(quiet_first, np.vstack([_tone(10.0, -24.0), _tone(10.0)]))

            self.assertAlmostEqual(measure_lufs(cal)["I"], -16.0, delta=0.05)
            m_a = measure_lufs(loud_first)
            m_b = measure_lufs(quiet_first)
            self.assertAlmostEqual(m_a["I"], m_b["I"], delta=0.02)
            self.assertAlmostEqual(m_a["I"], expected, delta=0.05)
            self.assertAlmostEqual(m_a["TP"], -16.0, delta=0.1)

    def test_true_peak_is_oversampled(self) -> None:
        # fs/4 sine sampled 45 degrees off its crests: sample peak -3.9 dBFS, true peak about -0.9 dBTP.
        k = np.arange(5 * SR)
        x = 0.9 * np.sin(2.0 * math.pi * 0.25 * k + math.pi / 4.0)
        self.assertAlmostEqual(20.0 * math.log10(float(np.max(np.abs(x)))), -3.93, delta=0.05)
        with tempfile.TemporaryDirectory() as td:
            wav_p = os.path.join(td, "isp.wav")
            write_wav_f32(wav_p, np.stack([x, x], axis=1))
            self.assertGreater(measure_lufs(wav_p)["TP"], -1.5)

    def test_verify_loudness_gate_is_right_at_its_edges(self) -> None:
        # 20 s at level L then 3 s at L-8 dB measures L-0.505 LU. One file sits 0.1 LU inside the
        # +-0.6 LU window and one 0.1 LU outside it; a quiet ending must not move either verdict.
        tail_loss = 10.0 * math.log10((20.0 + 3.0 * 10.0 ** (-0.8)) / 23.0)
        with tempfile.TemporaryDirectory() as td:
            for true_lufs, verdict in ((-16.5, "PASS"), (-16.7, "FAIL"), (-15.3, "FAIL")):
                level = true_lufs - tail_loss
                wav_p = os.path.join(td, f"edge_{verdict}_{abs(true_lufs)}.wav")
                write_wav_f32(wav_p, np.vstack([_tone(20.0, level), _tone(3.0, level - 8.0)]))
                rep = verify_audio(wav_p, os.path.join(td, "qa"))
                self.assertAlmostEqual(rep["metrics"]["integrated_lufs"], true_lufs, delta=0.05)
                self.assertEqual(rep["gates"]["integrated_lufs"]["status"], verdict, rep["gates"]["integrated_lufs"])


class TestVerifyInputsAndChannels(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._td = tempfile.TemporaryDirectory()
        td = cls._td.name
        premix, _, _ = _synth_program_with_room_tone()
        cls.premix_wav = os.path.join(td, "premix.wav")
        cls.master_wav = os.path.join(td, "master.wav")
        write_wav_f32(cls.premix_wav, premix)
        linear_master_24bit(cls.premix_wav, cls.master_wav, target_i=-16.0, target_tp=-2.0)
        cls.master = load_audio_f64(cls.master_wav, sr=SR, stereo=True)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._td.cleanup()

    def test_single_channel_dropout_is_reported(self) -> None:
        # Left goes silent for 500 ms while right keeps its room tone: the two-channel level never drops.
        arr = self.master.copy()
        arr[int(2.4 * SR) : int(2.9 * SR), 0] = 0.0
        td = self._td.name
        wav_p = os.path.join(td, "left_drop.wav")
        write_wav_f32(wav_p, arr)
        rep = verify_audio(wav_p, os.path.join(td, "qa_left"))
        self.assertEqual(rep["gates"]["digital_black"]["status"], "FAIL")
        self.assertEqual([d["channels"] for d in rep["digital_black_dropouts"]], ["L"])
        self.assertAlmostEqual(rep["digital_black_dropouts"][0]["start_sec"], 2.4, delta=0.03)
        self.assertAlmostEqual(rep["digital_black_dropouts"][0]["dur_ms"], 500.0, delta=30.0)
        rep_allowed = verify_audio(wav_p, os.path.join(td, "qa_left_allowed"), allow_digital_silence=True)
        self.assertEqual(rep_allowed["gates"]["digital_black"]["status"], "WARN")
        self.assertEqual([d["channels"] for d in rep_allowed["digital_black_dropouts"]], ["L"])

    def test_mono_file_input(self) -> None:
        td = self._td.name
        wav_p = os.path.join(td, "mono.wav")
        write_wav_f32(wav_p, self.master.mean(axis=1))
        mono_lufs = measure_lufs(wav_p)["I"]
        # One channel carries half the power of the same signal on two.
        self.assertAlmostEqual(mono_lufs, -19.0, delta=0.3)
        rep = verify_audio(wav_p, os.path.join(td, "qa_mono"), target_lufs=-19.0)
        self.assertEqual(rep["source_probe"]["channels"], 1)
        self.assertEqual(rep["overall_status"], "PASS", json.dumps(rep["gates"], indent=2))
        self.assertEqual(rep["metrics"]["mono_folddown_delta_db"], 0.0)

    def test_mp4_input(self) -> None:
        td = self._td.name
        mp4_p = os.path.join(td, "muxed.mp4")
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-f", "lavfi", "-i", "color=c=black:s=64x64:r=5",
                "-i", self.master_wav,
                "-shortest", "-c:v", "mpeg4", "-c:a", "aac", "-b:a", "256k", mp4_p,
            ],
            check=True,
        )
        rep = verify_audio(mp4_p, os.path.join(td, "qa_mp4"))
        self.assertEqual(rep["source_probe"]["codec_name"], "aac")
        self.assertAlmostEqual(rep["metrics"]["integrated_lufs"], -16.0, delta=0.3)
        self.assertEqual(rep["overall_status"], "PASS", json.dumps(rep["gates"], indent=2))

    def test_spectrogram_width_does_not_grow_with_duration(self) -> None:
        rng = np.random.default_rng(3)
        long_sig = rng.standard_normal(40 * SR) * 0.05
        spec = panel_spectrogram(long_sig, SR, max_cols=120, f_max=14000.0)
        self.assertEqual(spec.shape[1], 120)
        self.assertTrue(np.isfinite(spec).all())
        short = panel_spectrogram(long_sig[: SR // 10], SR, max_cols=120, f_max=14000.0)
        self.assertLessEqual(short.shape[1], 120)

    def test_cli_exit_codes_for_pass_warn_and_fail(self) -> None:
        td = self._td.name
        gapped = self.master.copy()
        gapped[int(2.4 * SR) : int(2.9 * SR)] = 0.0
        gap_wav = os.path.join(td, "gapped.wav")
        write_wav_f32(gap_wav, gapped)
        qa = os.path.join(td, "qa_cli")

        self.assertEqual(_run_cli("verify", self.master_wav, "-o", qa).returncode, 0)
        hole = _run_cli("verify", gap_wav, "-o", qa)
        self.assertEqual(hole.returncode, 1, hole.stdout)
        self.assertIn("AUDIO VERIFY: FAIL", hole.stdout)
        self.assertIn("2.40-2.90s (500 ms, L+R)", hole.stdout)
        self.assertIn("--allow-digital-silence", hole.stdout)
        warn = _run_cli("verify", gap_wav, "-o", qa, "--allow-digital-silence")
        self.assertEqual(warn.returncode, 0, warn.stdout)
        self.assertIn("AUDIO VERIFY: WARN", warn.stdout)
        self.assertIn("2.40-2.90s (500 ms, L+R)", warn.stdout)
        self.assertEqual(_run_cli("verify", gap_wav, "-o", qa, "--allow-digital-silence", "--fail-on-warn").returncode, 1)
        off_target = _run_cli("verify", self.master_wav, "-o", qa, "--target-lufs", "-23")
        self.assertEqual(off_target.returncode, 1)
        self.assertIn("AUDIO VERIFY: FAIL", off_target.stdout)


class TestMasterTargetGuard(unittest.TestCase):
    def test_master_refuses_to_write_a_miss_and_reports_the_limiter(self) -> None:
        premix, _, _ = _synth_program_with_room_tone()
        rng = np.random.default_rng(3)
        for t0 in np.arange(0.9, 5.5, 0.8):
            i = int(t0 * SR)
            premix[i : i + 96] += 0.85 * np.hanning(96)[:, None] * np.sign(rng.standard_normal())
        with tempfile.TemporaryDirectory() as td:
            in_wav = os.path.join(td, "peaky.wav")
            write_wav_f32(in_wav, np.clip(premix, -0.999, 0.999))

            # Peaks sit near full scale, so reaching -16 LUFS under -2 dBTP needs the limiter,
            # and the gain that is left falls short of the target.
            loose = linear_master_24bit(in_wav, os.path.join(td, "loose.wav"), lufs_tol=3.0)
            self.assertTrue(loose["limiter_engaged"])
            self.assertFalse(loose["constant_gain_only"])
            self.assertLessEqual(loose["TP"], -1.75)
            shortfall = abs(loose["lufs_error"])
            self.assertGreater(shortfall, 0.1)

            strict_out = os.path.join(td, "strict.wav")
            with self.assertRaises(MasterTargetError):
                linear_master_24bit(in_wav, strict_out, lufs_tol=shortfall / 2.0)
            self.assertFalse(os.path.exists(strict_out))

            cli_out = os.path.join(td, "cli.wav")
            res = _run_cli("master", "--premix", in_wav, "-o", cli_out, "--lufs-tol", f"{shortfall / 2.0:.3f}")
            self.assertEqual(res.returncode, 1)
            self.assertIn("missed its loudness target", res.stderr)
            self.assertFalse(os.path.exists(cli_out))


class TestSliceAuditFlow(unittest.TestCase):
    WORDS_TEXT = ["Let's", "settle", "in", "and", "begin.", "Uh-oh...", "rain.", "Good", "thing", "they", "can", "share."]

    def _words(self) -> list[dict]:
        return [{"word": f" {w}", "start": round(0.3 * i, 2), "end": round(0.3 * i + 0.25, 2)} for i, w in enumerate(self.WORDS_TEXT)]

    def test_text_specs_must_start_and_end_on_their_own_words(self) -> None:
        words = self._words()
        specs = [
            {"id": "_warmup_main", "warmup": True, "text": "[warm, conversational] Let's settle in and begin."},
            {"id": "p1", "text": "Uh-oh... rain."},
            {"id": "p2", "text": "Good thing they can share."},
        ]
        spans = [(r["id"], r["ws"], r["we"]) for r in resolve_word_spans(words, specs)]
        self.assertEqual(spans, [("_warmup_main", 0, 4), ("p1", 5, 6), ("p2", 7, 11)])

        wrong = [specs[0], {"id": "p1", "text": "Completely different sentence here."}, specs[2]]
        with self.assertRaises(PhraseAlignmentError) as ctx:
            resolve_word_spans(words, wrong)
        self.assertIn("'p1'", str(ctx.exception))
        self.assertIn("5:Uh-oh...", str(ctx.exception))

        wrong_end = [specs[0], {"id": "p1", "text": "Uh-oh... snow."}, specs[2]]
        with self.assertRaises(PhraseAlignmentError):
            resolve_word_spans(words, wrong_end)

        # Explicit indices are the caller's override and are taken as given.
        explicit = [specs[0], {"id": "p1", "ws": 5, "we": 6, "text": "(untranscribable sound)"}, specs[2]]
        self.assertEqual([(r["ws"], r["we"]) for r in resolve_word_spans(words, explicit)], [(0, 4), (5, 6), (7, 11)])

        # A warm-up Whisper misheard is still discarded cleanly: it ends where the first phrase starts.
        misheard = [{"id": "_warmup_main", "warmup": True, "text": "Completely unrelated warm up line."}, specs[1], specs[2]]
        self.assertEqual([(r["ws"], r["we"]) for r in resolve_word_spans(words, misheard)], [(0, 4), (5, 6), (7, 11)])

    def test_slice_then_audit_from_any_working_directory(self) -> None:
        n = int(6.0 * SR)
        take = np.zeros(n, dtype=np.float64)
        spans = [(0.30, 1.00), (1.60, 2.40), (3.00, 3.80), (4.40, 5.20)]
        texts = ["Let's begin.", "Wait.", "Listen.", "Done."]
        for i, (a, b) in enumerate(spans):
            i0, i1 = int(a * SR), int(b * SR)
            take[i0:i1] = _synth_voice_tone(b - a + 0.01, f0=150.0 + 3 * i, amp=0.2)[: i1 - i0] * np.hanning(i1 - i0)
        words = [{"word": " Let's", "start": 0.30, "end": 0.60}, {"word": " begin.", "start": 0.62, "end": 1.00}]
        words += [{"word": f" {t}", "start": a, "end": b} for (a, b), t in zip(spans[1:], texts[1:])]
        specs = [{"id": "_warmup_main", "warmup": True, "speaker": "narrator", "text": texts[0]}]
        specs += [{"id": f"p{i}", "speaker": "narrator", "text": t} for i, t in enumerate(texts[1:], 1)]

        start_dir = os.getcwd()
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as elsewhere:
            td = os.path.realpath(td)
            try:
                os.chdir(td)
                write_wav_f32("take_t1.wav", take)
                with open("take_t1.json", "w") as f:
                    json.dump({"segments": [{"text": " ".join(texts), "words": words}]}, f)
                with open("specs.json", "w") as f:
                    json.dump(specs, f)

                # The documented form: every path relative to the working directory.
                manifest = slice_to_dir("take_t1.wav", "take_t1.json", "specs.json", "out/clips")
                self.assertEqual([c["id"] for c in manifest["clips"]], ["p1", "p2", "p3"])
                for c in manifest["clips"]:
                    self.assertTrue(os.path.isabs(c["path"]))
                    self.assertEqual(c["file"], f"{c['id']}.wav")
                rep_here = audit_voices("out/clips/clips_manifest.json", "out/audit")
                self.assertEqual(rep_here["overall_status"], "PASS")
                self.assertTrue(rep_here["baselines"]["narrator"]["single_take_ok"])

                # A manifest written by the earlier slice held paths relative to where slice ran.
                with open("out/clips/clips_manifest.json") as f:
                    legacy = json.load(f)
                for c in legacy["clips"]:
                    c["path"] = f"out/clips/{c.pop('file')}"
                with open("out/clips/legacy_manifest.json", "w") as f:
                    json.dump(legacy, f)

                os.chdir(elsewhere)
                for name in ("clips_manifest.json", "legacy_manifest.json"):
                    rep = audit_voices(os.path.join(td, "out", "clips", name), os.path.join(td, "out", f"audit_{name}"))
                    self.assertEqual(rep["overall_status"], "PASS", name)

                # The clips folder can be moved: `file` is relative to the manifest.
                os.rename(os.path.join(td, "out", "clips"), os.path.join(td, "out", "moved"))
                rep_moved = audit_voices(os.path.join(td, "out", "moved"), os.path.join(td, "out", "audit_moved"))
                self.assertEqual(rep_moved["overall_status"], "PASS")
            finally:
                os.chdir(start_dir)

    def test_kept_breath_leads_its_word_by_at_most_three_quarters_of_a_second(self) -> None:
        # A breath 1.5 s ahead of the word, 49 dB under the word's peak: quiet enough to be trimmed
        # from an ordinary phrase, loud enough to be kept when the phrase keeps its breath.
        n = int(4.0 * SR)
        take = np.zeros(n, dtype=np.float64)
        t_breath = np.arange(int(0.20 * SR)) / float(SR)
        take[int(0.50 * SR) : int(0.70 * SR)] = 0.0007 * np.sin(2.0 * math.pi * 400.0 * t_breath)
        take[int(2.00 * SR) : int(2.60 * SR)] = _synth_voice_tone(0.60, f0=150.0, amp=0.2)

        clip, c0, c1 = trim_and_fade(take, 0, n, keep_breath=True, first_word_start=2.00, sr=SR)
        self.assertEqual(c0, int(2.00 * SR) - int(0.75 * SR))
        self.assertEqual(len(clip), c1 - c0)
        # Without a word time there is nothing to measure the lead against, so the breath stays.
        _, c0_free, _ = trim_and_fade(take, 0, n, keep_breath=True, sr=SR)
        self.assertLess(c0_free, int(0.50 * SR))
        # A phrase that does not keep its breath starts 40 ms before the word.
        _, c0_tight, _ = trim_and_fade(take, 0, n, keep_breath=False, sr=SR)
        self.assertAlmostEqual(c0_tight / SR, 2.00 - 0.040, delta=0.01)

    def test_slice_times_are_exact_and_the_manifest_rounds_them(self) -> None:
        n = int(3.0 * SR)
        take = np.zeros(n, dtype=np.float64)
        take[int(0.301 * SR) : int(0.801 * SR)] = _synth_voice_tone(0.50, f0=160.0, amp=0.2)
        take[int(1.601 * SR) : int(2.201 * SR)] = _synth_voice_tone(0.60, f0=165.0, amp=0.2)
        words = [{"word": "Wait.", "start": 0.301, "end": 0.801}, {"word": "Listen.", "start": 1.601, "end": 2.201}]
        specs = [{"id": "p1", "ws": 0, "we": 0, "text": "Wait."}, {"id": "p2", "ws": 1, "we": 1, "text": "Listen."}]

        clips = slice_phrases(take, words, specs, sr=SR)
        for c in clips.values():
            self.assertEqual(c["dur"], len(c["clip"]) / float(SR))
            self.assertEqual(round((c["src_end"] - c["src_start"]) * SR), len(c["clip"]))
            self.assertEqual(c["word_offset"] * SR, round(c["word_offset"] * SR))

        with tempfile.TemporaryDirectory() as td:
            write_wav_f32(os.path.join(td, "take.wav"), take)
            with open(os.path.join(td, "take.json"), "w") as f:
                json.dump(words, f)
            with open(os.path.join(td, "specs.json"), "w") as f:
                json.dump(specs, f)
            manifest = slice_to_dir(os.path.join(td, "take.wav"), os.path.join(td, "take.json"), os.path.join(td, "specs.json"), os.path.join(td, "clips"))
            for entry in manifest["clips"]:
                exact = clips[entry["id"]]
                for key in ("dur", "src_start", "src_end", "word_offset", "speech_dur"):
                    self.assertEqual(entry[key], round(exact[key], 4))

    def test_audit_reports_unknown_take_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            paths = []
            for i, f0 in enumerate((125.0, 128.0, 126.0)):
                p = os.path.join(td, f"nar_{i}.wav")
                write_wav_f32(p, _synth_voice_tone(1.0, f0=f0, amp=0.14))
                paths.append(p)
            no_take = [{"id": f"n{i}", "speaker": "narrator", "scene": "s1", "path": p} for i, p in enumerate(paths)]
            m_none = os.path.join(td, "no_take.json")
            with open(m_none, "w") as f:
                json.dump(no_take, f)

            rep = audit_voices(m_none, os.path.join(td, "out_none"))
            self.assertIsNone(rep["baselines"]["narrator"]["single_take_ok"])
            self.assertEqual(rep["overall_status"], "WARN")
            self.assertEqual(len(rep["provenance_notes"]), 1)
            self.assertEqual(_run_cli("audit", m_none, "-o", os.path.join(td, "o1")).returncode, 0)
            self.assertEqual(_run_cli("audit", m_none, "-o", os.path.join(td, "o2"), "--fail-on-warn").returncode, 1)

            rep_allowed = audit_voices(m_none, os.path.join(td, "out_allowed"), enforce_single_take=False)
            self.assertEqual(rep_allowed["overall_status"], "PASS")

            named = [{**c, "take": "nar_t1"} for c in no_take]
            m_named = os.path.join(td, "named.json")
            with open(m_named, "w") as f:
                json.dump(named, f)
            rep_named = audit_voices(m_named, os.path.join(td, "out_named"))
            self.assertIs(rep_named["baselines"]["narrator"]["single_take_ok"], True)
            self.assertEqual(rep_named["overall_status"], "PASS")


class TestRecordIsExplicitAndBounded(unittest.TestCase):
    SCRIPT = {"turns": [{"id": "l1", "speaker": "narrator", "text": "[warm] You wanted a glass of soda."}, {"id": "l2", "text": "One less errand."}]}

    def test_record_without_key_names_the_wrapped_command_and_records_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            script = os.path.join(td, "script.json")
            out_dir = os.path.join(td, "takes")
            with open(script, "w") as f:
                json.dump(self.SCRIPT, f)
            res = _run_cli("record", script, "-o", out_dir, "--takes", "2", env=_offline_env())
            self.assertEqual(res.returncode, 2)
            self.assertEqual(res.stdout, "")
            self.assertIn(f"lockbox run -e elevenlabs -- audio-post record {script} -o {out_dir} --takes 2", res.stderr)
            self.assertFalse(os.path.exists(out_dir))

    def test_dry_run_reports_billable_characters_and_caps_takes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            script = os.path.join(td, "script.json")
            out_dir = os.path.join(td, "takes")
            with open(script, "w") as f:
                json.dump(self.SCRIPT, f)
            env = _offline_env()

            ok = _run_cli("record", script, "-o", out_dir, "--dry-run", "--takes", str(MAX_TAKES), env=env)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            plan = json.loads(ok.stdout)
            per_pass = plan["streams"]["main"]["chars"]
            self.assertEqual(plan["streams"]["main"]["warmup_id"], "_warmup_main")
            self.assertEqual(plan["billable_chars"], per_pass * MAX_TAKES)
            self.assertFalse(os.path.exists(out_dir))

            over = _run_cli("record", script, "-o", out_dir, "--dry-run", "--takes", str(MAX_TAKES + 1), env=env)
            self.assertEqual(over.returncode, 2)
            self.assertIn("--allow-extra-takes", over.stderr)

            allowed = _run_cli(
                "record", script, "-o", out_dir, "--dry-run", "--takes", str(MAX_TAKES + 1), "--allow-extra-takes", env=env
            )
            self.assertEqual(allowed.returncode, 0, allowed.stderr)
            self.assertEqual(json.loads(allowed.stdout)["billable_chars"], per_pass * (MAX_TAKES + 1))

    def test_provenance_is_written_after_each_take(self) -> None:
        calls: list[str] = []

        def fake_take(name, turns, cast, out_dir, **kwargs):
            calls.append(name)
            if len(calls) == 2:
                raise RuntimeError("simulated failure on the second take")
            return {"name": name, "wav_path": os.path.join(out_dir, f"{name}.wav"), "whisper_error": None}

        def no_network(*args, **kwargs):
            raise AssertionError("a test reached for the network")

        with tempfile.TemporaryDirectory() as td:
            script = os.path.join(td, "script.json")
            out_dir = os.path.join(td, "takes")
            with open(script, "w") as f:
                json.dump(self.SCRIPT, f)
            env = {k: v for k, v in os.environ.items() if k != "HARNESS_AUDIO_NO_NETWORK"}
            env["ELEVENLABS_API_KEY"] = "not-a-real-key"
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
                record_module, "_record_single_stream", side_effect=fake_take
            ), mock.patch.object(record_module.urllib.request, "urlopen", side_effect=no_network):
                with self.assertRaises(RuntimeError):
                    record_script(script, out_dir, takes=2)
            self.assertEqual(calls, ["main_t1", "main_t2"])
            with open(os.path.join(out_dir, "provenance.json")) as f:
                prov = json.load(f)
            self.assertEqual([t["name"] for t in prov["takes"]], ["main_t1"])
            self.assertEqual(prov["takes_requested"], 2)

    def test_capture_sends_the_script_and_records_the_cast_it_used(self) -> None:
        import base64

        sent: list[dict] = []

        with tempfile.TemporaryDirectory() as td:
            tone_wav = os.path.join(td, "tone.wav")
            tone_mp3 = os.path.join(td, "tone.mp3")
            write_wav_f32(tone_wav, _synth_voice_tone(1.0, f0=150.0, amp=0.2))
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", tone_wav, "-c:a", "libmp3lame", "-b:a", "128k", tone_mp3], check=True)
            with open(tone_mp3, "rb") as f:
                audio_b64 = base64.b64encode(f.read()).decode()

            class StandInResponse:
                headers = {"request-id": "req_test"}

                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

                def read(self):
                    segs = [
                        {"dialogue_input_index": i, "voice_id": "voice", "start_time_seconds": 0.3 * i, "end_time_seconds": 0.3 * i + 0.3}
                        for i in range(3)
                    ]
                    return json.dumps({"audio_base64": audio_b64, "voice_segments": segs}).encode()

            def stand_in_urlopen(req, timeout=None):
                sent.append({"url": req.full_url, "body": json.loads(req.data.decode())})
                return StandInResponse()

            script = os.path.join(td, "script.json")
            out_dir = os.path.join(td, "takes")
            with open(script, "w") as f:
                json.dump(self.SCRIPT, f)
            env = {k: v for k, v in os.environ.items() if k != "HARNESS_AUDIO_NO_NETWORK"}
            env["ELEVENLABS_API_KEY"] = "not-a-real-key"
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
                record_module.urllib.request, "urlopen", side_effect=stand_in_urlopen
            ):
                res = record_script(script, out_dir, takes=1, run_whisper=False)

            self.assertEqual(len(sent), 1)
            self.assertIn("/v1/text-to-dialogue/with-timestamps?output_format=mp3_44100_192", sent[0]["url"])
            self.assertEqual(sent[0]["body"]["model_id"], "eleven_v4")
            self.assertEqual([i["text"] for i in sent[0]["body"]["inputs"]][1:], [t["text"] for t in self.SCRIPT["turns"]])
            meta = res["takes"][0]
            self.assertEqual(meta["name"], "main_t1")
            self.assertEqual(meta["cast"], {"narrator": record_module.DEFAULT_CAST["narrator"]})
            self.assertEqual([t["warmup"] for t in meta["turns"]], [True, False, False])
            for ext in ("mp3", "wav", "meta.json"):
                self.assertTrue(os.path.exists(os.path.join(out_dir, f"main_t1.{ext}")), ext)
            with open(os.path.join(out_dir, "provenance.json")) as f:
                self.assertEqual(json.load(f)["takes"][0]["sha256"]["wav"], meta["sha256"]["wav"])
            self.assertNotIn("not-a-real-key", json.dumps(res))

    def test_network_kill_switch_refuses_a_real_capture(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            script = os.path.join(td, "script.json")
            with open(script, "w") as f:
                json.dump(self.SCRIPT, f)
            with mock.patch.dict(os.environ, {"ELEVENLABS_API_KEY": "not-a-real-key", "HARNESS_AUDIO_NO_NETWORK": "1"}):
                with self.assertRaises(RuntimeError):
                    record_script(script, os.path.join(td, "takes"))
            self.assertFalse(os.path.exists(os.path.join(td, "takes")))


if __name__ == "__main__":
    unittest.main()
