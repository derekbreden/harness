"""Multi-speaker voice consistency auditor, single-take provenance guard, and ear-reel builder."""

from __future__ import annotations

import json
import math
import os
import subprocess
import tempfile
from typing import Any

import numpy as np
from scipy.fft import dct, rfft, rfftfreq
from scipy.io import wavfile
from scipy.signal import butter, sosfiltfilt

from .dsp import SR, _note_overs, load_audio_f64


def _hz_to_mel(hz: np.ndarray) -> np.ndarray:
    return 2595.0 * np.log10(1.0 + hz / 700.0)


def _mel_to_hz(mel: np.ndarray) -> np.ndarray:
    return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)


def _build_mel_filterbank(sr: int, n_fft: int = 2048, n_mels: int = 32, fmin: float = 80.0, fmax: float = 7800.0) -> np.ndarray:
    freqs = rfftfreq(n_fft, 1.0 / sr)
    mels = np.linspace(_hz_to_mel(np.array([fmin]))[0], _hz_to_mel(np.array([fmax]))[0], n_mels + 2)
    hz_pts = _mel_to_hz(mels)
    fb = np.zeros((n_mels, len(freqs)), dtype=np.float64)
    for m in range(n_mels):
        f_l, f_c, f_r = hz_pts[m], hz_pts[m + 1], hz_pts[m + 2]
        up = (freqs - f_l) / max(1e-9, f_c - f_l)
        dn = (f_r - freqs) / max(1e-9, f_r - f_c)
        fb[m] = np.maximum(0.0, np.minimum(up, dn))
    return fb


_MEL_CACHE: dict[int, np.ndarray] = {}


def _mel_fb(sr: int) -> np.ndarray:
    if sr not in _MEL_CACHE:
        _MEL_CACHE[sr] = _build_mel_filterbank(sr, n_fft=2048, n_mels=32)
    return _MEL_CACHE[sr]


