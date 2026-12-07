"""Broadcast audio DSP primitives: vocal EQ presets, studio ER, room tone, ducking, and linear mastering."""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import tempfile
from typing import Any

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, fftconvolve, sosfiltfilt

SR = 48000

VOCAL_PRESETS: dict[str, dict[str, str]] = {
    "roger-baritone": {
        "description": "Warm baritone narration polish (75 Hz HPF, low-body warmth, de-box, presence, 7.3 kHz de-ess, 2:1 leveler).",
        "filtergraph": (
            "highpass=f=75:poles=2,"
            "equalizer=f=165:t=q:w=0.9:g=1.0,"
            "equalizer=f=340:t=q:w=1.4:g=-1.2,"
            "equalizer=f=5200:t=q:w=1.0:g=0.9,"
            "equalizer=f=7300:t=q:w=2.4:g=-1.6,"
            "acompressor=threshold=-20dB:ratio=2.0:attack=12:release=140:makeup=1.2"
        ),
    },
    "kid-older": {
        "description": "Older child / bright youth clarity (95 Hz HPF, 220 Hz body, 3 kHz/6.8 kHz taming, 2:1 leveler).",
        "filtergraph": (
            "highpass=f=95:poles=2,"
            "equalizer=f=220:t=q:w=1.0:g=0.8,"
            "equalizer=f=3000:t=q:w=1.6:g=-1.2,"
            "equalizer=f=6800:t=q:w=2.2:g=-1.6,"
            "acompressor=threshold=-20dB:ratio=2.0:attack=10:release=120:makeup=1.0"
        ),
    },
    "kid-younger": {
        "description": "Younger child articulation and warmth (115 Hz HPF, 260 Hz body, 2.2 kHz clarity, 3.6/7 kHz silk, 2:1 leveler).",
        "filtergraph": (
            "highpass=f=115:poles=2,"
            "equalizer=f=260:t=q:w=1.0:g=1.2,"
            "equalizer=f=2200:t=q:w=1.3:g=0.6,"
            "equalizer=f=3600:t=q:w=1.6:g=-1.4,"
            "equalizer=f=7000:t=q:w=2.2:g=-1.8,"
            "acompressor=threshold=-20dB:ratio=2.0:attack=10:release=120:makeup=1.1"
        ),
    },
    "neutral-vo": {
        "description": "Balanced voice-over broadcast polish (80 Hz HPF, gentle de-box and de-ess, 2:1 leveler).",
        "filtergraph": (
            "highpass=f=80:poles=2,"
            "equalizer=f=200:t=q:w=1.0:g=0.5,"
            "equalizer=f=360:t=q:w=1.4:g=-1.0,"
            "equalizer=f=4800:t=q:w=1.1:g=0.7,"
            "equalizer=f=7200:t=q:w=2.2:g=-1.4,"
            "acompressor=threshold=-20dB:ratio=2.0:attack=12:release=130:makeup=1.0"
        ),
    },
}


def probe_audio(path: str) -> dict[str, Any]:
    """Return sample_rate, channels, duration_sec, and codec_name via ffprobe."""
    res = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_name,sample_rate,channels,duration:format=duration",
            "-of",
            "json",
            path,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(res.stdout)
    streams = info.get("streams", [])
    if not streams:
        raise RuntimeError(f"No audio stream found in {path}")
    s0 = streams[0]
    dur = s0.get("duration") or info.get("format", {}).get("duration") or 0.0
    return {
        "codec_name": s0.get("codec_name", ""),
        "sample_rate": int(s0.get("sample_rate", SR)),
        "channels": int(s0.get("channels", 2)),
        "duration_sec": float(dur),
    }


def load_audio_f64(path: str, sr: int = SR, stereo: bool = True) -> np.ndarray:
    """Decode any audio or video container to float64 PCM at target sample rate."""
    ac = 2 if stereo else 1
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        path,
        "-vn",
        "-ac",
        str(ac),
        "-ar",
        str(sr),
        "-af",
        f"aresample={sr}:resampler=soxr:precision=28",
        "-f",
        "f32le",
        "pipe:1",
    ]
    res = subprocess.run(cmd, capture_output=True, check=True)
    arr = np.frombuffer(res.stdout, dtype=np.float32).astype(np.float64)
    if stereo:
        n_frames = len(arr) // 2
        return arr[: n_frames * 2].reshape(n_frames, 2)
    return arr


