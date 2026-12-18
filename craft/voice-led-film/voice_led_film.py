#!/usr/bin/env python3
"""voice-led-film: films whose picture is drawn in code and timed to a finished voice.

A film is a folder of numbered stages (01_voice .. 05_render). Each stage has a contract
(CONTEXT.md), writes its output into its own folder, and ends at a check that writes
check.md with `pass` or `fail: <why>` on its first line. This CLI does the mechanical parts:
word timings, beat skeletons, the cue-sheet check, a live preview server, stills with text
metrics and a contact sheet, and the frame-exact render with captions, chapters and a
cadence check.
"""

from __future__ import annotations

import argparse
import difflib
import functools
import http.server
import json
import math
import os
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
KIT = HERE / "kit"
TEMPLATE = HERE / "template"
KIT_FILES = ("stage.html", "kit.js", "kit.css")
EXIT_FAIL = 2


class FilmError(Exception):
    pass


# ---------------------------------------------------------------------------
# shared helpers
# ---------------------------------------------------------------------------
def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise FilmError(f"missing {path}") from exc
    except json.JSONDecodeError as exc:
        raise FilmError(f"{path} is not valid JSON: {exc}") from exc


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def norm(word: str) -> str:
    """Same normalisation as VLF.norm in kit.js, so cue phrases resolve identically in both."""
    s = str(word).lower().replace("\u2018", "'").replace("\u2019", "'")
    s = re.sub(r"[^a-z0-9'.\-]", "", s)
    s = re.sub(r"[.\-]+$", "", s)
    return re.sub(r"^[.\-]+", "", s)


def find_phrase(words: list[dict[str, Any]], phrase: str, after: float = 0.0) -> int:
    toks = [t for t in (norm(x) for x in str(phrase).split()) if t]
    for i, w in enumerate(words):
        if w["start"] < after - 1e-6:
            continue
        if all(i + j < len(words) and norm(words[i + j]["word"]) == tok for j, tok in enumerate(toks)):
            return i
    return -1


def clock(seconds: float) -> str:
    m, s = divmod(max(0.0, seconds), 60.0)
    return f"{int(m)}:{s:04.1f}"


def film_paths(film: Path) -> dict[str, Path]:
    return {
        "design": film / "_shared" / "design.json",
        "words": film / "02_words" / "words.json",
        "cues": film / "03_cues" / "cues.json",
        "scenes": film / "04_scenes",
        "render": film / "05_render",
    }


def load_film(film: Path) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    p = film_paths(film)
    design = load_json(p["design"])
    words = load_json(p["words"])
    if isinstance(words, dict):
        words = words.get("words", [])
    cues = load_json(p["cues"])
    return design, words, cues


def film_span(words: list[dict[str, Any]], cues: dict[str, Any]) -> tuple[float, float]:
    start = float(cues.get("start", 0.0))
    end = cues.get("end")
    if end is None:
        end = (words[-1]["end"] + 2.0) if words else start + 10.0
    return start, float(end)


def resolve_cues(sheet: dict[str, Any], words: list[dict[str, Any]], end: float) -> tuple[list[dict[str, Any]], list[str]]:
    """Mirror of VLF.resolveCues: `at` is seconds, '#<word index>', or a phrase searched strictly after the cue before."""
    out: list[dict[str, Any]] = []
    problems: list[str] = []
    cursor = -1.0
    for raw in sheet.get("cues", []):
        c = dict(raw)
        at = c.get("at")
        cid = c.get("id", "?")
        if isinstance(at, (int, float)):
            c["start"], c["timing"] = float(at), "seconds"
        elif isinstance(at, str) and re.fullmatch(r"#\d+", at):
            idx = int(at[1:])
            if idx >= len(words):
                problems.append(f"{cid}: word index {at} is past the last word")
                continue
            c["start"], c["timing"], c["word_index"] = words[idx]["start"], "word", idx
        elif isinstance(at, str) and at.strip():
            idx = find_phrase(words, at, cursor + 1e-3)
            if idx < 0:
                problems.append(f'{cid}: no words "{at}" after {clock(max(cursor, 0.0))}')
                continue
            c["start"], c["timing"], c["word_index"] = words[idx]["start"], "word", idx
        else:
            problems.append(f"{cid}: `at` must be seconds, '#<word index>' or a phrase from the words")
            continue
        cursor = c["start"]
        out.append(c)
    for i, c in enumerate(out):
        c["end"] = out[i + 1]["start"] if i + 1 < len(out) else end
    return out, problems