def analyze_clip(
    seg: np.ndarray,
    sr: int = SR,
    f0_band: tuple[float, float] = (75.0, 440.0),
    low_band: tuple[float, float] = (100.0, 350.0),
) -> dict[str, Any]:
    """Compute active RMS, peak, autocorrelation F0 median/IQR, room tilt, and MFCC timbre embedding."""
    mono = seg.mean(axis=1) if seg.ndim == 2 else np.asarray(seg, dtype=np.float64)
    if len(mono) < int(0.05 * sr):
        return {
            "dur": round(len(mono) / float(sr), 3),
            "active_rms_db": -99.0,
            "peak_db": -99.0,
            "f0_med": 0.0,
            "f0_iqr": 0.0,
            "centroid_hz": 0.0,
            "low_band_db": 0.0,
            "mid_band_db": 0.0,
            "room_tilt_db": 0.0,
            "embedding": None,
        }

    peak_db = 20.0 * math.log10(float(np.max(np.abs(mono)) + 1e-12))
    n_fft = 2048
    hop = max(1, int(0.010 * sr))
    win = np.hanning(n_fft)
    seg_pad = np.pad(mono, (0, n_fft - len(mono))) if len(mono) < n_fft else mono
    n_frames = max(1, (len(seg_pad) - n_fft) // hop + 1)

    raw_rms = np.array([math.sqrt(float(np.mean(seg_pad[k * hop : k * hop + n_fft] ** 2) + 1e-12)) for k in range(n_frames)])
    max_fr_rms = float(np.max(raw_rms) + 1e-12)
    active_thresh = max(10.0 ** (-48.0 / 20.0), max_fr_rms * (10.0 ** (-22.0 / 20.0)))
    active_mask = raw_rms >= active_thresh
    if not np.any(active_mask):
        active_mask = raw_rms >= max_fr_rms * 0.25

    active_rms_db = 20.0 * math.log10(float(np.sqrt(np.mean(raw_rms[active_mask] ** 2) + 1e-12)))

    nyq = sr / 2.0
    sos = butter(2, [65.0 / nyq, min(900.0, nyq * 0.9) / nyq], btype="bandpass", output="sos")
    seg_bp = sosfiltfilt(sos, seg_pad) if len(seg_pad) > 24 else seg_pad

    freqs = rfftfreq(n_fft, 1.0 / sr)
    mel_fb = _mel_fb(sr)
    f0_lo, f0_hi = f0_band
    lag_lo = max(2, int(sr / f0_hi))
    lag_hi = min(n_fft - 2, int(sr / f0_lo))

    m_all = (freqs >= 80.0) & (freqs <= 10000.0)
    m_low = (freqs >= low_band[0]) & (freqs < low_band[1])
    m_mid = (freqs >= 1000.0) & (freqs < 4000.0)
    m_cent = (freqs >= 120.0) & (freqs <= 8000.0)

    frame_f0: list[float] = []
    frame_cent: list[float] = []
    frame_mfcc: list[np.ndarray] = []
    frame_low_db: list[float] = []
    frame_mid_db: list[float] = []

    for k in np.where(active_mask)[0]:
        fr = seg_pad[k * hop : k * hop + n_fft] * win
        spec = np.abs(rfft(fr))
        power = spec**2 + 1e-12

        cent = float(np.sum(freqs[m_cent] * spec[m_cent]) / (np.sum(spec[m_cent]) + 1e-12))
        frame_cent.append(cent)
        p_tot = float(np.sum(power[m_all]) + 1e-12)
        frame_low_db.append(10.0 * math.log10(float(np.sum(power[m_low]) + 1e-12) / p_tot))
        frame_mid_db.append(10.0 * math.log10(float(np.sum(power[m_mid]) + 1e-12) / p_tot))

        mel_e = np.log(np.dot(mel_fb, power) + 1e-10)
        frame_mfcc.append(dct(mel_e, type=2, norm="ortho")[1:21])

        fr_bp = seg_bp[k * hop : k * hop + n_fft] * win
        ac = np.correlate(fr_bp, fr_bp, mode="full")[n_fft - 1 :]
        if ac[0] > 1e-10 and lag_hi < len(ac) and lag_hi > lag_lo:
            ac_norm = ac / ac[0]
            sub = ac_norm[lag_lo : lag_hi + 1]
            pk_i = int(np.argmax(sub))
            if sub[pk_i] > 0.42:
                lag = float(lag_lo + pk_i)
                if 0 < pk_i < len(sub) - 1:
                    y0, y1, y2 = sub[pk_i - 1], sub[pk_i], sub[pk_i + 1]
                    denom = y0 - 2.0 * y1 + y2
                    if abs(denom) > 1e-9:
                        lag += 0.5 * (y0 - y2) / denom
                frame_f0.append(sr / lag)

    f0_med = float(np.median(frame_f0)) if frame_f0 else 0.0
    f0_iqr = float(np.percentile(frame_f0, 75) - np.percentile(frame_f0, 25)) if len(frame_f0) >= 4 else 0.0
    cent_med = float(np.median(frame_cent)) if frame_cent else 0.0
    low_med = float(np.median(frame_low_db)) if frame_low_db else 0.0
    mid_med = float(np.median(frame_mid_db)) if frame_mid_db else 0.0

    emb: list[float] | None = None
    if frame_mfcc:
        mat = np.vstack(frame_mfcc)
        mu = np.mean(mat, axis=0)
        sd = np.std(mat, axis=0) * 0.35
        f0_feat = (math.log2(max(60.0, f0_med) / 160.0) * 3.0) if f0_med > 0 else 0.0
        c_feat = math.log2(max(300.0, cent_med) / 1800.0) * 1.5
        vec = np.concatenate([mu, sd, [f0_feat, c_feat]])
        emb = (vec / (float(np.linalg.norm(vec)) + 1e-12)).tolist()

    return {
        "dur": round(len(mono) / float(sr), 3),
        "active_rms_db": round(active_rms_db, 2),
        "peak_db": round(peak_db, 2),
        "f0_med": round(f0_med, 1),
        "f0_iqr": round(f0_iqr, 1),
        "centroid_hz": round(cent_med, 0),
        "low_band_db": round(low_med, 1),
        "mid_band_db": round(mid_med, 1),
        "room_tilt_db": round(low_med - mid_med, 1),
        "embedding": emb,
    }


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / ((np.linalg.norm(a) * np.linalg.norm(b)) + 1e-12))


