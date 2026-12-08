"""Zero-time-stretch Whisper + acoustic RMS-valley phrase slicer with plosive and hot-cut guards."""

from __future__ import annotations

import difflib
import json
import math
import os
import re
from typing import Any

import numpy as np

from .dsp import SR, load_audio_f64, write_wav_f32


class HotCutError(AssertionError):
    """Raised when a phrase boundary exceeds the maximum allowed RMS cut threshold."""


class PhraseAlignmentError(ValueError):
    """Raised when a text-only phrase spec does not start and end on its own words in the transcript."""


def find_post_word_silence(audio: np.ndarray, end_i: float, start_next: float, sr: int = SR) -> int:
    """Walk past end_i and any delayed final-plosive /t/k/p/d/b/g/ burst into clean silence."""
    i_s = max(0, int((end_i - 0.18) * sr))
    i_e = min(len(audio), int((start_next + 0.04) * sr))
    loc_peak = float(np.max(np.abs(audio[i_s:i_e])) + 1e-9)
    thresh = loc_peak * (10.0 ** (-44.0 / 20.0))
    win = max(1, int(0.012 * sr))
    step = max(1, int(0.003 * sr))
    p = max(0, int(end_i * sr))
    limit = min(len(audio) - win, int((start_next - 0.025) * sr))

    first_quiet: int | None = None
    while p < limit:
        rms = float(np.sqrt(np.mean(audio[p : p + win] ** 2) + 1e-12))
        if rms < thresh:
            first_quiet = p + win // 2
            break
        p += step
    if first_quiet is None:
        return max(int(end_i * sr), limit)

    # Protect final stop releases (/t/ /k/ /p/ /d/ /b/ /g/) appearing up to +260 ms after end_i.
    plosive_hi = min(limit, int((end_i + 0.26) * sr))
    burst_end: int | None = None
    q = first_quiet
    while q < plosive_hi:
        rms = float(np.sqrt(np.mean(audio[q : q + win] ** 2) + 1e-12))
        if rms >= thresh:
            burst_end = q + win
        q += step

    if burst_end is not None and burst_end < limit - int(0.030 * sr):
        min_post_rms = 1.0
        r = burst_end + int(0.008 * sr)
        while r < limit:
            v = float(np.sqrt(np.mean(audio[r : r + win] ** 2) + 1e-12))
            if v < min_post_rms:
                min_post_rms = v
            r += step
        if min_post_rms < 10.0 ** (-48.0 / 20.0):
            return burst_end + int(0.020 * sr)
    return first_quiet


def find_quiet_cut(audio: np.ndarray, t_low: float, t_high: float, sr: int = SR, prefer: str = "mid") -> int:
    """Locate the lowest 12 ms RMS valley inside [t_low, t_high]."""
    i0 = max(0, int(round(t_low * sr)))
    i1 = min(len(audio), int(round(t_high * sr)))
    if i1 <= i0 + 64:
        return int(0.5 * (i0 + i1))
    seg = audio[i0:i1]
    win = max(1, int(0.012 * sr))
    step = max(1, int(0.002 * sr))
    best_idx = i0 + len(seg) // 2
    best_val = 1e9
    for off in range(0, max(1, len(seg) - win), step):
        rms = float(np.sqrt(np.mean(seg[off : off + win] ** 2) + 1e-12))
        frac = off / max(1, len(seg) - win)
        if prefer == "left":
            bias = 1.0 + 0.15 * frac
        elif prefer == "right":
            bias = 1.0 + 0.15 * (1.0 - frac)
        else:
            bias = 1.0 + 0.15 * abs(frac - 0.5)
        if rms * bias < best_val:
            best_val = rms * bias
            best_idx = i0 + off + win // 2
    return best_idx


