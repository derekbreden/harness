"""Extract searchable text from binary and text assets attached to claude.ai chats.

Supports:
  - Plain text / code / markdown / CSV / JSON / XML / HTML / SVG
  - PDFs (via `pdftotext`, falling back to native macOS Vision OCR for scanned PDFs)
  - Images (PNG, JPEG, WebP, GIF, HEIC, TIFF, BMP) via compiled Apple Vision OCR
  - Office documents (.docx/.doc/.rtf/.odt via macOS `textutil`; .xlsx/.pptx via stdlib zip+XML)

Raw binary files are written only to ephemeral temp files and deleted immediately
after extraction; only extracted text and metadata are persisted.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile


MAX_EXTRACTED_CHARS = 120_000
MAX_OCR_PDF_PAGES = 25

TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".jsonl",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env", ".log",
    ".xml", ".svg", ".css", ".scss", ".less", ".sql", ".graphql",
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".sh", ".bash", ".zsh",
    ".swift", ".rs", ".go", ".java", ".kt", ".c", ".h", ".cpp", ".hpp", ".cc",
    ".cs", ".rb", ".php", ".pl", ".lua", ".r", ".m", ".mm", ".cfm", ".cfc",
    ".vue", ".svelte", ".astro", ".dockerfile", ".makefile", ".gitignore",
    ".diff", ".patch", ".tex", ".bib", ".org", ".adl", ".scad", ".gcode",
}

IMAGE_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".heif", ".tif", ".tiff", ".bmp",
}

TEXTUTIL_EXTENSIONS = {".docx", ".doc", ".rtf", ".odt", ".html", ".htm", ".webarchive"}

_ALNUM_RE = re.compile(r"[A-Za-z0-9]")

DEFAULT_VISION_BIN = Path(
    os.environ.get(
        "CLAUDE_SYNC_VISION_BIN",
        os.path.expanduser("~/.local/share/harness/claude-chat-sync/vision-ocr"),
    )
)
VISION_SOURCE = Path(__file__).resolve().with_name("vision_ocr.swift")


def ensure_vision_binary(bin_path: Path = DEFAULT_VISION_BIN) -> Path | None:
    """Compile vision_ocr.swift on demand if missing or stale; return binary path or None."""
    if bin_path.is_file() and os.access(bin_path, os.X_OK):
        if not VISION_SOURCE.is_file() or bin_path.stat().st_mtime >= VISION_SOURCE.stat().st_mtime:
            return bin_path
    if not VISION_SOURCE.is_file():
        return None
    swiftc = shutil.which("swiftc") or "/usr/bin/swiftc"
    if not os.path.exists(swiftc):
        return None
    bin_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = bin_path.with_suffix(".tmp")
    proc = subprocess.run(
        [
            swiftc, "-O",
            "-framework", "Vision",
            "-framework", "AppKit",
            "-framework", "ImageIO",
            "-framework", "PDFKit",
            str(VISION_SOURCE),
            "-o", str(tmp_out),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        tmp_out.unlink(missing_ok=True)
        return None
    os.replace(tmp_out, bin_path)
    os.chmod(bin_path, 0o755)
    return bin_path


class VisionOCRWorker:
    """Persistent subprocess running `vision-ocr --batch-stdin` for fast batch OCR."""

    def __init__(self, bin_path: Path | None = None, max_pdf_pages: int = MAX_OCR_PDF_PAGES):
        self.bin_path = bin_path or ensure_vision_binary()
        self.max_pdf_pages = max_pdf_pages
        self._proc: subprocess.Popen | None = None

    def _start(self):
        if self._proc is not None and self._proc.poll() is None:
            return
        if not self.bin_path:
            return
        self._proc = subprocess.Popen(
            [str(self.bin_path), "--batch-stdin", "--max-pdf-pages", str(self.max_pdf_pages)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )

    def ocr_file(self, path: str | Path) -> dict:
        if not self.bin_path:
            return {"ok": False, "text": "", "error": "vision-ocr unavailable"}
        self._start()
        if not self._proc or not self._proc.stdin or not self._proc.stdout:
            return {"ok": False, "text": "", "error": "vision-ocr failed to start"}
        try:
            import json

            self._proc.stdin.write(f"{path}\n")
            self._proc.stdin.flush()
            line = self._proc.stdout.readline()
            if not line:
                self.close()
                return {"ok": False, "text": "", "error": "vision-ocr closed unexpectedly"}
            return json.loads(line)
        except Exception as exc:
            self.close()
            return {"ok": False, "text": "", "error": str(exc)}

    def close(self):
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.close()
                self._proc.wait(timeout=3)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def _truncate(text: str, limit: int = MAX_EXTRACTED_CHARS) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\x0c", "\n\n").strip()
    if len(text) <= limit:
        return text
    return (
        text[:limit].rstrip()
        + f"\n\n[... truncated at {limit:,} chars of {len(text):,} total ...]"
    )


def _sniff_kind(data: bytes, filename: str, media_type: str) -> str:
    ext = Path(filename or "").suffix.lower()
    mt = (media_type or "").lower()

    if data.startswith(b"%PDF-") or ext == ".pdf" or "pdf" in mt:
        return "pdf"
    if (
        data.startswith(b"\x89PNG\r\n\x1a\n")
        or data.startswith(b"\xff\xd8\xff")
        or (data.startswith(b"RIFF") and data[8:12] == b"WEBP")
        or data.startswith((b"GIF87a", b"GIF89a"))
        or ext in IMAGE_EXTENSIONS
        or mt.startswith("image/")
    ):
        return "image"
    if ext == ".xlsx" or "spreadsheetml" in mt:
        return "xlsx"
    if ext == ".pptx" or "presentationml" in mt:
        return "pptx"
    if ext in TEXTUTIL_EXTENSIONS or "wordprocessingml" in mt or "msword" in mt or "rtf" in mt:
        return "textutil"
    if ext in TEXT_EXTENSIONS or mt.startswith("text/") or mt in ("application/json", "application/xml", "application/javascript"):
        return "text"
    # Heuristic: small/medium blob without NUL bytes that decodes cleanly as UTF-8
    if data and b"\x00" not in data[:8192]:
        try:
            sample = data[:16384].decode("utf-8")
            printable = sum(1 for ch in sample if ch.isprintable() or ch in "\n\r\t")
            if sample and printable / len(sample) >= 0.92:
                return "text"
        except UnicodeDecodeError:
            pass
    return "binary"


def _extract_xlsx(path: Path) -> str:
    out_parts = []
    with zipfile.ZipFile(path, "r") as zf:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            for si in root.findall("s:si", ns):
                shared.append("".join(t.text or "" for t in si.iter() if t.tag.endswith("}t") or t.tag == "t"))

        sheet_names = sorted(
            n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
        )
        for sname in sheet_names:
            root = ET.fromstring(zf.read(sname))
            rows = []
            for row in root.iter():
                if not (row.tag.endswith("}row") or row.tag == "row"):
                    continue
                cells = []
                for c in row:
                    if not (c.tag.endswith("}c") or c.tag == "c"):
                        continue
                    ctype = c.attrib.get("t", "")
                    val = ""
                    if ctype == "inlineStr":
                        val = "".join(t.text or "" for t in c.iter() if t.tag.endswith("}t") or t.tag == "t")
                    else:
                        v_el = next((ch for ch in c if ch.tag.endswith("}v") or ch.tag == "v"), None)
                        if v_el is not None and v_el.text is not None:
                            if ctype == "s":
                                try:
                                    val = shared[int(v_el.text)]
                                except (ValueError, IndexError):
                                    val = v_el.text
                            else:
                                val = v_el.text
                    cells.append(val.replace("\t", " ").replace("\n", " ").strip())
                if any(cells):
                    rows.append("\t".join(cells).rstrip("\t"))
            if rows:
                out_parts.append(f"--- {Path(sname).stem} ---\n" + "\n".join(rows))
    return "\n\n".join(out_parts)


def _extract_pptx(path: Path) -> str:
    slides = []
    with zipfile.ZipFile(path, "r") as zf:
        names = sorted(
            (n for n in zf.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
            key=lambda n: int(re.search(r"(\d+)", Path(n).stem).group(1)),
        )
        for idx, sname in enumerate(names, 1):
            root = ET.fromstring(zf.read(sname))
            paras = []
            for p in root.iter():
                if p.tag.endswith("}p") or p.tag == "p":
                    txt = "".join(t.text or "" for t in p.iter() if t.tag.endswith("}t") or t.tag == "t").strip()
                    if txt:
                        paras.append(txt)
            if paras:
                slides.append(f"--- Slide {idx} ---\n" + "\n".join(paras))
    return "\n\n".join(slides)


def _extract_pdf(path: Path, ocr_worker: VisionOCRWorker | None = None) -> tuple[str, str]:
    pdftotext = shutil.which("pdftotext") or "/opt/homebrew/bin/pdftotext"
    text = ""
    if os.path.exists(pdftotext):
        try:
            proc = subprocess.run(
                [pdftotext, "-layout", str(path), "-"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if proc.returncode == 0:
                text = (proc.stdout or "").strip()
        except Exception:
            pass
    if len(_ALNUM_RE.findall(text)) >= 40:
        return text, "pdftotext"
    # Fallback: scanned / image-only PDF -> Apple Vision OCR
    worker = ocr_worker or VisionOCRWorker()
    own_worker = ocr_worker is None
    try:
        res = worker.ocr_file(path)
        if res.get("ok") and res.get("text"):
            return res["text"], "pdf_vision_ocr"
    finally:
        if own_worker:
            worker.close()
    return text, "pdftotext_empty"


def _extract_textutil(path: Path) -> str:
    if not os.path.exists("/usr/bin/textutil"):
        return ""
    proc = subprocess.run(
        ["/usr/bin/textutil", "-convert", "txt", "-stdout", str(path)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    return (proc.stdout or "").strip() if proc.returncode == 0 else ""


def _clean_ocr_text(text: str) -> str:
    cleaned = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(_ALNUM_RE.findall(cleaned)) < 4:
        return ""
    return cleaned


def extract_text_from_bytes(
    data: bytes,
    filename: str = "",
    media_type: str = "",
    *,
    ocr_worker: VisionOCRWorker | None = None,
    max_chars: int = MAX_EXTRACTED_CHARS,
) -> dict:
    """Return {'method': str, 'text': str, 'char_count': int, 'error': str|None}."""
    if not data:
        return {"method": "empty", "text": "", "char_count": 0, "error": None}

    kind = _sniff_kind(data, filename, media_type)

    if kind == "text":
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1", errors="replace")
        text = _truncate(text, max_chars)
        return {"method": "utf8_text", "text": text, "char_count": len(text), "error": None}

    if kind == "binary":
        return {"method": "unsupported_binary", "text": "", "char_count": 0, "error": None}

    suffix = Path(filename or "").suffix.lower()
    if not suffix:
        suffix = {
            "pdf": ".pdf",
            "image": ".png",
            "xlsx": ".xlsx",
            "pptx": ".pptx",
            "textutil": ".docx",
        }.get(kind, ".bin")

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix="claude-sync-", suffix=suffix, delete=False) as tf:
            tf.write(data)
            tmp_path = Path(tf.name)

        if kind == "pdf":
            raw_text, method = _extract_pdf(tmp_path, ocr_worker=ocr_worker)
            text = _truncate(raw_text, max_chars)
            return {"method": method, "text": text, "char_count": len(text), "error": None}

        if kind == "image":
            worker = ocr_worker or VisionOCRWorker()
            own_worker = ocr_worker is None
            try:
                res = worker.ocr_file(tmp_path)
            finally:
                if own_worker:
                    worker.close()
            if not res.get("ok"):
                return {"method": "vision_ocr_failed", "text": "", "char_count": 0, "error": res.get("error")}
            text = _truncate(_clean_ocr_text(res.get("text", "")), max_chars)
            method = "vision_ocr" if text else "vision_ocr_no_text"
            return {"method": method, "text": text, "char_count": len(text), "error": None}

        if kind == "xlsx":
            text = _truncate(_extract_xlsx(tmp_path), max_chars)
            return {"method": "xlsx_xml", "text": text, "char_count": len(text), "error": None}

        if kind == "pptx":
            text = _truncate(_extract_pptx(tmp_path), max_chars)
            return {"method": "pptx_xml", "text": text, "char_count": len(text), "error": None}

        if kind == "textutil":
            text = _truncate(_extract_textutil(tmp_path), max_chars)
            return {"method": "textutil", "text": text, "char_count": len(text), "error": None}

        return {"method": "unsupported_binary", "text": "", "char_count": 0, "error": None}
    except Exception as exc:
        return {"method": f"{kind}_error", "text": "", "char_count": 0, "error": str(exc)}
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


class ExtractCache:
    """Local SQLite cache mapping file_uuid -> extracted text so binaries are processed once."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(self.db_path), timeout=30.0)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode=WAL;")
        self.con.execute(
            """
            CREATE TABLE IF NOT EXISTS extracted_files (
                file_uuid TEXT PRIMARY KEY,
                file_name TEXT,
                file_kind TEXT,
                media_type TEXT,
                size_bytes INTEGER,
                method TEXT NOT NULL,
                text TEXT NOT NULL,
                error TEXT,
                extracted_at TEXT NOT NULL
            )
            """
        )
        self.con.commit()

    def get(self, file_uuid: str) -> dict | None:
        row = self.con.execute(
            "SELECT * FROM extracted_files WHERE file_uuid = ?", (file_uuid,)
        ).fetchone()
        return dict(row) if row else None

    def put(
        self,
        file_uuid: str,
        *,
        file_name: str,
        file_kind: str,
        media_type: str,
        size_bytes: int | None,
        method: str,
        text: str,
        error: str | None,
        extracted_at: str,
    ):
        self.con.execute(
            """
            INSERT INTO extracted_files
                (file_uuid, file_name, file_kind, media_type, size_bytes, method, text, error, extracted_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(file_uuid) DO UPDATE SET
                file_name = excluded.file_name,
                file_kind = excluded.file_kind,
                media_type = excluded.media_type,
                size_bytes = excluded.size_bytes,
                method = excluded.method,
                text = excluded.text,
                error = excluded.error,
                extracted_at = excluded.extracted_at
            """,
            (file_uuid, file_name, file_kind, media_type, size_bytes, method, text, error, extracted_at),
        )
        self.con.commit()

    def close(self):
        self.con.close()