def evaluate_clips(
    records: list[dict[str, Any]],
    *,
    pitch_ladder: list[str] | None = None,
    soft_ids: set[str] | None = None,
    enforce_single_take: bool = True,
) -> dict[str, Any]:
    """Evaluate speaker baselines, single-take provenance, pitch ladder, room tilt, and turn jumps."""
    soft_ids = soft_ids or set()
    by_spk: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        by_spk.setdefault(r["speaker"], []).append(r)

    all_conv_embs = [
        np.array(r["embedding"])
        for r in records
        if r.get("embedding") is not None and not r.get("soft") and r["id"] not in soft_ids
    ]
    global_mean = np.mean(all_conv_embs, axis=0) if len(all_conv_embs) >= 6 else np.zeros(42)

    def _cmn(raw_emb: list[float]) -> np.ndarray:
        v = np.array(raw_emb) - global_mean
        return v / (np.linalg.norm(v) + 1e-12)

    baselines: dict[str, dict[str, Any]] = {}
    centroids: dict[str, np.ndarray] = {}
    for spk, items in by_spk.items():
        conv = [x for x in items if not x.get("soft") and x["id"] not in soft_ids] or items
        rms_vals = [x["active_rms_db"] for x in conv if x["active_rms_db"] > -60]
        f0_vals = [x["f0_med"] for x in conv if x["f0_med"] > 0]
        cent_vals = [x["centroid_hz"] for x in conv if x["centroid_hz"] > 0]
        low_vals = [x["low_band_db"] for x in conv]
        mid_vals = [x["mid_band_db"] for x in conv]
        tilt_vals = [x["room_tilt_db"] for x in conv]
        embs = [_cmn(x["embedding"]) for x in conv if x.get("embedding") is not None]
        if embs:
            c = np.mean(embs, axis=0)
            centroids[spk] = c / (np.linalg.norm(c) + 1e-12)
        take_names = [str(x.get("take", "")).strip() for x in items]
        takes_used = sorted({t for t in take_names if t})
        unnamed = sum(1 for t in take_names if not t)
        # Without take names on every clip, one take cannot be told from several: report unknown.
        single_take_ok: bool | None = False if len(takes_used) > 1 else (None if unnamed else True)
        baselines[spk] = {
            "count": len(items),
            "takes_used": takes_used,
            "clips_without_take": unnamed,
            "single_take_ok": single_take_ok,
            "median_rms_db": round(float(np.median(rms_vals)), 2) if rms_vals else -99.0,
            "rms_std_db": round(float(np.std(rms_vals)), 2) if rms_vals else 0.0,
            "median_f0_hz": round(float(np.median(f0_vals)), 1) if f0_vals else 0.0,
            "median_centroid_hz": round(float(np.median(cent_vals)), 0) if cent_vals else 0.0,
            "median_low_db": round(float(np.median(low_vals)), 1) if low_vals else 0.0,
            "median_mid_db": round(float(np.median(mid_vals)), 1) if mid_vals else 0.0,
            "median_room_tilt_db": round(float(np.median(tilt_vals)), 1) if tilt_vals else 0.0,
        }

    sep_matrix = {s1: {s2: round(_cosine(c1, c2), 4) for s2, c2 in centroids.items()} for s1, c1 in centroids.items()}

    summary = {"PASS": 0, "WARN": 0, "FAIL": 0}
    for idx, r in enumerate(records):
        spk = r["speaker"]
        b = baselines[spk]
        is_soft = bool(r.get("soft")) or (r["id"] in soft_ids)
        rms_delta = round(r["active_rms_db"] - b["median_rms_db"], 2)
        f0_ratio = ((r["f0_med"] - b["median_f0_hz"]) / b["median_f0_hz"]) if (r["f0_med"] > 0 and b["median_f0_hz"] > 0) else 0.0
        cent_ratio = (
            ((r["centroid_hz"] - b["median_centroid_hz"]) / b["median_centroid_hz"])
            if (r["centroid_hz"] > 0 and b["median_centroid_hz"] > 0)
            else 0.0
        )

        sim_own = 0.0
        sim_other_max = 0.0
        closest_other = ""
        if r.get("embedding") is not None and spk in centroids:
            v = _cmn(r["embedding"])
            sim_own = _cosine(v, centroids[spk])
            for o_spk, o_c in centroids.items():
                if o_spk != spk:
                    s = _cosine(v, o_c)
                    if s > sim_other_max:
                        sim_other_max = s
                        closest_other = o_spk
        margin = sim_own - sim_other_max

        reasons: list[str] = []
        status = "PASS"

        if enforce_single_take and len(b["takes_used"]) > 1 and r.get("take") and r["take"] != b["takes_used"][0]:
            status = "FAIL"
            reasons.append(f"cross_session_splice({r['take']})")

        if is_soft:
            if r["active_rms_db"] < b["median_rms_db"] - 14.0:
                status = "FAIL"
                reasons.append(f"soft_too_quiet({rms_delta:+.1f}dB)")
        else:
            if abs(rms_delta) > 4.2:
                status = "FAIL"
                reasons.append(f"rms_outlier({rms_delta:+.1f}dB)")
            elif abs(rms_delta) > 3.2:
                status = "WARN" if status == "PASS" else status
                reasons.append(f"rms_drift({rms_delta:+.1f}dB)")

            if abs(f0_ratio) > 0.28 and r["dur"] >= 0.65:
                status = "WARN" if status == "PASS" else status
                reasons.append(f"f0_shift({f0_ratio:+.0%})")
            if abs(cent_ratio) > 0.42 and r["dur"] >= 0.65:
                status = "WARN" if status == "PASS" else status
                reasons.append(f"timbre_shift({cent_ratio:+.0%})")

            low_dev = r["low_band_db"] - b["median_low_db"]
            mid_dev = r["mid_band_db"] - b["median_mid_db"]
            tilt_dev = r["room_tilt_db"] - b["median_room_tilt_db"]
            if r["dur"] >= 0.90 and (abs(low_dev) > 5.5 or abs(mid_dev) > 5.5 or abs(tilt_dev) > 6.5):
                status = "WARN" if status == "PASS" else status
                reasons.append(f"room_shift(lo={low_dev:+.1f},mid={mid_dev:+.1f},tilt={tilt_dev:+.1f}dB)")

            if r.get("embedding") is not None and len(centroids) > 1:
                if margin < 0.05 and r["dur"] >= 0.55:
                    status = "FAIL"
                    reasons.append(f"voice_bleed_vs_{closest_other}(m={margin:+.3f})")
                elif sim_own < 0.25 and r["dur"] >= 0.65:
                    status = "FAIL"
                    reasons.append(f"low_id_sim({sim_own:.3f})")
                elif sim_own < 0.42 and r["dur"] >= 0.65:
                    status = "WARN" if status == "PASS" else status
                    reasons.append(f"id_drift({sim_own:.3f})")

        turn_jump = 0.0
        if idx > 0 and r.get("scene") == records[idx - 1].get("scene"):
            prev = records[idx - 1]
            prev_soft = bool(prev.get("soft")) or (prev["id"] in soft_ids)
            if not is_soft and not prev_soft:
                turn_jump = round(r["active_rms_db"] - prev["active_rms_db"], 2)
                if abs(turn_jump) > 5.5:
                    status = "FAIL"
                    reasons.append(f"scene_jump({turn_jump:+.1f}dB)")
                elif abs(turn_jump) > 4.2:
                    status = "WARN" if status == "PASS" else status
                    reasons.append(f"scene_step({turn_jump:+.1f}dB)")

        r["rms_delta_db"] = rms_delta
        r["sim_own"] = round(sim_own, 4)
        r["sim_margin"] = round(margin, 4)
        r["turn_jump_db"] = turn_jump
        r["status"] = status
        r["reasons"] = reasons
        summary[status] += 1

    provenance_notes: list[str] = []
    if enforce_single_take:
        for spk, b in baselines.items():
            if b["single_take_ok"] is None:
                provenance_notes.append(
                    f"{spk}: {b['clips_without_take']} of {b['count']} clip(s) carry no take name, "
                    "so single-take provenance was not verified"
                )
                summary["WARN"] += 1

    ladder_result: dict[str, Any] = {"checked": False, "passed": True, "order": [], "detail": ""}
    if pitch_ladder and len(pitch_ladder) >= 2:
        present = [s for s in pitch_ladder if s in baselines and baselines[s]["median_f0_hz"] > 0]
        if len(present) < 2:
            ladder_result["detail"] = (
                f"not checked: only {len(present)} of the listed speakers ({', '.join(pitch_ladder)}) "
                "have voiced clips in this audit"
            )
        if len(present) >= 2:
            f0s = [baselines[s]["median_f0_hz"] for s in present]
            ok = all(f0s[i] < f0s[i + 1] for i in range(len(f0s) - 1))
            detail = " < ".join(f"{s}({baselines[s]['median_f0_hz']:.1f}Hz)" for s in present)
            ladder_result = {
                "checked": True,
                "passed": ok,
                "order": present,
                "f0_hz": {s: baselines[s]["median_f0_hz"] for s in present},
                "detail": detail,
            }
            if not ok:
                summary["FAIL"] += 1

    clean_records = [{k: v for k, v in r.items() if k not in ("embedding", "_audio")} for r in records]
    overall = "FAIL" if summary["FAIL"] > 0 else ("WARN" if summary["WARN"] > 0 else "PASS")

    return {
        "overall_status": overall,
        "summary": summary,
        "pitch_ladder": ladder_result,
        "provenance_notes": provenance_notes,
        "baselines": baselines,
        "inter_speaker_cosine": sep_matrix,
        "clips": clean_records,
    }