def measure_active_rms_db(seg: np.ndarray, sr: int = SR) -> float:
    """Measure active speech RMS in dBFS using 10 ms frame gating."""
    n_fft = 1024
    hop = max(1, int(0.010 * sr))
    if len(seg) < n_fft:
        return 20.0 * math.log10(float(np.sqrt(np.mean(seg**2) + 1e-12)))
    n_f = max(1, (len(seg) - n_fft) // hop + 1)
    rms = np.array([math.sqrt(float(np.mean(seg[k * hop : k * hop + n_fft] ** 2) + 1e-12)) for k in range(n_f)])
    mx = float(np.max(rms) + 1e-12)
    thresh = max(10.0 ** (-48.0 / 20.0), mx * (10.0 ** (-22.0 / 20.0)))
    mask = rms >= thresh
    if not np.any(mask):
        mask = rms >= mx * 0.25
    return 20.0 * math.log10(float(np.sqrt(np.mean(rms[mask] ** 2) + 1e-12)))


def assert_cold_cut(
    audio: np.ndarray,
    cut_samp: int,
    *,
    sr: int = SR,
    max_rms_db: float = -48.0,
    window_ms: float = 20.0,
    label: str = "",
) -> float:
    """Assert that the RMS around cut_samp is <= max_rms_db (-48 dBFS default); raise HotCutError if hot."""
    half = max(1, int(round((window_ms / 1000.0) * sr)))
    c_win = audio[max(0, cut_samp - half) : min(len(audio), cut_samp + half)]
    c_rms_db = 20.0 * math.log10(float(np.sqrt(np.mean(c_win**2)) + 1e-12))
    if c_rms_db > max_rms_db:
        where = f" ({label})" if label else ""
        raise HotCutError(
            f"Hot cut detected{where} at {cut_samp / float(sr):.3f}s (RMS={c_rms_db:.1f} dBFS > {max_rms_db:.1f} dBFS)"
        )
    return c_rms_db


def _norm_tokens(text: str) -> list[str]:
    clean = re.sub(r"\[[^\]]*\]", " ", text)
    clean = re.sub(r"[^a-zA-Z0-9']+", " ", clean).lower().strip()
    return [w for w in clean.split() if w]


def _plain(token: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(token).lower())


def _close_spelling(a: str, b: str) -> bool:
    return min(len(a), len(b)) >= 4 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


def _is_phrase_edge(heard: str, token: str, joined: str, *, at_start: bool) -> bool:
    """True when a transcript word is the first (or last) word of a phrase.

    `joined` is the phrase with every non-alphanumeric removed, so a word the transcript
    hyphenates or abbreviates differently ("Uh-oh" for "uh oh") still lines up, and a close
    spelling of the same word is accepted. A one-letter word must be that exact word.
    """
    if not heard or not token:
        return False
    if heard == token:
        return True
    if len(heard) < 2:
        return False
    piece = joined[: len(heard)] if at_start else joined[-len(heard) :]
    return heard == piece or _close_spelling(heard, piece) or _close_spelling(heard, token)


def resolve_word_spans(words: list[dict[str, Any]], specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fill missing (ws, we) Whisper word indices by sequentially aligning each spec's text.

    A text-only spec has to start and end on its own first and last words in the transcript;
    when it does not, PhraseAlignmentError is raised instead of returning a span that would
    slice the wrong audio. Explicit `ws`/`we` are taken as given. A warm-up spec that cannot be
    matched is placed by position and ends where the next phrase begins, since it is discarded.
    """
    heard = [_plain(w.get("word", "")) for w in words]
    resolved: list[dict[str, Any]] = []
    placed_by_position: list[int] = []
    cur = 0
    for sp in specs:
        item = dict(sp)
        if "ws" in item and "we" in item:
            cur = int(item["we"]) + 1
            resolved.append(item)
            continue
        text = str(item.get("text", item.get("canon", "")))
        toks = [t for t in (_plain(t) for t in _norm_tokens(text)) if t]
        if not toks or not words:
            raise ValueError(f"Spec {item.get('id')} needs either (ws, we) or matchable text")
        joined = "".join(toks)
        is_warmup = bool(item.get("warmup")) or str(item.get("id", "")).startswith("_warmup")

        ws = next(
            (k for k in range(cur, min(len(heard), cur + 6)) if _is_phrase_edge(heard[k], toks[0], joined, at_start=True)),
            None,
        )
        we: int | None = None
        if ws is not None:
            est_we = min(len(heard) - 1, ws + max(0, len(toks) - 1))
            for dist in range(0, max(3, len(toks) // 3) + 1):
                for k in (est_we,) if dist == 0 else (est_we - dist, est_we + dist):
                    if ws <= k < len(heard) and _is_phrase_edge(heard[k], toks[-1], joined, at_start=False):
                        we = k
                        break
                if we is not None:
                    break

        if ws is None or we is None:
            if not is_warmup:
                context = " ".join(
                    f"{k}:{str(words[k].get('word', '')).strip()}" for k in range(cur, min(len(words), cur + 8))
                ) or "(end of transcript)"
                missing = f"first word {toks[0]!r}" if ws is None else f"last word {toks[-1]!r}"
                raise PhraseAlignmentError(
                    f"Spec {item.get('id')!r} ({text!r}) does not line up with the transcript: {missing} was not "
                    f"found from word {cur} onward, where the transcript reads [index:word] {context}. "
                    "Correct the spec text, or give this spec explicit 'ws'/'we' word indices."
                )
            ws = min(cur, len(heard) - 1) if ws is None else ws
            we = min(len(heard) - 1, ws + max(0, len(toks) - 1))
            placed_by_position.append(len(resolved))

        item["ws"] = ws
        item["we"] = we
        cur = we + 1
        resolved.append(item)

    for i in placed_by_position:
        if i + 1 < len(resolved):
            resolved[i]["we"] = max(int(resolved[i]["ws"]), int(resolved[i + 1]["ws"]) - 1)
    return resolved


def trim_and_fade(
    audio: np.ndarray,
    c0: int,
    c1: int,
    *,
    keep_breath: bool = False,
    first_word_start: float | None = None,
    sr: int = SR,
) -> tuple[np.ndarray, int, int]:
    """Cut audio[c0:c1] down to its speech and fade its edges; return (clip, c0, c1) in source samples.

    The lead is trimmed to 40 ms before the first sample above -46 dB re the clip peak (55 ms and
    -54 dB when a breath is kept) and the tail to 145 ms after the last sample above -56 dB.
    With `keep_breath` and `first_word_start` (seconds in the source), a kept breath may lead
    the first word by at most 0.75 s. Edges get 16 ms / 28 ms raised-cosine fades.
    """
    seg = audio[c0:c1].copy()
    abs_seg = np.abs(seg)
    peak = float(np.max(abs_seg) + 1e-9)
    thresh_s = peak * (10.0 ** ((-54.0 if keep_breath else -46.0) / 20.0))
    thresh_e = peak * (10.0 ** (-56.0 / 20.0))
    above_s = np.where(abs_seg > thresh_s)[0]
    above_e = np.where(abs_seg > thresh_e)[0]
    if len(above_s) > 0 and len(above_e) > 0:
        lead_pad = int((0.055 if keep_breath else 0.040) * sr)
        tail_pad = int(0.145 * sr)
        trim_s = max(0, int(above_s[0]) - lead_pad)
        trim_e = min(len(seg), int(above_e[-1]) + tail_pad)
        seg = seg[trim_s:trim_e]
        c0 += trim_s
        c1 = c0 + len(seg)
    if keep_breath and first_word_start is not None:
        max_lead = int(0.75 * sr)
        w_samp = int(float(first_word_start) * sr) - c0
        if w_samp > max_lead:
            drop = w_samp - max_lead
            seg = seg[drop:]
            c0 += drop

    fi = min(int(0.016 * sr), len(seg) // 5)
    fo = min(int(0.028 * sr), len(seg) // 5)
    if fi > 1:
        seg[:fi] *= 0.5 * (1.0 - np.cos(np.pi * np.arange(fi) / fi))
    if fo > 1:
        seg[-fo:] *= 0.5 * (1.0 + np.cos(np.pi * np.arange(fo) / fo))
    return seg, c0, c1


def speech_extent(seg: np.ndarray, sr: int = SR) -> tuple[float, float] | None:
    """Start and end, in seconds, of the audible speech in a clip (samples within 40 dB of its peak)."""
    a_rel = np.abs(seg)
    ab40 = np.where(a_rel > float(np.max(a_rel) + 1e-9) * (10.0 ** (-40.0 / 20.0)))[0] if len(seg) else []
    if len(ab40) == 0:
        return None
    return int(ab40[0]) / float(sr), int(ab40[-1]) / float(sr)


def slice_phrases(
    audio: np.ndarray,
    words: list[dict[str, Any]],
    specs: list[dict[str, Any]],
    *,
    sr: int = SR,
    max_cut_rms_db: float = -48.0,
    take_name: str = "",
) -> dict[str, dict[str, Any]]:
    """
    Slice ordered phrases at 1.000x natural speed using Whisper spans, plosive protection,
    dual-threshold RMS-valley trimming, and a hard <= max_cut_rms_db hot-cut assertion.
    """
    mono = audio.mean(axis=1) if audio.ndim == 2 else np.asarray(audio, dtype=np.float64)
    n = len(mono)
    resolved = resolve_word_spans(words, specs)

    cuts = [max(0, int((float(words[resolved[0]["ws"]]["start"]) - 0.20) * sr))]
    for i in range(len(resolved) - 1):
        sp_cur, sp_nxt = resolved[i], resolved[i + 1]
        if sp_cur.get("cut_after_sec") is not None:
            cut = int(round(float(sp_cur["cut_after_sec"]) * sr))
        else:
            end_i = float(words[sp_cur["we"]]["end"])
            start_next = float(words[sp_nxt["ws"]]["start"])
            if start_next - end_i < 0.08:
                search_hi = min(n / float(sr) - 0.05, float(words[sp_nxt["ws"]]["end"]) - 0.04)
                cut = find_quiet_cut(mono, end_i, max(end_i + 0.04, search_hi), sr=sr, prefer="mid")
            else:
                true_end_samp = find_post_word_silence(mono, end_i, start_next, sr=sr)
                true_end_t = true_end_samp / float(sr)
                if sp_nxt.get("keep_breath") and (start_next - true_end_t) > 0.12:
                    cut = find_quiet_cut(
                        mono, true_end_t + 0.015, min(true_end_t + 0.22, start_next - 0.03), sr=sr, prefer="left"
                    )
                else:
                    t_lo = min(true_end_t + 0.02, start_next - 0.02)
                    t_hi = max(t_lo + 0.01, start_next - 0.025)
                    cut = find_quiet_cut(mono, t_lo, t_hi, sr=sr, prefer="mid") if t_hi > t_lo + 0.015 else true_end_samp

        skip_pair = bool(sp_cur.get("_skip") or sp_cur.get("warmup") or sp_nxt.get("_skip") or sp_nxt.get("warmup"))
        if not skip_pair:
            try:
                assert_cold_cut(mono, cut, sr=sr, max_rms_db=max_cut_rms_db, label=f"{sp_cur['id']}->{sp_nxt['id']}")
            except HotCutError:
                if sp_cur.get("cut_after_sec") is None:
                    w_lo = float(words[sp_cur["we"]]["end"])
                    w_hi = min(n / float(sr) - 0.05, float(words[sp_nxt["ws"]]["end"]) - 0.04)
                    if w_hi > w_lo + 0.04:
                        cut = find_quiet_cut(mono, w_lo, w_hi, sr=sr, prefer="mid")
                assert_cold_cut(mono, cut, sr=sr, max_rms_db=max_cut_rms_db, label=f"{sp_cur['id']}->{sp_nxt['id']}")
        cuts.append(cut)

    last_end = resolved[-1].get("end_sec")
    end_t = float(last_end) if last_end is not None else (float(words[resolved[-1]["we"]]["end"]) + 0.55)
    cuts.append(min(n, int(round(end_t * sr))))

    out: dict[str, dict[str, Any]] = {}
    for i, sp in enumerate(resolved):
        if sp.get("_skip") or sp.get("warmup") or str(sp.get("id", "")).startswith("_warmup"):
            continue
        c0, c1 = cuts[i], cuts[i + 1]
        if sp.get("start_sec") is not None:
            c0 = int(round(float(sp["start_sec"]) * sr))
        if sp.get("end_sec") is not None:
            c1 = int(round(float(sp["end_sec"]) * sr))
        if c1 <= c0:
            c1 = min(n, c0 + int(0.1 * sr))

        seg, c0, c1 = trim_and_fade(
            mono,
            c0,
            c1,
            keep_breath=bool(sp.get("keep_breath", False)),
            first_word_start=float(words[sp["ws"]]["start"]),
            sr=sr,
        )

        src_start = c0 / float(sr)
        rel_words = []
        for wi in range(sp["ws"], sp["we"] + 1):
            ws_t = max(0.0, float(words[wi]["start"]) - src_start)
            we_t = min(len(seg) / float(sr), max(ws_t + 0.04, float(words[wi]["end"]) - src_start))
            rel_words.append({"word": str(words[wi]["word"]).strip(), "start": round(ws_t, 4), "end": round(we_t, 4)})

        extent = speech_extent(seg, sr=sr)
        true_w_off = extent[0] if extent else max(0.0, float(words[sp["ws"]]["start"]) - src_start)
        true_w_end = extent[1] if extent else (len(seg) / float(sr))

        # Times are exact here so a caller can place clips to the sample; the manifest rounds them.
        out[sp["id"]] = {
            "id": sp["id"],
            "speaker": sp.get("speaker", "narrator"),
            "text": sp.get("canon", sp.get("text", "")),
            "take": take_name,
            "clip": seg,
            "dur": len(seg) / float(sr),
            "src_start": src_start,
            "src_end": c1 / float(sr),
            "word_offset": true_w_off,
            "speech_dur": max(0.08, true_w_end - true_w_off),
            "rel_words": rel_words,
            "raw_rms_db": round(measure_active_rms_db(seg, sr=sr), 2),
            "speed_ratio": 1.0,
        }
    return out


def calibrate_clips(
    clips: dict[str, dict[str, Any]],
    *,
    target_anchor_db: float = -21.5,
    soft_offsets_db: dict[str, float] | None = None,
    sr: int = SR,
) -> dict[str, float]:
    """Match per-speaker conversational median RMS to target_anchor_db with bounded outlier leveling."""
    soft_offsets_db = soft_offsets_db or {}
    by_spk: dict[str, list[float]] = {}
    for pid, c in clips.items():
        if pid not in soft_offsets_db:
            by_spk.setdefault(c["speaker"], []).append(c["raw_rms_db"])

    spk_gains = {spk: round(target_anchor_db - float(np.median(vals)), 2) for spk, vals in by_spk.items() if vals}
    for pid, c in clips.items():
        base_g = spk_gains.get(c["speaker"], 0.0)
        after_spk_db = c["raw_rms_db"] + base_g
        if pid in soft_offsets_db:
            desired_db = target_anchor_db + soft_offsets_db[pid]
            extra_g = float(np.clip(desired_db - after_spk_db, -4.0, 12.0))
        else:
            err = after_spk_db - target_anchor_db
            if abs(err) <= 1.4:
                extra_g = 0.0
            else:
                target_err = math.copysign(1.4 + 0.25 * (abs(err) - 1.4), err)
                extra_g = float(np.clip(target_err - err, -5.0, 5.0))
        total_g_db = base_g + extra_g
        seg = c["clip"] * (10.0 ** (total_g_db / 20.0))
        pk = float(np.max(np.abs(seg)) + 1e-9)
        if pk > 10.0 ** (-3.0 / 20.0):
            seg *= (10.0 ** (-3.0 / 20.0)) / pk
        c["clip"] = seg
        c["applied_gain_db"] = round(total_g_db, 2)
        c["leveled_rms_db"] = round(measure_active_rms_db(seg, sr=sr), 2)
    return spk_gains


def slice_to_dir(
    audio_path: str,
    whisper_json_path: str,
    specs_json_path: str,
    out_dir: str,
    *,
    max_cut_rms_db: float = -48.0,
    calibrate: bool = False,
    target_anchor_db: float = -21.5,
    take_name: str = "",
    sr: int = SR,
) -> dict[str, Any]:
    """Load audio, Whisper JSON, and phrase specs, slice safely, and write WAVs + clips_manifest.json."""
    os.makedirs(out_dir, exist_ok=True)
    audio = load_audio_f64(audio_path, sr=sr, stereo=False)
    with open(whisper_json_path, encoding="utf-8") as f:
        wdata = json.load(f)
    words = wdata if isinstance(wdata, list) else [w for seg in wdata.get("segments", []) for w in seg.get("words", [])]
    with open(specs_json_path, encoding="utf-8") as f:
        sdata = json.load(f)
    specs = sdata if isinstance(sdata, list) else sdata.get("specs", sdata.get("turns", []))

    tname = take_name or os.path.splitext(os.path.basename(audio_path))[0]
    clips = slice_phrases(audio, words, specs, sr=sr, max_cut_rms_db=max_cut_rms_db, take_name=tname)
    if calibrate:
        calibrate_clips(clips, target_anchor_db=target_anchor_db, sr=sr)

    manifest_clips: list[dict[str, Any]] = []
    for pid, c in clips.items():
        wav_path = os.path.join(out_dir, f"{pid}.wav")
        write_wav_f32(wav_path, c["clip"], sr=sr)
        entry = {k: v for k, v in c.items() if k != "clip"}
        for key in ("dur", "src_start", "src_end", "word_offset", "speech_dur"):
            entry[key] = round(entry[key], 4)
        # `path` opens from any working directory; `file` is relative to this manifest so the
        # folder can be moved.
        entry["path"] = os.path.abspath(wav_path)
        entry["file"] = os.path.basename(wav_path)
        manifest_clips.append(entry)

    manifest = {
        "source_audio": os.path.abspath(audio_path),
        "take": tname,
        "sample_rate": sr,
        "max_cut_rms_db": max_cut_rms_db,
        "clips": manifest_clips,
    }
    manifest_path = os.path.join(out_dir, "clips_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    return manifest
