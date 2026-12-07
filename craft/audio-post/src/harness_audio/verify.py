"""Zero-coupling broadcast and phone-speaker audio QA verifier and diagnostics renderer."""

from __future__ import annotations

import json
import math
import os
import subprocess
import tempfile
from typing import Any

import numpy as np
from PIL import Image, ImageDraw
from scipy.io import wavfile
from scipy.signal import get_window

from .dsp import SR, _note_overs, bandpass, load_audio_f64, measure_lufs, probe_audio

# Dual-mono fold-down of a stereo programme, measured by the same meter as the stereo figure.
_MONO_FOLD_FILTER = "aformat=channel_layouts=stereo,pan=stereo|c0=0.5*c0+0.5*c1|c1=0.5*c0+0.5*c1"


def _frame_mean_square(arr: np.ndarray, hop: int, chunk_frames: int = 4096) -> np.ndarray:
    """Per-frame mean square (per channel for 2-D input), without holding a squared copy of the file."""
    n_f = len(arr) // hop
    if arr.ndim == 1:
        out = np.empty(n_f, dtype=np.float64)
        for i in range(0, n_f, chunk_frames):
            j = min(n_f, i + chunk_frames)
            blk = arr[i * hop : j * hop].reshape(j - i, hop)
            out[i:j] = np.einsum("fh,fh->f", blk, blk) / float(hop)
        return out
    out = np.empty((n_f, arr.shape[1]), dtype=np.float64)
    for i in range(0, n_f, chunk_frames):
        j = min(n_f, i + chunk_frames)
        blk = arr[i * hop : j * hop].reshape(j - i, hop, arr.shape[1])
        out[i:j] = np.einsum("fhc,fhc->fc", blk, blk) / float(hop)
    return out


def _runs(mask: np.ndarray, min_len: int) -> list[tuple[int, int]]:
    """Return [start, end) index pairs of True runs at least min_len long."""
    if mask.size == 0:
        return []
    edges = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
    starts = np.where(edges == 1)[0]
    ends = np.where(edges == -1)[0]
    return [(int(s), int(e)) for s, e in zip(starts, ends) if e - s >= min_len]