def export_ear_reels(
    records: list[dict[str, Any]],
    out_dir: str,
    sr: int = SR,
    gap_sec: float = 0.35,
) -> dict[str, dict[str, Any]]:
    """Export per-speaker back-to-back ear-reel MP3s and cue sheets."""
    os.makedirs(out_dir, exist_ok=True)
    gap = np.zeros(int(round(gap_sec * sr)), dtype=np.float64)
    speakers = sorted({r["speaker"] for r in records})
    reels: dict[str, dict[str, Any]] = {}

    for spk in speakers:
        parts: list[np.ndarray] = []
        cues: list[dict[str, Any]] = []
        t_cur = 0.0
        for r in records:
            if r["speaker"] != spk or "_audio" not in r:
                continue
            seg = r["_audio"]
            dur = len(seg) / float(sr)
            cues.append(
                {
                    "id": r["id"],
                    "reel_start": round(t_cur, 2),
                    "reel_end": round(t_cur + dur, 2),
                    "text": r.get("text", r.get("canon", "")),
                    "take": r.get("take", ""),
                    "status": r.get("status", "?"),
                    "rms_db": r.get("active_rms_db"),
                }
            )
            parts.extend([seg, gap])
            t_cur += dur + gap_sec
        if not parts:
            continue
        full = np.concatenate(parts)
        mp3_path = os.path.join(out_dir, f"reel_{spk}.mp3")
        with tempfile.TemporaryDirectory(prefix="harness_reel_") as td:
            wav_p = os.path.join(td, f"reel_{spk}.wav")
            _note_overs(f"reel_{spk}.mp3 clipped at full scale", full, limit=0.99)
            wavfile.write(wav_p, sr, np.clip(full, -0.99, 0.99).astype(np.float32))
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", wav_p, "-b:a", "192k", mp3_path], check=True)
        reels[spk] = {"mp3": mp3_path, "dur": round(len(full) / float(sr), 2), "count": len(cues), "cues": cues}
    return reels


