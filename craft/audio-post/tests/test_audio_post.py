"""Automated unit and integration tests for the shared harness audio-post module."""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

AUDIO_POST_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(AUDIO_POST_ROOT, "src")
CLI_BIN = os.path.join(AUDIO_POST_ROOT, "audio-post")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from harness_audio.audit import audit_voices
from harness_audio.dsp import (
    SR,
    VOCAL_PRESETS,
    active_rms,
    apply_score_ducking,
    apply_studio_er,
    linear_master_24bit,
    load_audio_f64,
    measure_lufs,
    polish_vocal,
    synthesize_room_tone,
    write_wav_f32,
)
from harness_audio.record import prepare_script
from harness_audio.slicer import HotCutError, assert_cold_cut, slice_phrases
from harness_audio.verify import verify_audio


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
            self.assertGreaterEqual(rep["digital_black_dropouts"][0]["dur_ms"], 1000.0)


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


if __name__ == "__main__":
    unittest.main()
