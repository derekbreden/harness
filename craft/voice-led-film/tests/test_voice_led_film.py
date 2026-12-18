#!/usr/bin/env python3
"""Tests for voice-led-film: cue resolution, checks, beats, captions, words, and the kit end to end."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parent.parent
CLI = MODULE_DIR / "voice-led-film"
sys.path.insert(0, str(MODULE_DIR))

import voice_led_film as vlf  # noqa: E402

CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
HAVE_BROWSER = shutil.which("node") is not None and CHROME.exists()


def words_of(text: str, start: float = 1.0, step: float = 0.3, pauses: dict[int, float] | None = None) -> list[dict]:
    out, t = [], start
    for i, w in enumerate(text.split()):
        t += (pauses or {}).get(i, 0.0)
        out.append({"word": w, "start": round(t, 3), "end": round(t + step * 0.8, 3)})
        t += step
    return out


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="test_vlf_")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([str(CLI), *args], capture_output=True, text=True, check=False)

    def make_film(self, words: list[dict], cues: dict, scenes: str | None = None) -> Path:
        film = self.root / "film"
        res = self.run_cli("new", str(film), "--title", "Test film")
        self.assertEqual(res.returncode, 0, res.stderr)
        (film / "02_words" / "words.json").write_text(json.dumps(words))
        (film / "03_cues" / "cues.json").write_text(json.dumps(cues))
        if scenes is not None:
            (film / "04_scenes" / "scenes.js").write_text(scenes)
        return film


class CueTests(Case):
    def test_phrases_resolve_forward_from_the_last_cue(self):
        words = words_of("Home Soda Machine makes soda. Home Soda Machine. Cold soda, on tap.")
        cues, problems = vlf.resolve_cues(
            {"cues": [{"id": "a", "at": "Home Soda Machine"}, {"id": "b", "at": "Home Soda Machine"}, {"id": "c", "at": 4.5}, {"id": "d", "at": "#9"}]},
            words,
            end=10.0,
        )
        self.assertEqual(problems, [])
        self.assertEqual([c["start"] for c in cues], [words[0]["start"], words[5]["start"], 4.5, words[9]["start"]])
        self.assertEqual(cues[0]["end"], cues[1]["start"])
        self.assertEqual(cues[-1]["end"], 10.0)
        _, missing = vlf.resolve_cues({"cues": [{"id": "x", "at": "no such words"}]}, words, 10.0)
        self.assertIn('x: no words "no such words" after 0:00.0', missing[0])

    def test_check_passes_fails_and_honours_hold(self):
        words = words_of("one two three four five six seven eight nine ten eleven twelve", step=0.5)
        chapters = [{"id": "a", "label": "A"}]
        film = self.make_film(
            words,
            {"audio": "01_voice/voice.wav", "end": 8.0, "chapters": chapters, "cues": [
                {"id": "c1", "at": "one", "chapter": "a", "show": "first"},
                {"id": "c2", "at": "five", "chapter": "a", "show": "second"},
                {"id": "c3", "at": "nine", "chapter": "a", "show": "third"},
            ]},
        )
        res = self.run_cli("check", str(film))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual((film / "03_cues" / "check.md").read_text().splitlines()[0], "pass")

        cues = json.loads((film / "03_cues" / "cues.json").read_text())
        cues["cues"].pop(1)
        cues["cues"].append({"id": "c1", "at": "twelve", "chapter": "zz", "show": ""})
        (film / "03_cues" / "cues.json").write_text(json.dumps(cues))
        res = self.run_cli("check", str(film), "--max-hold", "3")
        self.assertEqual(res.returncode, 2)
        problems = json.loads(res.stdout)["problems"]
        self.assertTrue(any("with no new picture" in p for p in problems), problems)
        self.assertTrue(any("id used twice" in p for p in problems), problems)
        self.assertTrue(any("chapter `zz`" in p for p in problems), problems)
        self.assertTrue(any("`show` is empty" in p for p in problems), problems)
        self.assertTrue((film / "03_cues" / "check.md").read_text().startswith("fail: "))

        cues["cues"] = [
            {"id": "c1", "at": "one", "chapter": "a", "show": "first", "hold": "the title lands"},
            {"id": "c3", "at": "nine", "chapter": "a", "show": "third"},
        ]
        (film / "03_cues" / "cues.json").write_text(json.dumps(cues))
        res = self.run_cli("check", str(film), "--max-hold", "4.5")
        self.assertEqual(res.returncode, 0, res.stdout)


class BeatsCaptionsWordsTests(Case):
    def test_beats_split_at_pauses_and_length(self):
        words = words_of("a b c d e f g h i j k l m n", step=0.3, pauses={5: 0.6})
        beats = vlf.split_beats(words, min_len=1.0, max_len=2.0, pause=0.28)
        self.assertEqual(beats[0]["text"], "a b c d e")
        self.assertTrue(all(b["end"] - b["start"] <= 2.0 + 1e-6 for b in beats))
        self.assertEqual(" ".join(b["text"] for b in beats), " ".join(w["word"] for w in words))

    def test_caption_chunks_break_at_sentences_pauses_and_length(self):
        words = words_of("A turn of the handle looks simple. Inside Home Soda Machine, three things make it possible:", pauses={7: 0.6})
        chunks = vlf.caption_chunks(words, {"max_chars": 24})
        texts = [c["text"] for c in chunks]
        self.assertTrue(texts[0].endswith("handle") or texts[0].endswith("looks simple."), texts)
        self.assertTrue(any(t.endswith("simple.") for t in texts), texts)
        self.assertTrue(all(len(t) <= 24 for t in texts), texts)
        self.assertTrue(all(a["end"] <= b["start"] + 1e-6 for a, b in zip(chunks, chunks[1:])))

    def test_words_import_matches_script_and_keeps_its_spelling(self):
        script = self.root / "script.md"
        script.write_text("# Script\n\n[warm] A tiny, one-sixteenth-inch hole turns the flow into a jet.\n")
        heard = words_of("A tiny 1/16 inch hole turns the flow into a jet.")
        src = self.root / "whisper.json"
        src.write_text(json.dumps({"segments": [{"words": heard}]}))
        out = self.root / "02_words" / "words.json"
        res = self.run_cli("words", "--import", str(src), "-o", str(out), "--script", str(script), "--fix-from-script", "--min-match", "0.7")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("Differences", (out.parent / "check.md").read_text())
        strict = self.run_cli("words", "--import", str(src), "-o", str(out), "--script", str(script))
        self.assertEqual(strict.returncode, 2)
        self.assertTrue((out.parent / "check.md").read_text().startswith("fail: words match the script at"))

    def test_new_refuses_a_used_folder_and_refreshes_the_kit(self):
        film = self.make_film(words_of("hello"), {"cues": []})
        again = self.run_cli("new", str(film))
        self.assertEqual(again.returncode, 1)
        self.assertIn("not empty", again.stderr)
        (film / "04_scenes" / "kit.js").write_text("// stale")
        (film / "04_scenes" / "scenes.js").write_text("// mine")
        res = self.run_cli("new", str(film), "--kit-only")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("VLF", (film / "04_scenes" / "kit.js").read_text())
        self.assertEqual((film / "04_scenes" / "scenes.js").read_text(), "// mine")
        for name in ("AGENTS.md", "CONTEXT.md", "01_voice/CONTEXT.md", "05_render/CONTEXT.md", "_shared/design.json"):
            self.assertTrue((film / name).is_file(), name)
        self.assertIn("Test film", (film / "AGENTS.md").read_text())


@unittest.skipUnless(shutil.which("node"), "node is needed to load kit.js")
class KitParityTests(Case):
    def test_kit_and_cli_agree_on_words_cues_and_captions(self):
        words = words_of("A turn of the handle looks simple. Inside Home Soda Machine, three things make it possible: pressure, mixing, and cold.", pauses={7: 0.6, 16: 0.5})
        sheet = {"cues": [{"id": "a", "at": "A turn"}, {"id": "b", "at": "Home Soda"}, {"id": "c", "at": "and cold"}, {"id": "d", "at": 6.1}]}
        probe = self.root / "probe.mjs"
        probe.write_text(
            "import fs from 'node:fs';\n"
            "globalThis.window = globalThis;\n"
            f"eval(fs.readFileSync({json.dumps(str(MODULE_DIR / 'kit' / 'kit.js'))}, 'utf8'));\n"
            f"const words = {json.dumps(words)};\n"
            "VLF.words = words;\n"
            f"const cues = VLF.resolveCues({json.dumps(sheet)}, words, 12);\n"
            "const chunks = VLF.captionChunks(words, {max_chars: 26}).map(c => ({start: +c.start.toFixed(3), end: +c.end.toFixed(3), text: c.words.map(w => w.word).join(' ')}));\n"
            "const norms = ['simple.', 'one-sixteenth-inch', 'Machine,', '\u2019tis', 'U.S.', 'CO\u2082'].map(VLF.norm);\n"
            "console.log(JSON.stringify({cues: cues.map(c => [c.id, c.start, c.end]), chunks, norms}));\n"
        )
        res = subprocess.run(["node", str(probe)], capture_output=True, text=True, check=True)
        js = json.loads(res.stdout)
        cues, problems = vlf.resolve_cues(sheet, words, 12)
        self.assertEqual(problems, [])
        self.assertEqual(js["cues"], [[c["id"], c["start"], c["end"]] for c in cues])
        py_chunks = [{"start": round(c["start"], 3), "end": round(c["end"], 3), "text": c["text"]} for c in vlf.caption_chunks(words, {"max_chars": 26})]
        self.assertEqual(js["chunks"], py_chunks)
        self.assertEqual(js["norms"], [vlf.norm(w) for w in ["simple.", "one-sixteenth-inch", "Machine,", "\u2019tis", "U.S.", "CO\u2082"]])


SCENE = """
VLF.scene("one", { from: 0 }, (root) => {
  const svg = VLF.svgLayer(root);
  const big = VLF.s("text", { x: 960, y: 500, "text-anchor": "middle", "font-size": 90, style: "fill: #fff" }, svg, "Big words");
  const tiny = VLF.s("text", { x: 960, y: 700, "text-anchor": "middle", "font-size": 18, style: "fill: #fff" }, svg, "tiny print");
  const box = VLF.s("rect", { x: 200, y: 200, width: 300, height: 300, fill: "#ff9152" }, svg);
  return (t) => {
    VLF.show(big, t, { at: VLF.when("c1"), dur: 0.3 });
    VLF.show(tiny, t, { at: VLF.when("c2"), dur: 0.2 });
    VLF.place(box, { x: 400 * Math.sin(t * 3), opacity: 1 });
  };
});
"""


@unittest.skipUnless(HAVE_BROWSER, "node and Chrome are needed to render")
class RenderTests(Case):
    def tiny_film(self) -> Path:
        words = words_of("Big words appear now and then tiny print shows up last", start=0.2, step=0.2)
        cues = {"audio": "01_voice/voice.wav", "end": 2.4, "chapters": [{"id": "a", "label": "Only"}], "cues": [
            {"id": "c1", "at": "Big words", "chapter": "a", "show": "big words"},
            {"id": "c2", "at": "tiny print", "chapter": "a", "show": "tiny words"},
        ]}
        film = self.make_film(words, cues, SCENE)
        with wave.open(str(film / "01_voice" / "voice.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"\x00\x00" * 16000 * 3)
        return film

    def test_stills_flag_small_text_and_write_a_sheet(self):
        film = self.tiny_film()
        res = self.run_cli("stills", str(film), "--at", "0.5,2.0")
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        out = json.loads(res.stdout)
        self.assertTrue(any("tiny print" in p for p in out["problems"]), out)
        self.assertFalse(any("Big words" in p for p in out["problems"]), out)
        stills = film / "04_scenes" / "stills"
        for name in ("still-001.png", "still-002.png", "metrics.json", "sheet.png"):
            self.assertTrue((stills / name).is_file(), name)
        self.assertTrue((film / "04_scenes" / "check.md").read_text().startswith("fail: "))

    def test_render_writes_film_captions_chapters_and_a_check(self):
        film = self.tiny_film()
        res = self.run_cli("render", str(film), "--draft")
        self.assertIn(res.returncode, (0, 2), res.stderr)
        rdir = film / "05_render"
        self.assertTrue((rdir / "film.mp4").stat().st_size > 1000)
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(rdir / "film.mp4")], capture_output=True, text=True, check=True)
        self.assertEqual(sorted(probe.stdout.split()), ["audio", "video"])
        self.assertTrue((rdir / "captions.vtt").read_text().startswith("WEBVTT"))
        self.assertEqual((rdir / "chapters.txt").read_text().splitlines()[0], "0:00 Only")
        check = (rdir / "check.md").read_text()
        self.assertIn("tiny print", check)
        self.assertTrue(check.startswith("fail: "))


if __name__ == "__main__":
    unittest.main()