def _resolve_clip_path(entry: dict[str, Any], base_dir: str) -> str:
    """Find a manifest clip on disk whatever directory the audit runs from.

    `file` is relative to the manifest. `path` may be absolute, relative to the manifest, or
    (older manifests) relative to the directory `slice` was run from.
    """
    candidates: list[str] = []
    name = str(entry.get("file") or "")
    path = str(entry.get("path") or "")
    if name:
        candidates.append(os.path.join(base_dir, name))
    if path:
        if os.path.isabs(path):
            candidates.append(path)
        else:
            candidates += [
                os.path.join(base_dir, path),
                os.path.join(base_dir, os.path.basename(path)),
                os.path.abspath(path),
            ]
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    raise FileNotFoundError(f"Clip {entry.get('id')!r}: no audio file at any of {candidates}")


def _load_clips_from_source(source_path: str, audio_override: str | None = None, sr: int = SR) -> list[dict[str, Any]]:
    """Load clip segments from a manifest JSON (timing.json or clip list) or directory of audio files."""
    items: list[dict[str, Any]] = []
    if os.path.isdir(source_path):
        manifest_p = os.path.join(source_path, "clips_manifest.json")
        if os.path.exists(manifest_p):
            return _load_clips_from_source(manifest_p, audio_override=audio_override, sr=sr)
        exts = (".wav", ".mp3", ".flac", ".m4a")
        for root, _, files in os.walk(source_path):
            rel_dir = os.path.relpath(root, source_path)
            for fn in sorted(files):
                if not fn.lower().endswith(exts):
                    continue
                full_p = os.path.join(root, fn)
                stem = os.path.splitext(fn)[0]
                spk = rel_dir.split(os.sep)[0] if rel_dir != "." else (stem.split("_")[0] if "_" in stem else "speaker")
                items.append({"id": stem, "speaker": spk, "path": full_p, "scene": rel_dir, "take": ""})
    else:
        base_dir = os.path.dirname(os.path.abspath(source_path))
        with open(source_path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            raw_clips = data
            stem_audio_path = audio_override
        elif isinstance(data, dict) and "phrases" in data:
            phrases = data["phrases"]
            raw_clips = (
                [{"id": pid, **p} for pid, p in phrases.items()] if isinstance(phrases, dict) else list(phrases)
            )
            stem_audio_path = audio_override or data.get("audio_path") or os.path.join(base_dir, "voice_assembled.wav")
        elif isinstance(data, dict) and "clips" in data:
            raw_clips = list(data["clips"])
            stem_audio_path = audio_override or data.get("audio_path")
        elif isinstance(data, dict) and "turns" in data:
            raw_clips = [t for t in data["turns"] if not str(t.get("id", "")).startswith("_warmup")]
            stem_audio_path = audio_override or os.path.join(base_dir, f"{data.get('name', '')}.wav")
        else:
            raise ValueError(f"Unrecognized clips manifest structure in {source_path}")

        stem_audio: np.ndarray | None = None
        if stem_audio_path and os.path.exists(stem_audio_path):
            stem_audio = load_audio_f64(stem_audio_path, sr=sr, stereo=False)

        for entry in raw_clips:
            e = dict(entry)
            if e.get("path") or e.get("file"):
                e["_audio"] = load_audio_f64(_resolve_clip_path(e, base_dir), sr=sr, stereo=False)
            elif stem_audio is not None and "start" in e and "end" in e:
                i0 = max(0, int(round(float(e.get("clip_start", e["start"])) * sr)))
                i1 = min(len(stem_audio), int(round(float(e.get("clip_end", e["end"])) * sr)))
                e["_audio"] = stem_audio[i0:i1]
            else:
                raise ValueError(f"Clip {e.get('id')} has neither 'path' nor audio stem span")
            items.append(e)

    for it in items:
        if "_audio" not in it:
            it["_audio"] = load_audio_f64(it["path"], sr=sr, stereo=False)
    return items


def audit_voices(
    source_path: str,
    out_dir: str,
    *,
    audio_path: str | None = None,
    pitch_ladder: list[str] | None = None,
    soft_ids: set[str] | None = None,
    enforce_single_take: bool = True,
    sr: int = SR,
) -> dict[str, Any]:
    """Audit speaker/take consistency and export per-speaker ear-reel MP3s + JSON report."""
    os.makedirs(out_dir, exist_ok=True)
    clips = _load_clips_from_source(source_path, audio_override=audio_path, sr=sr)
    records: list[dict[str, Any]] = []
    for c in clips:
        metrics = analyze_clip(c["_audio"], sr=sr)
        rec = {
            **metrics,
            "id": str(c.get("id", f"clip_{len(records):03d}")),
            "speaker": str(c.get("speaker", "speaker")),
            "take": str(c.get("take", "")),
            "scene": str(c.get("scene", "default")),
            "text": str(c.get("text", c.get("canon", ""))),
            "soft": bool(c.get("soft", False)),
            "_audio": c["_audio"],
        }
        records.append(rec)

    report = evaluate_clips(
        records,
        pitch_ladder=pitch_ladder,
        soft_ids=soft_ids,
        enforce_single_take=enforce_single_take,
    )
    reels = export_ear_reels(records, out_dir, sr=sr)
    report["reels"] = {k: {"mp3": v["mp3"], "dur": v["dur"], "count": v["count"]} for k, v in reels.items()}

    out_json = os.path.join(out_dir, "voice_audit.json")
    cues_json = os.path.join(out_dir, "reel_cues.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    with open(cues_json, "w", encoding="utf-8") as f:
        json.dump(reels, f, indent=2)
    report["artifacts"] = {"audit_json": out_json, "reel_cues_json": cues_json}
    return report
