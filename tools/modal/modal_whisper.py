#!/usr/bin/env python3
"""
Shared GPU-snapshotted Whisper word-level transcription & alignment on Modal (harness-whisper).

Drop-in CLI replacement for `mlx_whisper` across all repos (shortbigwords, homesodamachine, etc.)
running faster-whisper on NVIDIA L4 GPUs with pre-warmed GPU memory snapshots. Supports single
and parallel batch transcription, emits exact Whisper JSON (`segments[].words[]`), and retains
`--local` fallback (`HARNESS_WHISPER_BACKEND=local`).

Usage:
  modal-whisper deploy
  modal-whisper AUDIO.wav [--model turbo|small.en] --language en --word-timestamps True \
      --output-format json [--output-name NAME] --output-dir DIR
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import modal

APP_NAME = "harness-whisper"
CLASS_NAME = "WhisperTranscriber"
DEFAULT_GPU = os.environ.get("HARNESS_WHISPER_GPU", "L4")
DEFAULT_MODEL = "turbo"
BAKED_MODELS = ("turbo", "small.en")
MAX_CONTAINERS = 8
SCALEDOWN_WINDOW_SECS = 180
LOCKBOX_BIN = Path.home() / ".local/bin/lockbox"

app = modal.App(APP_NAME)


def _download_baked_models() -> None:
    from faster_whisper import WhisperModel

    os.makedirs("/opt/whisper-models", exist_ok=True)
    for name in BAKED_MODELS:
        print(f"[build] Downloading faster-whisper model {name}...", flush=True)
        WhisperModel(name, device="cpu", compute_type="int8", download_root="/opt/whisper-models")


whisper_image = (
    modal.Image.from_registry(
        "nvidia/cuda:12.4.1-cudnn-runtime-ubuntu22.04",
        add_python="3.12",
    )
    .apt_install("ffmpeg", "ca-certificates")
    .uv_pip_install("faster-whisper>=1.1.0", "hf-transfer")
    .env({"HF_HUB_ENABLE_HF_TRANSFER": "1"})
    .run_function(_download_baked_models)
)


def _ensure_lockbox_env() -> None:
    if os.environ.get("MODAL_TOKEN_ID") and os.environ.get("MODAL_TOKEN_SECRET"):
        return
    if not LOCKBOX_BIN.is_file():
        return
    for env_key, box_name in (
        ("MODAL_TOKEN_ID", "modal-token-id"),
        ("MODAL_TOKEN_SECRET", "modal"),
    ):
        if os.environ.get(env_key):
            continue
        res = subprocess.run(
            [str(LOCKBOX_BIN), "get", box_name],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            os.environ[env_key] = res.stdout.strip()


def _normalize_model(raw: str | None) -> str:
    if not raw:
        return DEFAULT_MODEL
    low = raw.lower().strip()
    if "mlx-community/" in low or low in ("base", "base.en", "small", "small.en", "turbo", "large-v3-turbo", "large-v3"):
        # Upgrade legacy local base.en requests to GPU turbo for both higher accuracy and GPU-snapshotted speed,
        # unless the caller explicitly asks for small.en.
        if low == "small.en":
            return "small.en"
        return "turbo"
    return raw


def _parse_bool(val: str | bool | None, default: bool) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    return val.strip().lower() not in ("0", "false", "no", "off")


def _prepare_audio_payload(audio_path: Path) -> tuple[bytes, str]:
    """Convert large WAV/video inputs into compact lossless 16 kHz mono FLAC (~10x smaller upload)."""
    if audio_path.suffix.lower() in (".mp3", ".m4a", ".ogg", ".opus", ".flac") and audio_path.stat().st_size < 12_000_000:
        return audio_path.read_bytes(), audio_path.suffix.lower()

    if shutil.which("ffmpeg"):
        with tempfile.NamedTemporaryFile(suffix=".flac", delete=False) as tmp:
            tmp_flac = Path(tmp.name)
        try:
            res = subprocess.run(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    str(audio_path),
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "flac",
                    "-compression_level",
                    "3",
                    str(tmp_flac),
                ],
                capture_output=True,
                check=False,
            )
            if res.returncode == 0 and tmp_flac.is_file() and tmp_flac.stat().st_size > 0:
                return tmp_flac.read_bytes(), ".flac"
        finally:
            if tmp_flac.exists():
                tmp_flac.unlink()
    return audio_path.read_bytes(), audio_path.suffix.lower() or ".wav"


@app.cls(
    image=whisper_image,
    gpu=DEFAULT_GPU,
    cpu=4.0,
    memory=8192,
    timeout=600,
    scaledown_window=SCALEDOWN_WINDOW_SECS,
    max_containers=MAX_CONTAINERS,
    enable_memory_snapshot=True,
    experimental_options={"enable_gpu_snapshot": True},
)
class WhisperTranscriber:
    @modal.enter(snap=True)
    def load_models(self) -> None:
        import numpy as np
        from faster_whisper import WhisperModel

        self._models: dict[str, Any] = {}
        model = WhisperModel(
            DEFAULT_MODEL,
            device="cuda",
            compute_type="float16",
            download_root="/opt/whisper-models",
        )
        # Tiny 0.5 s silent warmup so cuBLAS/cuDNN kernels are precompiled in the GPU snapshot.
        silence = np.zeros(8000, dtype=np.float32)
        list(model.transcribe(silence, language="en", word_timestamps=True)[0])
        self._models[DEFAULT_MODEL] = model

    def _get_model(self, name: str) -> Any:
        from faster_whisper import WhisperModel

        if name not in self._models:
            self._models[name] = WhisperModel(
                name,
                device="cuda",
                compute_type="float16",
                download_root="/opt/whisper-models",
            )
        return self._models[name]

    @modal.method()
    def transcribe(
        self,
        audio_bytes: bytes,
        suffix: str,
        model_name: str = DEFAULT_MODEL,
        language: str | None = "en",
        word_timestamps: bool = True,
        condition_on_previous_text: bool = False,
        temperature: float = 0.0,
    ) -> dict[str, Any]:
        import numpy as np

        t0 = time.monotonic()
        model = self._get_model(model_name)
        # Decode directly with ffmpeg -> 16 kHz mono float32 ndarray (avoids PyAV version breaks).
        dec = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                "pipe:0",
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "f32le",
                "pipe:1",
            ],
            input=audio_bytes,
            capture_output=True,
            check=True,
        )
        audio_np = np.frombuffer(dec.stdout, dtype=np.float32)
        segs_iter, info = model.transcribe(
            audio_np,
            language=language or None,
            word_timestamps=word_timestamps,
            condition_on_previous_text=condition_on_previous_text,
            temperature=temperature,
            beam_size=5,
        )
        segments = []
        full_text_parts = []
        for idx, seg in enumerate(segs_iter):
            words = []
            if word_timestamps and seg.words:
                for w in seg.words:
                    words.append(
                        {
                            "word": w.word,
                            "start": round(float(w.start), 4),
                            "end": round(float(w.end), 4),
                            "probability": round(float(w.probability), 5),
                        }
                    )
            segments.append(
                {
                    "id": idx,
                    "start": round(float(seg.start), 4),
                    "end": round(float(seg.end), 4),
                    "text": seg.text,
                    "words": words,
                }
            )
            full_text_parts.append(seg.text.strip())

        return {
            "text": " ".join(p for p in full_text_parts if p),
            "language": info.language,
            "duration": round(float(info.duration), 3),
            "model": model_name,
            "gpu_seconds": round(time.monotonic() - t0, 3),
            "segments": segments,
        }


def _format_ts(seconds: float, comma: bool) -> str:
    ms = max(0, int(round(seconds * 1000)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    sep = "," if comma else "."
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def _write_outputs(res: dict[str, Any], out_dir: Path, stem: str, fmt: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    formats = {"json", "txt", "srt", "vtt"} if fmt == "all" else {fmt}
    if "json" in formats:
        payload = {
            "text": res["text"],
            "segments": res["segments"],
            "language": res["language"],
        }
        (out_dir / f"{stem}.json").write_text(
            json.dumps(payload, indent=2) + "\n", encoding="utf-8"
        )
    if "txt" in formats:
        (out_dir / f"{stem}.txt").write_text(res["text"] + "\n", encoding="utf-8")
    if "srt" in formats:
        lines = []
        for idx, seg in enumerate(res["segments"], 1):
            lines.append(
                f"{idx}\n{_format_ts(seg['start'], True)} --> {_format_ts(seg['end'], True)}\n"
                f"{seg['text'].strip()}\n"
            )
        (out_dir / f"{stem}.srt").write_text("\n".join(lines), encoding="utf-8")
    if "vtt" in formats:
        lines = ["WEBVTT\n"]
        for seg in res["segments"]:
            lines.append(
                f"{_format_ts(seg['start'], False)} --> {_format_ts(seg['end'], False)}\n"
                f"{seg['text'].strip()}\n"
            )
        (out_dir / f"{stem}.vtt").write_text("\n".join(lines), encoding="utf-8")


def _run_local_fallback(raw_args: list[str]) -> int:
    local_bin = Path.home() / ".local/share/harness/video-venv/bin/mlx_whisper"
    if not local_bin.is_file():
        local_bin = Path.home() / ".local/bin/mlx_whisper"
    filtered = [a for a in raw_args if a != "--local"]
    return subprocess.run([str(local_bin), *filtered], check=False).returncode


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if raw_args and raw_args[0] == "deploy":
        _ensure_lockbox_env()
        modal_bin = Path(sys.executable).with_name("modal")
        return subprocess.run([str(modal_bin), "deploy", str(Path(__file__).resolve())], check=False).returncode

    ap = argparse.ArgumentParser(description="Modal GPU Whisper CLI (drop-in for mlx_whisper)")
    ap.add_argument("audio", nargs="+", type=Path)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--language", default="en")
    ap.add_argument("--word-timestamps", default="True")
    ap.add_argument("--condition-on-previous-text", default="False")
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--verbose", default="False")
    ap.add_argument("--output-format", "-f", default="json")
    ap.add_argument("--output-name", default=None)
    ap.add_argument("--output-dir", "-o", type=Path, default=Path("."))
    ap.add_argument("--local", action="store_true")
    args = ap.parse_args(raw_args)

    if args.local or os.environ.get("HARNESS_WHISPER_BACKEND", "").lower() == "local":
        return _run_local_fallback(raw_args)

    _ensure_lockbox_env()
    t0 = time.monotonic()
    model_name = _normalize_model(args.model)
    word_ts = _parse_bool(args.word_timestamps, True)
    cond_prev = _parse_bool(args.condition_on_previous_text, False)
    verbose = _parse_bool(args.verbose, False)

    prepared = [_prepare_audio_payload(p.resolve()) for p in args.audio]
    transcriber = modal.Cls.from_name(APP_NAME, CLASS_NAME)()

    if len(prepared) == 1:
        results = [
            transcriber.transcribe.remote(
                prepared[0][0],
                prepared[0][1],
                model_name,
                args.language,
                word_ts,
                cond_prev,
                args.temperature,
            )
        ]
    else:
        results = list(
            transcriber.transcribe.map(
                [p[0] for p in prepared],
                [p[1] for p in prepared],
                [model_name] * len(prepared),
                [args.language] * len(prepared),
                [word_ts] * len(prepared),
                [cond_prev] * len(prepared),
                [args.temperature] * len(prepared),
            )
        )

    for idx, res in enumerate(results):
        audio_path = args.audio[idx]
        stem = args.output_name if (args.output_name and len(results) == 1) else audio_path.stem
        _write_outputs(res, args.output_dir, stem, args.output_format)
        if verbose:
            print(
                f"[modal-whisper] {audio_path.name}: {res['duration']:.2f}s audio -> "
                f"{res['gpu_seconds']:.2f}s GPU ({res['model']}) / {time.monotonic() - t0:.2f}s wall",
                flush=True,
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