def write_wav_f32(path: str, arr: np.ndarray, sr: int = SR) -> None:
    """Write float32 WAV cleanly, creating parent directories if needed."""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    wavfile.write(path, sr, np.clip(arr, -1.0, 1.0).astype(np.float32))


def write_wav_24bit(path: str, arr: np.ndarray, sr: int = SR) -> None:
    """Write 24-bit PCM WAV (pcm_s24le) via FFmpeg from an in-memory float array."""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    ac = 2 if arr.ndim == 2 else 1
    raw = np.clip(arr, -0.999999, 0.999999).astype(np.float32).tobytes()
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "f32le",
            "-ar",
            str(sr),
            "-ac",
            str(ac),
            "-i",
            "pipe:0",
            "-c:a",
            "pcm_s24le",
            path,
        ],
        input=raw,
        check=True,
    )


def bandpass(arr: np.ndarray, lo: float | None, hi: float | None, sr: int = SR, order: int = 2) -> np.ndarray:
    """Zero-phase Butterworth highpass/lowpass/bandpass using numerically stable SOS sections."""
    nyq = sr / 2.0
    out = np.asarray(arr, dtype=np.float64).copy()
    if len(out) < max(16, order * 6):
        return out
    if lo and lo > 0 and hi and hi < nyq:
        sos = butter(order, [lo / nyq, hi / nyq], btype="bandpass", output="sos")
        return sosfiltfilt(sos, out, axis=0)
    if lo and lo > 0:
        sos = butter(order, lo / nyq, btype="highpass", output="sos")
        out = sosfiltfilt(sos, out, axis=0)
    if hi and hi < nyq:
        sos = butter(order, hi / nyq, btype="lowpass", output="sos")
        out = sosfiltfilt(sos, out, axis=0)
    return out


def active_rms(arr: np.ndarray, sr: int = SR, thresh_db: float = -45.0) -> float:
    """Return active linear RMS over 20 ms frames within thresh_db of peak frame RMS."""
    mono = arr.mean(axis=1) if arr.ndim == 2 else np.asarray(arr, dtype=np.float64)
    hop = max(1, int(0.02 * sr))
    n_f = len(mono) // hop
    if n_f == 0:
        return float(np.sqrt(np.mean(mono**2) + 1e-12))
    frames = mono[: n_f * hop].reshape(n_f, hop)
    rms = np.sqrt(np.mean(frames**2, axis=1) + 1e-12)
    peak = float(np.max(rms) + 1e-9)
    mask = rms > peak * (10.0 ** (thresh_db / 20.0))
    return float(np.sqrt(np.mean(rms[mask] ** 2))) if np.any(mask) else float(np.mean(rms))


def fade_edges(arr: np.ndarray, fi_s: float = 0.02, fo_s: float = 0.04, sr: int = SR) -> np.ndarray:
    """Apply smooth raised-cosine fade-in and fade-out ramps."""
    out = np.asarray(arr, dtype=np.float64).copy()
    n = len(out)
    fi = min(int(round(fi_s * sr)), n // 3)
    fo = min(int(round(fo_s * sr)), n // 3)
    if fi > 1:
        ramp = 0.5 * (1.0 - np.cos(np.pi * np.arange(fi) / fi))
        out[:fi] *= ramp[:, None] if out.ndim == 2 else ramp
    if fo > 1:
        ramp = 0.5 * (1.0 + np.cos(np.pi * np.arange(fo) / fo))
        out[-fo:] *= ramp[:, None] if out.ndim == 2 else ramp
    return out


def polish_vocal(sig: np.ndarray, preset: str = "roger-baritone", sr: int = SR) -> np.ndarray:
    """Apply a named FFmpeg vocal EQ and leveling preset to a mono signal."""
    if preset not in VOCAL_PRESETS:
        raise ValueError(f"Unknown vocal preset {preset!r}; choose from {sorted(VOCAL_PRESETS)}")
    af = VOCAL_PRESETS[preset]["filtergraph"]
    mono = sig.mean(axis=1) if sig.ndim == 2 else np.asarray(sig, dtype=np.float64)
    with tempfile.TemporaryDirectory(prefix="harness_vo_") as td:
        in_p = os.path.join(td, "in.wav")
        out_p = os.path.join(td, "out.wav")
        wavfile.write(in_p, sr, np.clip(mono, -0.999, 0.999).astype(np.float32))
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                in_p,
                "-af",
                af,
                "-ac",
                "1",
                "-ar",
                str(sr),
                "-c:a",
                "pcm_f32le",
                out_p,
            ],
            check=True,
        )
        sr_out, data = wavfile.read(out_p)
        if sr_out != sr:
            raise RuntimeError(f"Unexpected sample rate {sr_out} != {sr}")
        out = data.astype(np.float64)
    if len(out) < len(mono):
        out = np.pad(out, (0, len(mono) - len(out)))
    return out[: len(mono)]


