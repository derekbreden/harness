"""Whole-script single-take ElevenLabs eleven_v4 recorder with provenance and Whisper alignment."""

from __future__ import annotations

import base64
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import urllib.request
from typing import Any

DEFAULT_MODEL_ID = "eleven_v4"
DEFAULT_OUTPUT_FORMAT = "mp3_44100_192"
DEFAULT_CAST: dict[str, dict[str, str]] = {
    "narrator": {
        "name": "Roger - Calm, Clear and Neutral",
        "voice_id": "1L0ubPimgT4w6tFx3EmH",
    },
}
CHAR_CEILING_WARN = 1400
DURATION_CEILING_WARN_SEC = 70.0
EST_WORDS_PER_SEC = 2.45

MODAL_WHISPER = shutil.which("modal-whisper") or os.path.expanduser("~/.local/bin/modal-whisper")
MLX_WHISPER = os.path.expanduser("~/.local/share/harness/video-venv/bin/mlx_whisper")


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _estimate_spoken_duration(turns: list[dict[str, Any]]) -> float:
    words = 0
    for t in turns:
        clean = re.sub(r"\[[^\]]*\]", " ", str(t.get("text", "")))
        words += len(clean.split())
    return round(words / EST_WORDS_PER_SEC + 0.35 * len(turns), 2)


def prepare_script(script: dict[str, Any], *, add_warmup: bool = True) -> dict[str, Any]:
    """Normalize script JSON, inject throwaway warm-up openers, and check truncation ceilings."""
    model_id = str(script.get("model_id", DEFAULT_MODEL_ID))
    output_format = str(script.get("output_format", DEFAULT_OUTPUT_FORMAT))
    cast = {**DEFAULT_CAST, **script.get("cast", {})}

    if "streams" in script and isinstance(script["streams"], dict):
        raw_streams = script["streams"]
    elif "turns" in script and isinstance(script["turns"], list):
        raw_streams = {"main": script["turns"]}
    else:
        raise ValueError("Script JSON must contain 'streams' (dict) or 'turns' (list)")

    prepared_streams: dict[str, list[dict[str, Any]]] = {}
    warnings: list[str] = []

    for sname, raw_turns in raw_streams.items():
        turns = [dict(t) for t in raw_turns]
        if not turns:
            continue
        first_id = str(turns[0].get("id", ""))
        has_warmup = first_id.startswith("_warmup") or bool(turns[0].get("warmup"))
        if add_warmup and not has_warmup:
            first_spk = str(turns[0].get("speaker", "narrator"))
            turns.insert(
                0,
                {
                    "id": f"_warmup_{sname}",
                    "speaker": first_spk,
                    "text": "[warm, conversational] Let's settle in and begin.",
                    "warmup": True,
                },
            )
        for t in turns:
            spk = str(t.get("speaker", "narrator"))
            if spk not in cast or not cast[spk].get("voice_id"):
                raise ValueError(f"Speaker {spk!r} in stream {sname!r} missing from cast with voice_id")
            t["speaker"] = spk

        total_chars = sum(len(str(t["text"])) for t in turns)
        est_sec = _estimate_spoken_duration(turns)
        if total_chars > CHAR_CEILING_WARN:
            warnings.append(
                f"Stream {sname!r} has {total_chars} chars (> {CHAR_CEILING_WARN} warning ceiling; eleven_v4 truncates near 1,500 chars)."
            )
        if est_sec > DURATION_CEILING_WARN_SEC:
            warnings.append(
                f"Stream {sname!r} estimated duration {est_sec:.1f}s (> {DURATION_CEILING_WARN_SEC:.0f}s warning ceiling; eleven_v4 truncates near 74s)."
            )
        prepared_streams[sname] = turns

    return {
        "model_id": model_id,
        "output_format": output_format,
        "cast": cast,
        "streams": prepared_streams,
        "warnings": warnings,
    }