def detect_digital_black(
    stereo: np.ndarray,
    sr: int = SR,
    thresh_dbfs: float = -75.0,
    min_ms: float = 250.0,
    active_edge_dbfs: float = -55.0,
) -> dict[str, Any]:
    """Detect intervals < thresh_dbfs lasting >= min_ms inside active program bounds.

    A dropout is reported when both channels together fall below the threshold ("L+R"),
    and also when one channel alone does while the other keeps playing ("L" or "R").
    `floor_dbfs` is the 10th-percentile frame level of the rest of the programme; a floor
    well above the threshold means the mix carries a continuous bed.
    """
    hop_s = 0.010
    hop = max(1, int(round(hop_s * sr)))
    n_f = len(stereo) // hop
    if n_f == 0:
        return {"active_start_sec": 0.0, "active_end_sec": 0.0, "dropouts": [], "floor_dbfs": None}

    ms = _frame_mean_square(stereo, hop)
    rms_db = 10.0 * np.log10(np.mean(ms, axis=1) + 1e-18)
    ch_db = 10.0 * np.log10(ms + 1e-18)

    active_idx = np.where(rms_db >= active_edge_dbfs)[0]
    if len(active_idx) == 0:
        active_idx = np.where(rms_db >= thresh_dbfs)[0]
    if len(active_idx) < 2:
        return {
            "active_start_sec": 0.0,
            "active_end_sec": round(len(stereo) / sr, 3),
            "dropouts": [],
            "floor_dbfs": None,
        }

    i_start = int(active_idx[0])
    i_end = int(active_idx[-1])
    # Inset active bounds slightly so head/tail fade ramps never trigger false positives.
    inset = min(10, (i_end - i_start) // 10)
    b0 = i_start + inset
    b1 = i_end - inset

    min_frames = max(1, int(math.ceil((min_ms / 1000.0) / hop_s)))
    joint_db = rms_db[b0 : b1 + 1]
    in_dropout = np.zeros(len(joint_db), dtype=bool)

    def _entry(r0: int, r1: int, level: np.ndarray, channels: str) -> dict[str, Any]:
        t0 = (b0 + r0) * hop_s
        t1 = (b0 + r1) * hop_s
        return {
            "start_sec": round(t0, 3),
            "end_sec": round(t1, 3),
            "dur_ms": round((t1 - t0) * 1000.0, 1),
            "min_dbfs": round(max(-120.0, float(np.min(level[r0:r1]))), 2),
            "channels": channels,
        }

    dropouts: list[dict[str, Any]] = []
    joint_runs = _runs(joint_db < thresh_dbfs, min_frames)
    for r0, r1 in joint_runs:
        dropouts.append(_entry(r0, r1, joint_db, "L+R"))
        in_dropout[r0:r1] = True

    # One channel going silent while the other plays never pulls the joint level under the threshold.
    for c, name in enumerate(("L", "R")[: stereo.shape[1]]):
        level = ch_db[b0 : b1 + 1, c]
        for r0, r1 in _runs(level < thresh_dbfs, min_frames):
            shared = sum(max(0, min(r1, j1) - max(r0, j0)) for j0, j1 in joint_runs)
            if shared * 2 > (r1 - r0):
                continue
            dropouts.append(_entry(r0, r1, level, name))
            in_dropout[r0:r1] = True
    dropouts.sort(key=lambda d: (d["start_sec"], d["channels"]))

    rest = joint_db[~in_dropout]
    floor_dbfs = round(max(-120.0, float(np.percentile(rest, 10.0))), 1) if rest.size else None

    return {
        "active_start_sec": round(b0 * hop_s, 3),
        "active_end_sec": round(b1 * hop_s, 3),
        "dropouts": dropouts,
        "floor_dbfs": floor_dbfs,
    }


def _phase_correlation(left: np.ndarray, right: np.ndarray, floor: float, chunk: int = 1 << 20) -> float:
    """L/R correlation over audible samples, accumulated in chunks to avoid full-length temporaries."""
    s_lr = s_ll = s_rr = 0.0
    seen = False
    for i in range(0, len(left), chunk):
        l_c = left[i : i + chunk]
        r_c = right[i : i + chunk]
        mask = np.maximum(np.abs(l_c), np.abs(r_c)) > floor
        if not mask.any():
            continue
        seen = True
        l_a = l_c[mask]
        r_a = r_c[mask]
        s_lr += float(np.dot(l_a, r_a))
        s_ll += float(np.dot(l_a, l_a))
        s_rr += float(np.dot(r_a, r_a))
    if not seen:
        for i in range(0, len(left), chunk):
            l_c = np.ascontiguousarray(left[i : i + chunk])
            r_c = np.ascontiguousarray(right[i : i + chunk])
            s_lr += float(np.dot(l_c, r_c))
            s_ll += float(np.dot(l_c, l_c))
            s_rr += float(np.dot(r_c, r_c))
    return s_lr / (math.sqrt(s_ll * s_rr) + 1e-18)


def compute_phase_and_mono_folddown(
    stereo: np.ndarray,
    stereo_lufs: float,
    sr: int = SR,
    source_channels: int = 2,
    source_path: str | None = None,
) -> dict[str, float]:
    """Compute stereo L/R phase correlation and stereo-vs-mono fold-down loudness delta.

    With `source_path` the fold-down is metered straight from the file; otherwise it is
    rendered from `stereo` to a temporary WAV first.
    """
    # Restrict phase correlation to audible samples (> -65 dBFS) so silence tails don't bias it.
    phase_corr = _phase_correlation(stereo[:, 0], stereo[:, 1], 10.0 ** (-65.0 / 20.0))

    if source_channels <= 1:
        return {
            "phase_correlation": 1.0,
            "mono_folddown_lufs": round(stereo_lufs, 3),
            "mono_folddown_delta_db": 0.0,
        }

    # Dual-mono [M, M] preserves ITU-R BS.1770 2-channel weighting so L == R gives exact 0.00 dB delta.
    if source_path:
        m_mono = measure_lufs(source_path, pre_filter=_MONO_FOLD_FILTER, true_peak=False)
    else:
        mono = 0.5 * (stereo[:, 0] + stereo[:, 1])
        with tempfile.TemporaryDirectory(prefix="harness_mono_") as td:
            mono_wav = os.path.join(td, "dual_mono.wav")
            wavfile.write(mono_wav, sr, np.stack([mono, mono], axis=1).astype(np.float32))
            m_mono = measure_lufs(mono_wav, true_peak=False)

    mono_lufs = m_mono["I"]
    if mono_lufs <= -90.0:
        delta_db = 99.0
    else:
        delta_db = max(0.0, stereo_lufs - mono_lufs)

    return {
        "phase_correlation": round(phase_corr, 4),
        "mono_folddown_lufs": round(mono_lufs, 3),
        "mono_folddown_delta_db": round(delta_db, 3),
    }


def evaluate_phone_translation(
    stereo: np.ndarray,
    sr: int = SR,
    voice_stem: np.ndarray | None = None,
    bed_stem: np.ndarray | None = None,
    preview_mp3_path: str | None = None,
    mono: np.ndarray | None = None,
) -> tuple[dict[str, Any], np.ndarray, np.ndarray | None, np.ndarray | None]:
    """Sum to mono, apply 4th-order Butterworth 300-3400 Hz phone bandpass, and score intelligibility."""
    if mono is None:
        mono = 0.5 * (stereo[:, 0] + stereo[:, 1])
    phone_sig = bandpass(mono, 300.0, 3400.0, sr=sr, order=4)

    # Active broadband mask (> -60 dBFS on 20 ms frames)
    hop = max(1, int(round(0.020 * sr)))
    if len(mono) >= hop:
        e_total_f = _frame_mean_square(mono, hop)
        e_phone_f = _frame_mean_square(phone_sig, hop)
    else:
        e_total_f = np.array([float(np.mean(mono**2))]) if len(mono) else np.zeros(1)
        e_phone_f = np.array([float(np.mean(phone_sig**2))]) if len(phone_sig) else np.zeros(1)
    active = e_total_f > 10.0 ** (-60.0 / 10.0)
    if not np.any(active):
        active = np.ones(len(e_total_f), dtype=bool)

    e_total = float(np.sum(e_total_f[active]) + 1e-18)
    e_phone = float(np.sum(e_phone_f[active]) + 1e-18)
    presence_ratio = min(1.0, e_phone / e_total)
    presence_db = 10.0 * math.log10(max(1e-12, presence_ratio))

    voice_phone: np.ndarray | None = None
    bed_phone: np.ndarray | None = None
    voice_bed_snr_db: float | None = None

    if voice_stem is not None:
        v_mono = voice_stem.mean(axis=1) if voice_stem.ndim == 2 else voice_stem
        voice_phone = bandpass(v_mono, 300.0, 3400.0, sr=sr, order=4)
    if bed_stem is not None:
        b_mono = bed_stem.mean(axis=1) if bed_stem.ndim == 2 else bed_stem
        bed_phone = bandpass(b_mono, 300.0, 3400.0, sr=sr, order=4)

    if voice_phone is not None and bed_phone is not None:
        n = min(len(voice_phone), len(bed_phone))
        nf = max(1, n // hop)
        ev = _frame_mean_square(voice_phone[: nf * hop], hop) if n >= hop else np.array([float(np.mean(voice_phone[:n] ** 2))])
        eb = _frame_mean_square(bed_phone[: nf * hop], hop) if n >= hop else np.array([float(np.mean(bed_phone[:n] ** 2))])
        v_mask = ev > 10.0 ** (-45.0 / 10.0)
        if not np.any(v_mask):
            v_mask = ev > float(np.max(ev)) * 0.01
        v_sum = float(np.sum(ev[v_mask]) + 1e-18)
        b_sum = float(np.sum(eb[v_mask]) + 1e-18)
        voice_bed_snr_db = round(10.0 * math.log10(v_sum / b_sum), 2)

    if preview_mp3_path:
        parent = os.path.dirname(os.path.abspath(preview_mp3_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="harness_phone_") as td:
            tmp_wav = os.path.join(td, "phone.wav")
            _note_overs("phone_preview.mp3 clipped at full scale", phone_sig, limit=0.999)
            wavfile.write(tmp_wav, sr, np.clip(phone_sig, -0.999, 0.999).astype(np.float32))
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", tmp_wav, "-ac", "1", "-c:a", "libmp3lame", "-b:a", "192k", preview_mp3_path],
                check=True,
            )

    metrics = {
        "band_hz": [300, 3400],
        "filter_order": 4,
        "speech_band_presence_pct": round(presence_ratio * 100.0, 2),
        "speech_band_presence_db": round(presence_db, 2),
        "voice_to_bed_snr_db": voice_bed_snr_db,
    }
    return metrics, phone_sig, voice_phone, bed_phone


def _panel_spectrogram(
    mono: np.ndarray,
    sr: int,
    max_cols: int,
    f_max: float,
    max_avg: int = 4,
    batch: int = 256,
) -> np.ndarray:
    """Magnitude spectrogram (freq x time) with at most max_cols columns, whatever the programme length.

    Short programmes get the same 75 %-overlap frames as a plain STFT. Longer ones get one column
    per panel pixel, each the RMS of up to max_avg windows spread across that column's span, so
    memory and FFT count stay fixed instead of growing with duration.
    """
    n = len(mono)
    nperseg = int(min(2048, max(256, n // 4)))
    half = nperseg // 2
    win = get_window("hann", nperseg)
    freqs = np.fft.rfftfreq(nperseg, 1.0 / sr)
    f_mask = freqs <= f_max
    if n == 0:
        return np.zeros((int(np.count_nonzero(f_mask)), 1), dtype=np.float64)
    n_cols = int(max(1, min(max_cols, n // max(1, nperseg // 4) + 1)))
    span = (n / (n_cols - 1)) if n_cols > 1 else 0.0
    k_avg = int(min(max_avg, max(1, round(span / nperseg))))

    out = np.empty((int(np.count_nonzero(f_mask)), n_cols), dtype=np.float64)
    offsets = np.arange(nperseg)[None, :]
    for c0 in range(0, n_cols, batch):
        c1 = min(n_cols, c0 + batch)
        acc = np.zeros((c1 - c0, out.shape[0]), dtype=np.float64)
        for j in range(k_avg):
            centers = np.arange(c0, c1) * span + (j * span / k_avg)
            idx = (centers.astype(np.int64) - half)[:, None] + offsets
            frames = np.take(mono, np.clip(idx, 0, max(0, n - 1)))
            frames[(idx < 0) | (idx >= n)] = 0.0
            spec = np.abs(np.fft.rfft(frames * win, axis=1))[:, f_mask]
            acc += spec * spec
        out[:, c0:c1] = np.sqrt(acc / k_avg).T
    return out / float(win.sum())


def render_diagnostics_png(
    out_png: str,
    title: str,
    stereo: np.ndarray,
    phone_sig: np.ndarray,
    report: dict[str, Any],
    sr: int = SR,
    voice_phone: np.ndarray | None = None,
    bed_phone: np.ndarray | None = None,
    mono: np.ndarray | None = None,
) -> None:
    """Render a 2x Retina audio QA card: spectrogram, stereo/mono envelope, and phone-band energy."""
    W, H = 1800, 980
    im = Image.new("RGB", (W, H), (20, 26, 40))
    draw = ImageDraw.Draw(im)

    status = report["overall_status"]
    badge_color = {"PASS": (48, 164, 108), "WARN": (230, 170, 48), "FAIL": (220, 72, 72)}.get(status, (120, 130, 150))
    black_thresh = float(report.get("thresholds", {}).get("black_thresh_dbfs", -75.0))

    draw.rectangle([40, 20, 130, 50], fill=badge_color)
    draw.text((56, 29), status, fill=(14, 18, 26))
    draw.text((146, 26), f"AUDIO POST QA - {title}", fill=(242, 193, 78))

    m = report["metrics"]
    stat_line = (
        f"LUFS: {m['integrated_lufs']:.2f}   |   TP: {m['true_peak_dbtp']:.2f} dBTP   |   "
        f"LRA: {m['lra_lu']:.1f} LU   |   Phase: {m['mono_phase_correlation']:+.3f}   |   "
        f"Mono Delta: {m['mono_folddown_delta_db']:.2f} dB   |   "
        f"Phone 300-3.4k: {m['phone']['speech_band_presence_pct']:.1f}% ({m['phone']['speech_band_presence_db']:+.1f} dB)   |   "
        f"Black Gaps: {len(report['digital_black_dropouts'])}"
    )
    if m["phone"]["voice_to_bed_snr_db"] is not None:
        stat_line += f"   |   Phone V/B SNR: {m['phone']['voice_to_bed_snr_db']:+.1f} dB"
    draw.text((40, 62), stat_line, fill=(228, 234, 244))

    # Panel 1: Log spectrogram (0 - 14 kHz), one column per panel pixel at most
    spec_x, spec_y, spec_w, spec_h = 40, 96, W - 80, 380
    if mono is None:
        mono = 0.5 * (stereo[:, 0] + stereo[:, 1])
    f_max = min(14000.0, sr / 2.0)
    mag_db = 20.0 * np.log10(_panel_spectrogram(mono, sr, spec_w, f_max) + 1e-7)
    norm = np.clip((mag_db + 88.0) / 72.0, 0.0, 1.0)
    norm_img = Image.fromarray((norm[::-1, :] * 255).astype(np.uint8)).resize((spec_w, spec_h), Image.Resampling.BILINEAR)
    na = np.array(norm_img, dtype=np.float32) / 255.0
    rgb = np.zeros((spec_h, spec_w, 3), dtype=np.uint8)
    rgb[:, :, 0] = np.clip(20 + 235 * (na**1.15), 0, 255).astype(np.uint8)
    rgb[:, :, 1] = np.clip(26 + 180 * (na**1.55), 0, 255).astype(np.uint8)
    rgb[:, :, 2] = np.clip(48 + 145 * np.sin(na * math.pi * 0.85), 0, 255).astype(np.uint8)
    im.paste(Image.fromarray(rgb), (spec_x, spec_y))
    draw.rectangle([spec_x, spec_y, spec_x + spec_w, spec_y + spec_h], outline=(90, 108, 140), width=1)
    draw.text((spec_x + 8, spec_y + 8), f"SPECTROGRAM (0 - {f_max/1000:.1f} kHz)", fill=(250, 246, 238))

    for hz, label, col in [
        (7300.0, "7.3 kHz score LPF", (125, 195, 160)),
        (3400.0, "3.4 kHz phone hi", (242, 193, 78)),
        (300.0, "300 Hz phone lo", (242, 193, 78)),
    ]:
        if hz < f_max:
            y = spec_y + int(spec_h * (1.0 - hz / f_max))
            for x in range(spec_x + 4, spec_x + spec_w, 12):
                draw.line([(x, y), (min(spec_x + spec_w, x + 6), y)], fill=col, width=1)
            draw.text((spec_x + spec_w - 155, max(spec_y + 4, y - 14)), label, fill=col)

    # Panel 2: Stereo vs Mono-Folddown RMS Envelope + Digital-Black markers
    ey0, eh = 502, 200
    draw.rectangle([spec_x, ey0, spec_x + spec_w, ey0 + eh], fill=(14, 19, 32), outline=(90, 108, 140), width=1)
    draw.text(
        (spec_x + 8, ey0 + 8),
        f"RMS ENVELOPE - Stereo (Cream) vs Mono Fold-Down (Cyan) | Red Bands = Digital Black (< {black_thresh:g} dBFS)",
        fill=(220, 226, 238),
    )

    dur = max(1e-6, len(stereo) / float(sr))
    for gap in report["digital_black_dropouts"]:
        gx0 = spec_x + int((gap["start_sec"] / dur) * spec_w)
        gx1 = spec_x + max(gx0 - spec_x + 2, int((gap["end_sec"] / dur) * spec_w))
        draw.rectangle([gx0, ey0 + 26, min(spec_x + spec_w, gx1), ey0 + eh - 4], fill=(108, 28, 34))

    bins = spec_w
    spb = len(stereo) / float(bins)
    st_pts, mn_pts, ph_pts = [], [], []
    vp_pts, bp_pts = [], []

    def _to_y(db: float, y_top: int, height: int) -> int:
        return y_top + height - 10 - int(np.clip((db + 84.0) / 80.0, 0.0, 1.0) * (height - 34))

    py0, ph = 724, 180
    for b in range(bins):
        i0 = int(b * spb)
        i1 = max(i0 + 1, min(len(stereo), int((b + 1) * spb)))
        st_db = 20.0 * math.log10(float(np.sqrt(np.mean(stereo[i0:i1] ** 2) + 1e-12)))
        mn_db = 20.0 * math.log10(float(np.sqrt(np.mean(mono[i0:i1] ** 2) + 1e-12)))
        ph_db = 20.0 * math.log10(float(np.sqrt(np.mean(phone_sig[i0:i1] ** 2) + 1e-12)))
        st_pts.append((spec_x + b, _to_y(st_db, ey0, eh)))
        mn_pts.append((spec_x + b, _to_y(mn_db, ey0, eh)))
        ph_pts.append((spec_x + b, _to_y(ph_db, py0, ph)))
        if voice_phone is not None and i0 < len(voice_phone):
            vi1 = max(i0 + 1, min(len(voice_phone), i1))
            v_db = 20.0 * math.log10(float(np.sqrt(np.mean(voice_phone[i0:vi1] ** 2) + 1e-12)))
            vp_pts.append((spec_x + b, _to_y(v_db, py0, ph)))
        if bed_phone is not None and i0 < len(bed_phone):
            bi1 = max(i0 + 1, min(len(bed_phone), i1))
            b_db = 20.0 * math.log10(float(np.sqrt(np.mean(bed_phone[i0:bi1] ** 2) + 1e-12)))
            bp_pts.append((spec_x + b, _to_y(b_db, py0, ph)))

    y_floor = _to_y(black_thresh, ey0, eh)
    for x in range(spec_x + 4, spec_x + spec_w, 10):
        draw.line([(x, y_floor), (min(spec_x + spec_w, x + 5), y_floor)], fill=(180, 72, 72), width=1)
    draw.text((spec_x + spec_w - 115, y_floor - 14), f"{black_thresh:g} dBFS floor", fill=(215, 105, 105))

    draw.line(st_pts, fill=(248, 242, 230), width=2)
    draw.line(mn_pts, fill=(96, 196, 224), width=1)

    # Panel 3: Phone-Speaker (300 - 3400 Hz) Band Energy
    draw.rectangle([spec_x, py0, spec_x + spec_w, py0 + ph], fill=(14, 19, 32), outline=(90, 108, 140), width=1)
    p3_label = "PHONE-SPEAKER TRANSLATION (Mono 4th-Order 300-3400 Hz)"
    if vp_pts and bp_pts:
        p3_label += " - Full Mix (Gold), Voice Stem (Cream), Bed Stem (Teal)"
    draw.text((spec_x + 8, py0 + 8), p3_label, fill=(242, 193, 78))
    if bp_pts:
        draw.line(bp_pts, fill=(95, 180, 165), width=2)
    draw.line(ph_pts, fill=(242, 193, 78), width=2)
    if vp_pts:
        draw.line(vp_pts, fill=(250, 246, 238), width=1)

    # Gate strip at bottom
    gy = 922
    gx = 40
    for gname, g in report["gates"].items():
        c = {"PASS": (48, 164, 108), "WARN": (230, 170, 48), "FAIL": (220, 72, 72)}.get(g["status"], (120, 130, 150))
        tag = f"{gname}: {g['status']}"
        tw = max(140, len(tag) * 7 + 16)
        if gx + tw > W - 40:
            break
        draw.rectangle([gx, gy, gx + tw, gy + 28], fill=(28, 36, 54), outline=c, width=2)
        draw.text((gx + 8, gy + 8), tag, fill=c)
        gx += tw + 10

    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    im.save(out_png)


def _describe_gaps(dropouts: list[dict[str, Any]], limit: int = 4) -> str:
    parts = [
        f"{d['start_sec']:.2f}-{d['end_sec']:.2f}s ({d['dur_ms']:.0f} ms, {d.get('channels', 'L+R')})"
        for d in dropouts[:limit]
    ]
    if len(dropouts) > limit:
        parts.append(f"+{len(dropouts) - limit} more")
    return ", ".join(parts)


def verify_audio(
    input_path: str,
    out_dir: str,
    *,
    voice_stem_path: str | None = None,
    bed_stem_path: str | None = None,
    phone_preview: bool = False,
    target_lufs: float = -16.0,
    lufs_tol: float = 0.6,
    max_tp_dbtp: float = -1.75,
    min_phase_corr: float = 0.70,
    max_mono_delta_db: float = 0.6,
    black_thresh_dbfs: float = -75.0,
    black_min_ms: float = 250.0,
    min_phone_presence_db: float = -12.0,
    min_phone_snr_db: float = 6.0,
    allow_digital_silence: bool = False,
    sr: int = SR,
) -> dict[str, Any]:
    """Run full broadcast + phone-speaker QA on any audio or MP4 file and write report + PNG.

    The loudness and true-peak defaults, and the rule that a mix holds no digital silence,
    are the shortbigwords film master's spec; a project with a different mastering spec passes
    its own. Digital silence inside the programme is a FAIL with each span's time and channel;
    `allow_digital_silence` reports the same spans as WARN for a film with scripted silent beats.
    """
    os.makedirs(out_dir, exist_ok=True)
    probe = probe_audio(input_path)
    stereo = load_audio_f64(input_path, sr=sr, stereo=True)
    lufs = measure_lufs(input_path, target_i=target_lufs, target_tp=max_tp_dbtp)
    black = detect_digital_black(stereo, sr=sr, thresh_dbfs=black_thresh_dbfs, min_ms=black_min_ms)
    phase = compute_phase_and_mono_folddown(
        stereo, lufs["I"], sr=sr, source_channels=probe["channels"], source_path=input_path
    )

    voice_arr = load_audio_f64(voice_stem_path, sr=sr, stereo=False) if voice_stem_path else None
    bed_arr = load_audio_f64(bed_stem_path, sr=sr, stereo=False) if bed_stem_path else None
    preview_path = os.path.join(out_dir, "phone_preview.mp3") if phone_preview else None
    mono = 0.5 * (stereo[:, 0] + stereo[:, 1])
    phone_metrics, phone_sig, voice_phone, bed_phone = evaluate_phone_translation(
        stereo,
        sr=sr,
        voice_stem=voice_arr,
        bed_stem=bed_arr,
        preview_mp3_path=preview_path,
        mono=mono,
    )
    del voice_arr, bed_arr

    gates: dict[str, dict[str, Any]] = {}

    lufs_err = abs(lufs["I"] - target_lufs)
    gates["integrated_lufs"] = {
        "status": "PASS" if lufs_err <= lufs_tol else "FAIL",
        "value": round(lufs["I"], 3),
        "threshold": f"{target_lufs:.1f} +- {lufs_tol:.2f} LUFS",
        "detail": f"delta={lufs['I'] - target_lufs:+.2f} LU",
    }

    gates["true_peak"] = {
        "status": "PASS" if lufs["TP"] <= max_tp_dbtp else "FAIL",
        "value": round(lufs["TP"], 3),
        "threshold": f"<= {max_tp_dbtp:.2f} dBTP",
        "detail": f"margin={max_tp_dbtp - lufs['TP']:+.2f} dB",
    }

    n_gaps = len(black["dropouts"])
    if n_gaps == 0:
        black_status, black_detail = "PASS", "no dropouts"
    else:
        black_status = "WARN" if allow_digital_silence else "FAIL"
        black_detail = _describe_gaps(black["dropouts"])
        floor = black.get("floor_dbfs")
        if floor is not None:
            black_detail += f"; programme floor elsewhere {floor:.0f} dBFS"
        if allow_digital_silence:
            black_detail += "; allowed by --allow-digital-silence"
        else:
            black_detail += "; pass --allow-digital-silence if these are scripted silent beats"
    gates["digital_black"] = {
        "status": black_status,
        "value": n_gaps,
        "threshold": f"0 gaps < {black_thresh_dbfs:.1f} dBFS for >= {black_min_ms:.0f} ms"
        + (" (allowed: reported as WARN)" if allow_digital_silence else ""),
        "detail": black_detail,
    }

    gates["mono_phase"] = {
        "status": "PASS" if phase["phase_correlation"] >= min_phase_corr else "FAIL",
        "value": phase["phase_correlation"],
        "threshold": f">= {min_phase_corr:+.2f}",
        "detail": f"L.R / (||L||||R||) = {phase['phase_correlation']:+.4f}",
    }

    gates["mono_folddown"] = {
        "status": "PASS" if phase["mono_folddown_delta_db"] <= max_mono_delta_db else "FAIL",
        "value": phase["mono_folddown_delta_db"],
        "threshold": f"<= {max_mono_delta_db:.2f} dB loss",
        "detail": f"stereo {lufs['I']:.2f} vs mono {phase['mono_folddown_lufs']:.2f} LUFS",
    }

    p_db = phone_metrics["speech_band_presence_db"]
    p_status = "PASS" if p_db >= min_phone_presence_db else ("WARN" if p_db >= min_phone_presence_db - 4.0 else "FAIL")
    gates["phone_presence"] = {
        "status": p_status,
        "value": p_db,
        "threshold": f">= {min_phone_presence_db:.1f} dB in 300-3400 Hz",
        "detail": f"{phone_metrics['speech_band_presence_pct']:.1f}% energy survives phone speaker",
    }

    if phone_metrics["voice_to_bed_snr_db"] is not None:
        snr = phone_metrics["voice_to_bed_snr_db"]
        snr_status = "PASS" if snr >= min_phone_snr_db else ("WARN" if snr >= min_phone_snr_db - 3.0 else "FAIL")
        gates["phone_voice_bed_snr"] = {
            "status": snr_status,
            "value": snr,
            "threshold": f">= {min_phone_snr_db:.1f} dB",
            "detail": f"voice-to-bed 300-3400 Hz SNR = {snr:+.2f} dB",
        }

    statuses = {g["status"] for g in gates.values()}
    overall = "FAIL" if "FAIL" in statuses else ("WARN" if "WARN" in statuses else "PASS")

    diag_png = os.path.join(out_dir, "audio_diagnostics.png")
    qa_json = os.path.join(out_dir, "audio_qa.json")

    report: dict[str, Any] = {
        "input": os.path.abspath(input_path),
        "overall_status": overall,
        "duration_sec": round(len(stereo) / float(sr), 3),
        "source_probe": probe,
        "metrics": {
            "integrated_lufs": round(lufs["I"], 3),
            "true_peak_dbtp": round(lufs["TP"], 3),
            "lra_lu": round(lufs["LRA"], 3),
            "mono_phase_correlation": phase["phase_correlation"],
            "mono_folddown_lufs": phase["mono_folddown_lufs"],
            "mono_folddown_delta_db": phase["mono_folddown_delta_db"],
            "active_bounds_sec": [black["active_start_sec"], black["active_end_sec"]],
            "program_floor_dbfs": black.get("floor_dbfs"),
            "phone": phone_metrics,
        },
        "thresholds": {
            "target_lufs": target_lufs,
            "lufs_tol": lufs_tol,
            "max_tp_dbtp": max_tp_dbtp,
            "black_thresh_dbfs": black_thresh_dbfs,
            "black_min_ms": black_min_ms,
            "allow_digital_silence": bool(allow_digital_silence),
        },
        "gates": gates,
        "digital_black_dropouts": black["dropouts"],
        "artifacts": {
            "qa_json": qa_json,
            "diagnostics_png": diag_png,
            "phone_preview_mp3": preview_path,
        },
    }

    render_diagnostics_png(
        diag_png,
        os.path.basename(input_path),
        stereo,
        phone_sig,
        report,
        sr=sr,
        voice_phone=voice_phone,
        bed_phone=bed_phone,
        mono=mono,
    )

    with open(qa_json, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    return report