def synthesize_room_tone(
    n_samples: int,
    level_dbfs: float = -53.0,
    sr: int = SR,
    seed: int = 2026,
    lo_hz: float = 90.0,
    hi_hz: float = 3200.0,
    fi_s: float = 0.6,
    fo_s: float = 1.2,
) -> np.ndarray:
    """Generate continuous stereo-decorrelated warm studio room tone (zero digital-black gaps)."""
    rng = np.random.default_rng(seed)
    base_l = rng.standard_normal(n_samples)
    base_r = 0.55 * base_l + 0.83 * rng.standard_normal(n_samples)
    rt = np.stack([base_l, base_r], axis=1)
    rt = bandpass(rt, lo_hz, hi_hz, sr=sr, order=2)
    cur_rms = float(np.sqrt(np.mean(rt**2) + 1e-12))
    target = 10.0 ** (level_dbfs / 20.0)
    rt *= target / cur_rms
    return fade_edges(rt, fi_s=fi_s, fo_s=fo_s, sr=sr)


def apply_studio_er(
    mono_sig: np.ndarray,
    wet_db: float = -27.5,
    sr: int = SR,
    decay_ms: float = 180.0,
    pre_delay_ms: float = 12.0,
    lo_hz: float = 300.0,
    hi_hz: float = 4200.0,
    seed: int = 42,
) -> np.ndarray:
    """Place a dry mono voice/foley bus in a damped early-reflection studio room (stereo output)."""
    mono = mono_sig.mean(axis=1) if mono_sig.ndim == 2 else np.asarray(mono_sig, dtype=np.float64)
    rng = np.random.default_rng(seed)
    ir_len = max(64, int(round((decay_ms / 1000.0) * sr)))
    t = np.arange(ir_len) / float(sr)
    env = np.exp(-t / 0.040)
    pre = min(ir_len - 1, int(round((pre_delay_ms / 1000.0) * sr)))
    ir_l = np.zeros(ir_len, dtype=np.float64)
    ir_r = np.zeros(ir_len, dtype=np.float64)
    ir_l[pre:] = rng.standard_normal(ir_len - pre) * env[: ir_len - pre]
    ir_r[pre:] = rng.standard_normal(ir_len - pre) * env[: ir_len - pre]
    for ms, g_l, g_r in [(14, 0.55, 0.34), (21, 0.28, 0.52), (31, 0.42, 0.27), (44, 0.24, 0.36), (59, 0.17, 0.15)]:
        idx = int(round(ms * 0.001 * sr))
        if idx < ir_len:
            ir_l[idx] += g_l
            ir_r[idx] += g_r
    ir_l = bandpass(ir_l, lo_hz, hi_hz, sr=sr, order=2)
    ir_r = bandpass(ir_r, lo_hz, hi_hz, sr=sr, order=2)
    ir_l /= math.sqrt(float(np.sum(ir_l**2)) + 1e-12)
    ir_r /= math.sqrt(float(np.sum(ir_r**2)) + 1e-12)
    wg = 10.0 ** (wet_db / 20.0)
    wet_l = fftconvolve(mono, ir_l, mode="full")[: len(mono)] * wg
    wet_r = fftconvolve(mono, ir_r, mode="full")[: len(mono)] * wg
    return np.stack([mono + wet_l, mono + wet_r], axis=1)