def caption_chunks(words: list[dict[str, Any]], opts: dict[str, Any]) -> list[dict[str, Any]]:
    """Mirror of VLF.captionChunks, so the burned-in captions and the .vtt agree."""
    max_chars = opts.get("max_chars", 32)
    max_dur = opts.get("max_seconds", 2.8)
    gap_break = opts.get("pause", 0.32)
    hold = opts.get("hold", 0.45)
    chunks: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    for i, w in enumerate(words):
        text = " ".join(x["word"] for x in cur)
        prev = words[i - 1] if i else None
        if cur and (
            len(text) + 1 + len(w["word"]) > max_chars
            or w["end"] - cur[0]["start"] > max_dur
            or (prev is not None and w["start"] - prev["end"] > gap_break)
        ):
            chunks.append(cur)
            cur = []
        cur.append(w)
        if re.search(r"[.!?:;]$", w["word"]):
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    out = []
    for i, ws in enumerate(chunks):
        tail = ws[-1]["end"] + hold
        nxt = chunks[i + 1][0]["start"] - 0.06 if i + 1 < len(chunks) else None
        out.append({"start": ws[0]["start"] - 0.06, "end": min(tail, nxt) if nxt is not None else tail, "text": " ".join(w["word"] for w in ws)})
    return out


def write_check(path: Path, problems: list[str], body: str) -> None:
    first = "pass" if not problems else f"fail: {problems[0]}" + (f" (+{len(problems) - 1} more)" if len(problems) > 1 else "")
    lines = [first, "", body.rstrip()]
    if problems:
        lines += ["", "## Problems", ""] + [f"- {p}" for p in problems]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# new
# ---------------------------------------------------------------------------
def copy_kit(scenes_dir: Path) -> None:
    scenes_dir.mkdir(parents=True, exist_ok=True)
    for name in KIT_FILES:
        shutil.copy2(KIT / name, scenes_dir / name)


def cmd_new(args: argparse.Namespace) -> int:
    film = Path(args.film).expanduser()
    if args.kit_only:
        if not (film / "04_scenes").is_dir():
            raise FilmError(f"{film} has no 04_scenes/ to refresh")
        copy_kit(film / "04_scenes")
        print(json.dumps({"refreshed": [str(film / "04_scenes" / n) for n in KIT_FILES]}))
        return 0
    if film.exists() and any(film.iterdir()):
        raise FilmError(f"{film} already exists and is not empty (use --kit-only to refresh the kit files)")
    shutil.copytree(TEMPLATE, film, dirs_exist_ok=True)
    copy_kit(film / "04_scenes")
    title = args.title or film.name.replace("-", " ").capitalize()
    for md in [film / "AGENTS.md", film / "CONTEXT.md"]:
        md.write_text(md.read_text(encoding="utf-8").replace("{{title}}", title), encoding="utf-8")
    cues_path = film / "03_cues" / "cues.json"
    cues = load_json(cues_path)
    cues["title"] = title
    write_json(cues_path, cues)
    print(json.dumps({"film": str(film.resolve()), "title": title}))
    return 0


# ---------------------------------------------------------------------------
# words
# ---------------------------------------------------------------------------
def flatten_whisper(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict) and "words" in data and isinstance(data["words"], list):
        items = data["words"]
    elif isinstance(data, dict) and "segments" in data:
        items = [w for seg in data["segments"] for w in seg.get("words", [])]
    else:
        raise FilmError("word timings must be a list of {word,start,end}, {'words': [...]}, or Whisper JSON with segments[].words[]")
    out = []
    for w in items:
        text = str(w.get("word", w.get("text", ""))).strip()
        if not text:
            continue
        out.append({"word": text, "start": round(float(w["start"]), 3), "end": round(float(w["end"]), 3)})
    if not out:
        raise FilmError("no words with timings found (Whisper needs --word-timestamps True)")
    return out