def run_whisper_align(wav_path: str, out_dir: str) -> str:
    """Align a 48 kHz mono WAV via modal-whisper (or local mlx_whisper fallback) and return JSON path."""
    use_modal = (
        os.environ.get("HARNESS_WHISPER_BACKEND", "modal").lower() != "local"
        and MODAL_WHISPER
        and os.path.exists(MODAL_WHISPER)
    )
    if use_modal:
        cmd = [
            MODAL_WHISPER,
            wav_path,
            "--language",
            "en",
            "--word-timestamps",
            "True",
            "--condition-on-previous-text",
            "False",
            "--temperature",
            "0",
            "--output-dir",
            out_dir,
            "--output-format",
            "json",
        ]
    else:
        cmd = [
            MLX_WHISPER,
            wav_path,
            "--model",
            "mlx-community/whisper-base.en-mlx",
            "--language",
            "en",
            "--word-timestamps",
            "True",
            "--condition-on-previous-text",
            "False",
            "--temperature",
            "0",
            "--output-dir",
            out_dir,
            "--output-format",
            "json",
        ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    stem = os.path.splitext(os.path.basename(wav_path))[0]
    return os.path.join(out_dir, f"{stem}.json")


def _record_single_stream(
    name: str,
    turns: list[dict[str, Any]],
    cast: dict[str, dict[str, str]],
    out_dir: str,
    *,
    api_key: str,
    model_id: str,
    output_format: str,
    run_whisper: bool,
) -> dict[str, Any]:
    inputs = [{"voice_id": cast[t["speaker"]]["voice_id"], "text": t["text"]} for t in turns]
    payload = {"model_id": model_id, "inputs": inputs}
    req = urllib.request.Request(
        f"https://api.elevenlabs.io/v1/text-to-dialogue/with-timestamps?output_format={output_format}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"xi-api-key": api_key, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as r:
        req_id = r.headers.get("request-id", "")
        res = json.loads(r.read())

    b64 = res.get("audio_base64") or res.get("audio_base_64")
    if not b64:
        raise RuntimeError(f"ElevenLabs response for {name} contained no audio_base64")
    mp3_bytes = base64.b64decode(b64)
    mp3_path = os.path.join(out_dir, f"{name}.mp3")
    wav_path = os.path.join(out_dir, f"{name}.wav")
    with open(mp3_path, "wb") as f:
        f.write(mp3_bytes)

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            mp3_path,
            "-af",
            "aresample=48000:resampler=soxr:precision=28",
            "-ac",
            "1",
            "-c:a",
            "pcm_f32le",
            wav_path,
        ],
        check=True,
    )

    whisper_path: str | None = None
    words: list[dict[str, Any]] = []
    transcript = ""
    if run_whisper:
        whisper_path = run_whisper_align(wav_path, out_dir)
        with open(whisper_path, encoding="utf-8") as f:
            wdata = json.load(f)
        words = [w for seg in wdata.get("segments", []) for w in seg.get("words", [])]
        transcript = " ".join(seg["text"].strip() for seg in wdata.get("segments", []))

    vsegs = res.get("voice_segments", [])
    dur = float(vsegs[-1]["end_time_seconds"]) if vsegs else (float(words[-1]["end"]) if words else 0.0)
    turn_map = [
        {
            "index": int(seg["dialogue_input_index"]),
            "id": turns[int(seg["dialogue_input_index"])]["id"],
            "speaker": turns[int(seg["dialogue_input_index"])]["speaker"],
            "warmup": bool(turns[int(seg["dialogue_input_index"])].get("warmup", False)),
            "voice_id": seg["voice_id"],
            "text": turns[int(seg["dialogue_input_index"])]["text"],
            "start": round(float(seg["start_time_seconds"]), 4),
            "end": round(float(seg["end_time_seconds"]), 4),
        }
        for seg in vsegs
    ]

    meta = {
        "name": name,
        "request_id": req_id,
        "model_id": model_id,
        "output_format": output_format,
        "chars": sum(len(str(t["text"])) for t in turns),
        "mp3_path": mp3_path,
        "wav_path": wav_path,
        "whisper_json_path": whisper_path,
        "sha256": {
            "mp3": _sha256_file(mp3_path),
            "wav": _sha256_file(wav_path),
            **({"whisper_json": _sha256_file(whisper_path)} if whisper_path and os.path.exists(whisper_path) else {}),
        },
        "duration_sec": round(dur, 3),
        "word_count": len(words),
        "turns": turn_map,
        "whisper_text": transcript,
    }
    with open(os.path.join(out_dir, f"{name}.meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    return meta


def record_script(
    script_path: str,
    out_dir: str,
    *,
    stream_filter: str | None = None,
    takes: int = 1,
    add_warmup: bool = True,
    run_whisper: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Record whole-script single takes via ElevenLabs eleven_v4 and write SHA-256 provenance.json."""
    with open(script_path, encoding="utf-8") as f:
        raw_script = json.load(f)
    prep = prepare_script(raw_script, add_warmup=add_warmup)
    streams = prep["streams"]
    if stream_filter:
        if stream_filter not in streams:
            raise ValueError(f"Stream {stream_filter!r} not in {sorted(streams)}")
        streams = {stream_filter: streams[stream_filter]}

    os.makedirs(out_dir, exist_ok=True)
    plan_summary = {
        "script_path": os.path.abspath(script_path),
        "script_sha256": _sha256_file(script_path),
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "model_id": prep["model_id"],
        "output_format": prep["output_format"],
        "cast": prep["cast"],
        "warnings": prep["warnings"],
        "dry_run": dry_run,
        "streams": {
            s: {
                "turn_count": len(turns),
                "chars": sum(len(str(t["text"])) for t in turns),
                "estimated_sec": _estimate_spoken_duration(turns),
                "warmup_id": turns[0]["id"] if turns and (turns[0].get("warmup") or turns[0]["id"].startswith("_warmup")) else None,
            }
            for s, turns in streams.items()
        },
        "takes": [],
    }

    if dry_run:
        return plan_summary

    api_key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "ELEVENLABS_API_KEY missing from environment; run via: lockbox run -e elevenlabs -- audio-post record ..."
        )

    for sname, turns in streams.items():
        for take_i in range(1, takes + 1):
            tname = f"{sname}_t{take_i}"
            meta = _record_single_stream(
                tname,
                turns,
                prep["cast"],
                out_dir,
                api_key=api_key,
                model_id=prep["model_id"],
                output_format=prep["output_format"],
                run_whisper=run_whisper,
            )
            plan_summary["takes"].append(meta)

    prov_path = os.path.join(out_dir, "provenance.json")
    with open(prov_path, "w", encoding="utf-8") as f:
        json.dump(plan_summary, f, indent=2)
    plan_summary["provenance_json"] = prov_path
    return plan_summary