def band_limit_score(
    score_stereo: np.ndarray,
    lo_hz: float = 40.0,
    hi_hz: float = 7300.0,
    sr: int = SR,
    order: int = 2,
) -> np.ndarray:
    """Band-limit a stereo score bed to 40-7300 Hz so vocal air stays unobstructed."""
    return bandpass(score_stereo, lo_hz, hi_hz, sr=sr, order=order)


def compute_lookahead_ducking(
    mono_voice: np.ndarray,
    duck_db: float = -2.8,
    lookahead_ms: float = 80.0,
    attack_ms: float = 120.0,
    release_ms: float = 820.0,
    sr: int = SR,
) -> np.ndarray:
    """Compute smooth RMS-keyed lookahead score ducking gain curve (zero pumping)."""
    mono = mono_voice.mean(axis=1) if mono_voice.ndim == 2 else np.asarray(mono_voice, dtype=np.float64)
    hop_s = 0.005
    hop = max(1, int(round(hop_s * sr)))
    n_f = int(math.ceil(len(mono) / hop))
    padded = np.pad(mono, (0, n_f * hop - len(mono)))
    rms = np.sqrt(np.mean(padded.reshape(n_f, hop) ** 2, axis=1) + 1e-12)
    la = max(0, int(round((lookahead_ms / 1000.0) / hop_s)))
    rms_la = np.concatenate([rms[la:], np.zeros(la)]) if la > 0 and la < len(rms) else rms
    active = np.clip((20.0 * np.log10(rms_la + 1e-9) - (-42.0)) / 12.0, 0.0, 1.0)
    env = np.zeros_like(active)
    cur = 0.0
    a_att = 1.0 - math.exp(-hop_s / max(1e-4, attack_ms / 1000.0))
    a_rel = 1.0 - math.exp(-hop_s / max(1e-4, release_ms / 1000.0))
    for i, x in enumerate(active):
        cur += (a_att if x > cur else a_rel) * (x - cur)
        env[i] = cur
    gain_f = 10.0 ** ((env * duck_db) / 20.0)
    return np.interp(np.arange(len(mono)), np.arange(n_f) * hop, gain_f)


def apply_score_ducking(
    score_stereo: np.ndarray,
    mono_voice: np.ndarray,
    duck_db: float = -2.8,
    score_lo_hz: float = 40.0,
    score_hi_hz: float = 7300.0,
    sr: int = SR,
) -> np.ndarray:
    """Band-limit a stereo music bed and apply lookahead RMS-keyed voice ducking."""
    limited = band_limit_score(score_stereo, lo_hz=score_lo_hz, hi_hz=score_hi_hz, sr=sr)
    n = min(len(limited), len(mono_voice))
    gain = compute_lookahead_ducking(mono_voice[:n], duck_db=duck_db, sr=sr)
    out = limited.copy()
    out[:n] *= gain[:, None] if out.ndim == 2 else gain
    return out


def _parse_loudnorm_float(raw: Any) -> float:
    s = str(raw).strip().lower()
    if s in ("-inf", "-infinity"):
        return -99.0
    if s in ("inf", "infinity"):
        return 99.0
    return float(s)


def measure_lufs(
    audio_path: str,
    target_i: float = -16.0,
    target_tp: float = -1.8,
    target_lra: float = 24.0,
) -> dict[str, float]:
    """Measure EBU R128 integrated LUFS, true peak (dBTP), and LRA via FFmpeg loudnorm."""
    res = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "info",
            "-i",
            audio_path,
            "-vn",
            "-af",
            f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:print_format=json",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    matches = list(re.finditer(r"\{[^{}]*\"input_i\"[^{}]*\}", res.stderr, re.S))
    if not matches:
        raise RuntimeError(f"FFmpeg loudnorm JSON output not found for {audio_path}")
    d = json.loads(matches[-1].group(0))
    return {
        "I": _parse_loudnorm_float(d["input_i"]),
        "TP": _parse_loudnorm_float(d["input_tp"]),
        "LRA": _parse_loudnorm_float(d["input_lra"]),
        "thresh": _parse_loudnorm_float(d["input_thresh"]),
        "offset": _parse_loudnorm_float(d["target_offset"]),
    }