def script_tokens(script: Path) -> list[str]:
    text = script.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^\s*#.*$", " ", text)  # headings are not spoken
    text = re.sub(r"\[[^\]]*\]", " ", text)  # performance tags like [warm] are not spoken
    return [t for t in text.split() if norm(t)]


def compare_to_script(words: list[dict[str, Any]], script: Path, fix: bool) -> tuple[float, list[str], int]:
    said = [norm(w["word"]) for w in words]
    toks = script_tokens(script)
    written = [norm(t) for t in toks]
    sm = difflib.SequenceMatcher(a=written, b=said, autojunk=False)
    diffs: list[str] = []
    fixed = 0
    for op, a0, a1, b0, b1 in sm.get_opcodes():
        if op == "equal":
            continue
        at = clock(words[min(b0, len(words) - 1)]["start"]) if words else "?"
        diffs.append(f"{at}: script `{' '.join(toks[a0:a1]) or '-'}` vs heard `{' '.join(w['word'] for w in words[b0:b1]) or '-'}`")
        if fix and op == "replace" and (a1 - a0) == (b1 - b0):
            for k in range(a1 - a0):
                words[b0 + k]["word"] = toks[a0 + k]
                fixed += 1
    return sm.ratio(), diffs, fixed


def cmd_words(args: argparse.Namespace) -> int:
    out = Path(args.output)
    if args.import_json:
        words = flatten_whisper(load_json(Path(args.import_json)))
    else:
        audio = Path(args.audio).expanduser()
        if not audio.is_file():
            raise FilmError(f"no audio at {audio}")
        whisper = shutil.which("modal-whisper") or shutil.which("mlx_whisper")
        if not whisper:
            raise FilmError("neither modal-whisper nor mlx_whisper is on PATH; pass --import with Whisper JSON instead")
        with tempfile.TemporaryDirectory(prefix="vlf-words-") as tmp:
            cmd = [whisper, str(audio), "--word-timestamps", "True", "--output-format", "json", "--output-dir", tmp]
            if args.model:
                cmd += ["--model", args.model]
            if args.language:
                cmd += ["--language", args.language]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode != 0:
                raise FilmError(f"{Path(whisper).name} failed: {proc.stderr.strip()[-600:]}")
            produced = sorted(Path(tmp).glob("*.json"))
            if not produced:
                raise FilmError(f"{Path(whisper).name} wrote no JSON")
            words = flatten_whisper(load_json(produced[0]))
    if args.offset:
        for w in words:
            w["start"] = round(w["start"] + args.offset, 3)
            w["end"] = round(w["end"] + args.offset, 3)
    problems: list[str] = []
    body = f"# Words check\n\n{len(words)} words, {clock(words[0]['start'])} to {clock(words[-1]['end'])}.\n"
    if args.script:
        ratio, diffs, fixed = compare_to_script(words, Path(args.script), args.fix_from_script)
        body += f"\nMatch against `{args.script}`: {ratio:.1%}" + (f" ({fixed} spellings taken from the script)" if fixed else "") + "\n"
        if diffs:
            body += "\n## Differences\n\n" + "\n".join(f"- {d}" for d in diffs[:60]) + "\n"
        if ratio < args.min_match:
            problems.append(f"words match the script at {ratio:.1%}, below {args.min_match:.0%}")
    backwards = [i for i in range(1, len(words)) if words[i]["start"] < words[i - 1]["start"] - 1e-6]
    if backwards:
        problems.append(f"{len(backwards)} words start before the word ahead of them (first at #{backwards[0]})")
    write_json(out, words)
    write_check(out.parent / "check.md", problems, body)
    print(json.dumps({"words": len(words), "out": str(out.resolve()), "check": "pass" if not problems else "fail", "problems": problems}))
    return EXIT_FAIL if problems else 0


# ---------------------------------------------------------------------------
# beats
# ---------------------------------------------------------------------------
def split_beats(words: list[dict[str, Any]], min_len: float, max_len: float, pause: float) -> list[dict[str, Any]]:
    beats: list[list[int]] = []
    cur: list[int] = []
    for i, w in enumerate(words):
        if cur:
            dur = words[cur[-1]]["end"] - words[cur[0]]["start"]
            gap = w["start"] - words[cur[-1]]["end"]
            ended = bool(re.search(r"[.!?:;,]$", words[cur[-1]]["word"]))
            if (w["end"] - words[cur[0]]["start"] > max_len) or (dur >= min_len and (gap >= pause or ended)):
                beats.append(cur)
                cur = []
        cur.append(i)
    if cur:
        beats.append(cur)
    out = []
    for n, b in enumerate(beats, 1):
        out.append(
            {
                "n": n,
                "word_index": b[0],
                "start": words[b[0]]["start"],
                "end": words[b[-1]]["end"],
                "text": " ".join(words[i]["word"] for i in b),
            }
        )
    return out


def cmd_beats(args: argparse.Namespace) -> int:
    words = load_json(Path(args.words))
    if isinstance(words, dict):
        words = words.get("words", [])
    beats = split_beats(words, args.min, args.max, args.pause)
    write_json(Path(args.output), beats)
    for b in beats:
        print(f"{b['n']:3d}  {clock(b['start'])}  {b['end'] - b['start']:4.1f}s  {b['text']}")
    lens = [b["end"] - b["start"] for b in beats]
    print(json.dumps({"beats": len(beats), "mean_s": round(sum(lens) / len(lens), 2), "longest_s": round(max(lens), 2), "out": str(Path(args.output).resolve())}))
    return 0


# ---------------------------------------------------------------------------
# check (the cue sheet)
# ---------------------------------------------------------------------------
def check_cues(film: Path, max_hold: float | None = None) -> tuple[list[str], dict[str, Any]]:
    design, words, sheet = load_film(film)
    start, end = film_span(words, sheet)
    hold_limit = max_hold if max_hold is not None else float((design.get("cadence") or {}).get("max_hold_s", 4.0))
    cues, problems = resolve_cues(sheet, words, end)
    chapters = {c["id"] for c in sheet.get("chapters", [])}
    ids: set[str] = set()
    for c in cues:
        cid = c.get("id")
        if not cid:
            problems.append(f"cue at {clock(c['start'])} has no id")
        elif cid in ids:
            problems.append(f"{cid}: id used twice")
        ids.add(cid or "")
        if not str(c.get("show", "")).strip():
            problems.append(f"{cid}: `show` is empty; say what appears")
        if chapters and c.get("chapter") not in chapters:
            problems.append(f"{cid}: chapter `{c.get('chapter')}` is not in chapters")
    for a, b in zip(cues, cues[1:]):
        if b["start"] <= a["start"]:
            problems.append(f"{b.get('id')}: starts at {clock(b['start'])}, not after {a.get('id')} ({clock(a['start'])})")
    marks = [start] + [c["start"] for c in cues] + [end]
    owners = [None] + cues
    longest = 0.0
    for i in range(len(marks) - 1):
        gap = marks[i + 1] - marks[i]
        owner = owners[i]
        if gap > hold_limit and not (owner and owner.get("hold")):
            where = f"after {owner.get('id')}" if owner else "before the first cue"
            problems.append(f"{gap:.1f}s {where} ({clock(marks[i])} to {clock(marks[i + 1])}) with no new picture; add a cue or mark `hold` with why")
        if not (owner and owner.get("hold")):
            longest = max(longest, gap)
    for ch in chapters - {c.get("chapter") for c in cues}:
        problems.append(f"chapter `{ch}` has no cues")
    rows = ["| cue | at | gap | chapter | words under it | what appears |", "| --- | --- | --- | --- | --- | --- |"]
    for c in cues:
        said = " ".join(w["word"] for w in words if c["start"] - 1e-6 <= w["start"] < c["end"] - 1e-6)
        said = (said[:70] + "...") if len(said) > 73 else said
        gap = c["end"] - c["start"]
        flag = " (hold)" if c.get("hold") else ""
        rows.append(f"| {c.get('id')} | {clock(c['start'])} | {gap:.1f}s{flag} | {c.get('chapter', '')} | {said} | {c.get('show', '')} |")
    body = (
        f"# Cue check: {sheet.get('title', film.name)}\n\n"
        f"{len(cues)} cues over {end - start:.1f}s ({60 * len(cues) / max(end - start, 1e-6):.0f} a minute); "
        f"longest stretch without a cue {longest:.1f}s (limit {hold_limit:g}s).\n\n" + "\n".join(rows) + "\n"
    )
    summary = {
        "cues": len(cues),
        "per_minute": round(60 * len(cues) / max(end - start, 1e-6), 1),
        "longest_gap_s": round(longest, 2),
        "limit_s": hold_limit,
        "problems": problems,
    }
    write_check(film / "03_cues" / "check.md", problems, body)
    return problems, summary