def linear_master_24bit(
    in_wav: str,
    out_wav: str,
    target_i: float = -16.0,
    target_tp: float = -2.0,
    limiter_db: float | None = None,
    sr: int = SR,
) -> dict[str, Any]:
    """
    Strictly constant-gain 24-bit EBU R128 master (ZERO dynamic AGC fallback).

    Applies a transparent peak-only ceiling limiter only when needed to keep hot
    transients below target_tp after constant gain, measures integrated LUFS via
    FFmpeg loudnorm JSON, and applies ONE pure constant volume shift capped at
    target_tp.
    """
    parent = os.path.dirname(os.path.abspath(out_wav))
    if parent:
        os.makedirs(parent, exist_ok=True)

    m_in = measure_lufs(in_wav, target_i=target_i, target_tp=target_tp)
    if m_in["I"] <= -90.0:
        raise RuntimeError(f"Input audio is effectively silent (I={m_in['I']:.2f} LUFS)")

    needed_gain = target_i - m_in["I"]
    projected_tp = m_in["TP"] + needed_gain

    with tempfile.TemporaryDirectory(prefix="harness_master_") as td:
        stage_in = in_wav
        used_limiter = False
        chosen_limit_db: float | None = None

        if limiter_db is not None:
            chosen_limit_db = float(limiter_db)
            used_limiter = True
        elif projected_tp > target_tp:
            # Peak-only ceiling positioned strictly below where peaks would hit target_tp after linear gain.
            chosen_limit_db = max(-14.0, min(-0.5, target_tp - needed_gain - 0.5))
            used_limiter = True

        if used_limiter and chosen_limit_db is not None:
            lim_wav = os.path.join(td, "premix_lim.wav")
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    in_wav,
                    "-af",
                    f"alimiter=limit={chosen_limit_db:.3f}dB:attack=3:release=45:level=false:asc=false",
                    "-ar",
                    str(sr),
                    "-ac",
                    "2",
                    "-c:a",
                    "pcm_f32le",
                    lim_wav,
                ],
                check=True,
            )
            stage_in = lim_wav

        m_stage = measure_lufs(stage_in, target_i=target_i, target_tp=target_tp)
        gain_db = target_i - m_stage["I"]
        max_gain_db = target_tp - m_stage["TP"]
        applied_db = min(gain_db, max_gain_db)

        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                stage_in,
                "-af",
                f"volume={applied_db:.4f}dB",
                "-ar",
                str(sr),
                "-ac",
                "2",
                "-c:a",
                "pcm_s24le",
                out_wav,
            ],
            check=True,
        )

        m_out = measure_lufs(out_wav, target_i=target_i, target_tp=target_tp)
        # Guard rare inter-sample true-peak overshoot with a single constant trim (never dynamic AGC).
        if m_out["TP"] > target_tp + 0.15:
            overshoot = m_out["TP"] - target_tp
            applied_db -= overshoot
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    stage_in,
                    "-af",
                    f"volume={applied_db:.4f}dB",
                    "-ar",
                    str(sr),
                    "-ac",
                    "2",
                    "-c:a",
                    "pcm_s24le",
                    out_wav,
                ],
                check=True,
            )
            m_out = measure_lufs(out_wav, target_i=target_i, target_tp=target_tp)

    if m_out["TP"] > target_tp + 0.25:
        raise RuntimeError(f"True peak exceeded ceiling after linear master: {m_out['TP']:.2f} dBTP > {target_tp + 0.25:.2f}")

    return {
        "I": m_out["I"],
        "TP": m_out["TP"],
        "LRA": m_out["LRA"],
        "thresh": m_out["thresh"],
        "offset": m_out["offset"],
        "applied_gain_db": round(applied_db, 4),
        "constant_gain_only": True,
        "limiter_engaged": used_limiter,
        "limiter_limit_db": round(chosen_limit_db, 3) if chosen_limit_db is not None else None,
        "input_I": m_in["I"],
        "input_TP": m_in["TP"],
    }