def cmd_check(args: argparse.Namespace) -> int:
    film = Path(args.film).expanduser()
    problems, summary = check_cues(film, args.max_hold)
    summary["check"] = str((film / "03_cues" / "check.md").resolve())
    print(json.dumps(summary, indent=1))
    return EXIT_FAIL if problems else 0


# ---------------------------------------------------------------------------
# serve, stills, render
# ---------------------------------------------------------------------------
class RangeHandler(http.server.SimpleHTTPRequestHandler):
    """Static files with byte ranges (so audio can seek) and no caching."""

    def log_message(self, *a: Any) -> None:  # quiet
        pass

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_head(self):  # type: ignore[override]
        rng = self.headers.get("Range")
        path = Path(self.translate_path(self.path))
        if not rng or not path.is_file():
            return super().send_head()
        m = re.match(r"bytes=(\d+)-(\d*)", rng)
        size = path.stat().st_size
        if not m:
            return super().send_head()
        a = int(m.group(1))
        b = int(m.group(2)) if m.group(2) else size - 1
        b = min(b, size - 1)
        if a > b:
            self.send_error(416)
            return None
        f = path.open("rb")
        f.seek(a)
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(str(path)))
        self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
        self.send_header("Content-Length", str(b - a + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        self._range_left = b - a + 1
        return f

    def copyfile(self, source, outputfile):  # type: ignore[override]
        left = getattr(self, "_range_left", None)
        if left is None:
            return super().copyfile(source, outputfile)
        while left > 0:
            chunk = source.read(min(65536, left))
            if not chunk:
                break
            outputfile.write(chunk)
            left -= len(chunk)


class QuietServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address) -> None:  # a browser dropping a range request is normal
        pass


def start_server(root: Path, port: int = 0) -> QuietServer:
    handler = functools.partial(RangeHandler, directory=str(root))
    server = QuietServer(("127.0.0.1", port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def stage_url(server: QuietServer, query: str = "") -> str:
    return f"http://127.0.0.1:{server.server_address[1]}/04_scenes/stage.html{query}"


def cmd_serve(args: argparse.Namespace) -> int:
    film = Path(args.film).expanduser().resolve()
    film_paths(film)
    server = start_server(film, args.port)
    print(f"Preview with sound: {stage_url(server, '?play')}")
    print(f"One frame:          {stage_url(server, '?t=12.5')}")
    print("Ctrl-C stops the server.", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
    return 0


def run_capture(argv: list[str]) -> dict[str, Any]:
    node = shutil.which("node")
    if not node:
        raise FilmError("node is not on PATH (Node 22+ renders the stage)")
    proc = subprocess.run([node, str(KIT / "capture.mjs"), *argv], capture_output=True, text=True)
    if proc.returncode != 0:
        raise FilmError(proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else "capture failed")
    lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("{")]
    return json.loads(lines[-1]) if lines else {}


def font_for(size: int):
    from PIL import ImageFont

    for cand in ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Helvetica.ttc", "/Library/Fonts/Arial.ttf"):
        if Path(cand).exists():
            try:
                return ImageFont.truetype(cand, size)
            except OSError:
                continue
    return ImageFont.load_default()


def contact_sheet(stills: list[Path], labels: list[str], out: Path, cols: int = 4, tile_w: int = 480) -> None:
    from PIL import Image, ImageDraw

    tile_h = tile_w * 9 // 16
    label_h = 58
    rows = math.ceil(len(stills) / cols)
    sheet = Image.new("RGB", (cols * (tile_w + 10) + 10, rows * (tile_h + label_h + 10) + 10), (22, 24, 30))
    draw = ImageDraw.Draw(sheet)
    f_main, f_sub = font_for(16), font_for(13)
    for i, (p, label) in enumerate(zip(stills, labels)):
        x = 10 + (i % cols) * (tile_w + 10)
        y = 10 + (i // cols) * (tile_h + label_h + 10)
        with Image.open(p) as im:
            sheet.paste(im.convert("RGB").resize((tile_w, tile_h)), (x, y))
        head, _, rest = label.partition("\n")
        draw.text((x + 2, y + tile_h + 6), head, fill=(240, 240, 245), font=f_main)
        line = rest[:68] + ("..." if len(rest) > 68 else "")
        draw.text((x + 2, y + tile_h + 30), line, fill=(160, 166, 178), font=f_sub)
    sheet.save(out)


def cmd_stills(args: argparse.Namespace) -> int:
    film = Path(args.film).expanduser().resolve()
    design, words, sheet = load_film(film)
    start, end = film_span(words, sheet)
    cues, problems = resolve_cues(sheet, words, end)
    if problems:
        raise FilmError("cue sheet does not resolve; run `voice-led-film check` first: " + problems[0])
    if args.at in ("cues", "mid"):
        times = [round(c["start"] + min(1.4, 0.6 * (c["end"] - c["start"])), 3) for c in cues] if args.at == "mid" else [round(c["start"] + 0.05, 3) for c in cues]
        labels = [f"{c.get('id')}  {clock(c['start'])}\n{c.get('show', '')}" for c in cues]
    else:
        times = [float(x) for x in args.at.split(",") if x.strip()]
        labels = [clock(t) for t in times]
    out_dir = Path(args.output) if args.output else film / "04_scenes" / "stills"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    server = start_server(film)
    try:
        size = "x".join(str(v) for v in design.get("size", [1920, 1080]))
        run_capture(["--url", stage_url(server), "--size", size, "--stills", ",".join(str(t) for t in times), "--out-dir", str(out_dir)])
    finally:
        server.shutdown()
    metrics = load_json(out_dir / "metrics.json")
    stills = [out_dir / m["file"] for m in metrics]
    contact_sheet(stills, labels, out_dir / "sheet.png")
    min_px = float((design.get("type") or {}).get("min_px", 30))
    problems = []
    for lab, m in zip(labels, metrics):
        name = lab.split("\n")[0]
        for s in m.get("small_text", []):
            problems.append(f"{name}: text `{s['text']}` renders at {s['px']}px, under {min_px:g}px")
        for o in m.get("outside_safe", []):
            problems.append(f"{name}: text `{o['text']}` sits outside the safe area at {o['box']}")
    smallest = min((m["min_text_px"] for m in metrics if m.get("min_text_px") is not None), default=None)
    body = f"# Stills check\n\n{len(metrics)} stills; contact sheet `stills/sheet.png`; smallest visible text {smallest}px (floor {min_px:g}px).\n"
    write_check(film / "04_scenes" / "check.md", problems, body)
    print(json.dumps({"stills": len(metrics), "sheet": str((out_dir / 'sheet.png').resolve()), "smallest_text_px": smallest, "problems": problems[:20]}, indent=1))
    return EXIT_FAIL if problems else 0


def vtt_time(s: float) -> str:
    s = max(0.0, s)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{int(h):02d}:{int(m):02d}:{sec:06.3f}"


def cmd_render(args: argparse.Namespace) -> int:
    film = Path(args.film).expanduser().resolve()
    design, words, sheet = load_film(film)
    start, end = film_span(words, sheet)
    t0 = args.start if args.start is not None else start
    t1 = args.end if args.end is not None else end
    out = Path(args.output) if args.output else film / "05_render" / "film.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    audio = film / sheet.get("audio", "01_voice/voice.wav")
    if not audio.is_file():
        raise FilmError(f"no sound at {audio} (cues.json `audio`)")
    server = start_server(film)
    try:
        size = "x".join(str(v) for v in design.get("size", [1920, 1080]))
        fps = str(design.get("fps", 30))
        cap = run_capture(
            ["--url", stage_url(server), "--size", size, "--fps", fps, "--from", str(t0), "--to", str(t1), "--out", str(out), "--audio", str(audio)]
            + (["--preset", "veryfast", "--crf", "22"] if args.draft else [])
        )
    finally:
        server.shutdown()
    rdir = out.parent
    shift = -t0
    chunks = caption_chunks([w for w in words if t0 - 1e-6 <= w["start"] < t1], design.get("captions") or {})
    vtt = ["WEBVTT", ""]
    for i, c in enumerate(chunks, 1):
        vtt += [str(i), f"{vtt_time(c['start'] + shift)} --> {vtt_time(c['end'] + shift)}", c["text"], ""]
    (rdir / "captions.vtt").write_text("\n".join(vtt), encoding="utf-8")
    cues, _ = resolve_cues(sheet, words, end)
    chap_lines = []
    names = {c["id"]: c.get("label", c["id"]) for c in sheet.get("chapters", [])}
    seen: set[str] = set()
    for c in cues:
        ch = c.get("chapter")
        if ch and ch not in seen and t0 - 1e-6 <= c["start"] < t1:
            seen.add(ch)
            at = 0.0 if not chap_lines else c["start"] - t0
            chap_lines.append(f"{int(at // 60)}:{int(at % 60):02d} {names.get(ch, ch)}")
    (rdir / "chapters.txt").write_text("\n".join(chap_lines) + "\n", encoding="utf-8")

    problems: list[str] = []
    cad = design.get("cadence") or {}
    limit = float(cad.get("max_hold_s", 4.0)) + float(cad.get("render_slack_s", 0.5))
    vp = shutil.which("visual-proof")
    cad_summary: dict[str, Any] = {}
    if vp:
        cmd = [vp, "cadence", str(out), "-o", str(rdir / "cadence"), "--fail-gap", f"{limit:g}"]
        for m in cad.get("mask", [[0, 0.82, 1, 0.18]]):
            cmd += ["--mask", ",".join(str(v) for v in m)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        try:
            cad_summary = json.loads(proc.stdout)
        except json.JSONDecodeError:
            problems.append(f"visual-proof cadence did not run: {proc.stderr.strip()[-300:]}")
        if proc.returncode == EXIT_FAIL:
            problems.append(f"{cad_summary.get('longest_gap_s')}s with no new picture (limit {limit:g}s); see 05_render/cadence/cadence.png")
    else:
        problems.append("visual-proof is not on PATH, so the cadence check did not run")
    min_px = float((design.get("type") or {}).get("min_px", 30))
    linger = float((design.get("type") or {}).get("small_text_seconds", 0.4))
    lingering = [s for s in cap.get("small_text", []) if s["seconds"] >= linger]
    for s in lingering:
        problems.append(f"text `{s['text']}` stays under {min_px:g}px ({s['px']}px) for {s['seconds']}s from {clock(s['at'])}")
    small = min((s["px"] for s in lingering), default=None)
    body = (
        f"# Render check\n\n`{out.name}`: {clock(t0)} to {clock(t1)}, {cap.get('frames')} frames at {fps} fps in {cap.get('seconds')}s.\n\n"
        f"- Cadence: longest stretch with nothing new {cad_summary.get('longest_gap_s')}s (limit {limit:g}s); "
        f"new picture in {round(100 * (cad_summary.get('novel_share') or 0))}% of moments. Sheet: `cadence/cadence.png`.\n"
        f"- Text under {min_px:g}px for {linger:g}s or longer: {len(lingering)} (entrances that scale up from small pass through the floor briefly and are not counted).\n"
        f"- Captions: `captions.vtt` ({len(chunks)} cues). Chapters: `chapters.txt`.\n"
        f"- Still to do by a person: watch it once with sound, start to finish.\n"
    )
    write_check(rdir / "check.md", problems, body)
    print(json.dumps({"film": str(out), "longest_gap_s": cad_summary.get("longest_gap_s"), "novel_share": cad_summary.get("novel_share"), "lingering_small_text": len(lingering), "problems": problems}, indent=1))
    return EXIT_FAIL if problems else 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="voice-led-film", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    n = sub.add_parser("new", help="Make a film folder from the template (stages, contracts, kit).")
    n.add_argument("film")
    n.add_argument("--title")
    n.add_argument("--kit-only", action="store_true", help="Refresh stage.html, kit.js and kit.css in an existing film.")
    n.set_defaults(func=cmd_new)

    w = sub.add_parser("words", help="Word timings from the finished voice (modal-whisper), checked against the script.")
    w.add_argument("audio", nargs="?", default="", help="The finished voice (01_voice/voice.wav).")
    w.add_argument("-o", "--output", required=True, help="words.json to write (02_words/words.json).")
    w.add_argument("--import", dest="import_json", help="Use existing Whisper JSON or a {word,start,end} list instead of transcribing.")
    w.add_argument("--script", help="script.md to compare against; writes the match into check.md.")
    w.add_argument("--fix-from-script", action="store_true", help="Where one heard word stands for one script word, keep the script's spelling.")
    w.add_argument("--min-match", type=float, default=0.97, help="Fail the check below this script match (default 0.97).")
    w.add_argument("--offset", type=float, default=0.0, help="Seconds to add to every timing (when the voice sits inside a longer sound file).")
    w.add_argument("--model", default=None)
    w.add_argument("--language", default="en")
    w.set_defaults(func=cmd_words)

    b = sub.add_parser("beats", help="Split the words into phrase beats: the skeleton for the cue sheet.")
    b.add_argument("words")
    b.add_argument("-o", "--output", required=True)
    b.add_argument("--min", type=float, default=1.2, help="Shortest beat in seconds before a pause can end it (default 1.2).")
    b.add_argument("--max", type=float, default=3.5, help="Longest beat in seconds (default 3.5).")
    b.add_argument("--pause", type=float, default=0.28, help="Silence that ends a beat (default 0.28s).")
    b.set_defaults(func=cmd_beats)

    c = sub.add_parser("check", help="Check the cue sheet against the words: every cue lands, nothing holds too long.")
    c.add_argument("film")
    c.add_argument("--max-hold", type=float, default=None, help="Longest stretch without a new cue (default: design.json cadence.max_hold_s, else 4).")
    c.set_defaults(func=cmd_check)

    s = sub.add_parser("serve", help="Serve the film folder for a live preview with sound.")
    s.add_argument("film")
    s.add_argument("--port", type=int, default=8765)
    s.set_defaults(func=cmd_serve)

    st = sub.add_parser("stills", help="Render stills (one per cue by default) with text metrics and a contact sheet.")
    st.add_argument("film")
    st.add_argument("--at", default="mid", help="`mid` (default, inside each cue), `cues` (each cue start), or comma-separated seconds.")
    st.add_argument("-o", "--output", default=None, help="Folder for the stills (default 04_scenes/stills).")
    st.set_defaults(func=cmd_stills)

    r = sub.add_parser("render", help="Render the film frame by frame with its sound, captions file, chapters and cadence check.")
    r.add_argument("film")
    r.add_argument("--start", type=float, default=None)
    r.add_argument("--end", type=float, default=None)
    r.add_argument("-o", "--output", default=None, help="Video to write (default 05_render/film.mp4).")
    r.add_argument("--draft", action="store_true", help="Faster, lighter encode for a look.")
    r.set_defaults(func=cmd_render)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except FilmError as exc:
        print(f"voice-led-film: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
