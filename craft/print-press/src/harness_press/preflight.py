"""Universal PDF preflight bench for WeasyPrint and Rust print-ready Lulu PDFs."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

import pdfplumber
from PIL import Image

from .specs import BookSpec
from .web_assets import find_poppler_tool

DEFAULT_SYSTEM_FONT_DENYLIST: tuple[str, ...] = (
    "Arial",
    "Helvetica",
    "Times",
    "Courier",
    "AppleColorEmoji",
    "LastResort",
    "SFNS",
    "SanFrancisco",
    "LucidaGrande",
    "Geneva",
    "Menlo",
    "Monaco",
    "PingFang",
)


@dataclass
class FontAudit:
    name: str
    base_name: str
    font_type: str
    encoding: str
    embedded: bool
    subset: bool
    unicode_map: bool


@dataclass
class ImageAudit:
    page: int
    num: int
    kind: str
    width: int
    height: int
    color: str
    x_ppi: float | None
    y_ppi: float | None


@dataclass
class MarginFinding:
    page: int
    edge: str
    margin_in: float
    required_in: float
    word: str


@dataclass
class RasterPageAudit:
    page: int
    max_tac_pct: float
    high_tac_pixel_pct: float
    bleed_rim_issues: list[str] = field(default_factory=list)


@dataclass
class PreflightReport:
    pdf_path: str
    kind: str
    spec_name: str | None
    page_count: int
    expected_pages: int | None
    mediabox_in: tuple[float, float] | None
    trimbox_in: tuple[float, float] | None
    fonts: list[FontAudit] = field(default_factory=list)
    image_count: int = 0
    smask_count: int = 0
    min_image_ppi: float | None = None
    images_under_150_ppi: int = 0
    images_under_300_ppi: int = 0
    offpage_clipped_words: int = 0
    min_margins_in: dict[str, float] = field(default_factory=dict)
    margin_violations: list[MarginFinding] = field(default_factory=list)
    blank_pages: list[int] = field(default_factory=list)
    link_annotations: int = 0
    raster_pages: list[RasterPageAudit] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0

    def passed(self, *, strict: bool = False) -> bool:
        if strict:
            return len(self.errors) == 0 and len(self.warnings) == 0
        return len(self.errors) == 0

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["ok"] = self.ok
        return data


def _strip_subset_prefix(font_name: str) -> str:
    return re.sub(r"^[A-Z]{6}\+", "", font_name)


def parse_pdffonts_output(stdout: str) -> list[FontAudit]:
    """Parse pdffonts tabular output robustly, handling spaces inside font names and types."""
    lines = [line.rstrip("\n") for line in stdout.splitlines() if line.strip()]
    sep_idx = next((i for i, line in enumerate(lines) if re.match(r"^-+(\s+-+)+\s*$", line)), None)
    if sep_idx is None:
        return []

    spans = [(m.start(), m.end()) for m in re.finditer(r"-+", lines[sep_idx])]
    audits: list[FontAudit] = []
    tail_re = re.compile(r"\s+(yes|no)\s+(yes|no)\s+(yes|no)\s+\d+\s+\d+\s*$")

    for line in lines[sep_idx + 1 :]:
        if len(spans) >= 6:
            emb_raw = line[spans[3][0] : spans[3][1]].strip()
            sub_raw = line[spans[4][0] : spans[4][1]].strip()
            uni_raw = line[spans[5][0] : spans[5][1]].strip()
            if emb_raw in ("yes", "no") and sub_raw in ("yes", "no") and uni_raw in ("yes", "no"):
                name = line[spans[0][0] : spans[0][1]].strip()
                ftype = line[spans[1][0] : spans[1][1]].strip()
                enc = line[spans[2][0] : spans[2][1]].strip()
                audits.append(
                    FontAudit(
                        name=name,
                        base_name=_strip_subset_prefix(name),
                        font_type=ftype,
                        encoding=enc,
                        embedded=(emb_raw == "yes"),
                        subset=(sub_raw == "yes"),
                        unicode_map=(uni_raw == "yes"),
                    )
                )
                continue

        # Fallback when an extra-wide font name shifts columns right.
        m = tail_re.search(line)
        if not m:
            continue
        prefix = line[: m.start()].rstrip()
        parts = re.split(r"\s{2,}", prefix)
        name = parts[0].strip() if parts else prefix
        ftype = parts[1].strip() if len(parts) > 1 else ""
        enc = parts[2].strip() if len(parts) > 2 else ""
        audits.append(
            FontAudit(
                name=name,
                base_name=_strip_subset_prefix(name),
                font_type=ftype,
                encoding=enc,
                embedded=(m.group(1) == "yes"),
                subset=(m.group(2) == "yes"),
                unicode_map=(m.group(3) == "yes"),
            )
        )
    return audits


def parse_pdfimages_output(stdout: str) -> list[ImageAudit]:
    """Parse `pdfimages -list` rows into structured ImageAudit records."""
    lines = [line.rstrip("\n") for line in stdout.splitlines() if line.strip()]
    sep_idx = next((i for i, line in enumerate(lines) if re.match(r"^-+(\s*-+)*\s*$", line)), None)
    if sep_idx is None:
        return []

    def _opt_float(token: str) -> float | None:
        try:
            return float(token)
        except ValueError:
            return None

    audits: list[ImageAudit] = []
    for line in lines[sep_idx + 1 :]:
        parts = line.split()
        if len(parts) < 14:
            continue
        try:
            page = int(parts[0])
            num = int(parts[1])
            kind = parts[2]
            width = int(parts[3])
            height = int(parts[4])
            color = parts[5]
        except ValueError:
            continue
        # Standard poppler format: ... object_id gen x-ppi y-ppi size ratio (16 cols)
        if len(parts) >= 16:
            x_ppi = _opt_float(parts[12])
            y_ppi = _opt_float(parts[13])
        else:
            x_ppi = _opt_float(parts[-4])
            y_ppi = _opt_float(parts[-3])
        audits.append(
            ImageAudit(
                page=page,
                num=num,
                kind=kind,
                width=width,
                height=height,
                color=color,
                x_ppi=x_ppi,
                y_ppi=y_ppi,
            )
        )
    return audits


def _audit_raster_pages(
    pdf_path: str,
    *,
    bleed_in: float,
    dpi: int,
    high_tac_threshold_pct: float = 280.0,
) -> list[RasterPageAudit]:
    pdftoppm = find_poppler_tool("pdftoppm")
    results: list[RasterPageAudit] = []
    with tempfile.TemporaryDirectory(prefix="press_preflight_") as tmpdir:
        prefix = os.path.join(tmpdir, "pg")
        subprocess.run([pdftoppm, "-png", "-r", str(dpi), pdf_path, prefix], check=True)
        files = sorted(
            (f for f in os.listdir(tmpdir) if f.startswith("pg-") and f.endswith(".png")),
            key=lambda name: [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", name)],
        )
        bleed_px = max(2, int(round(bleed_in * dpi))) if bleed_in > 0 else 0

        for idx, fname in enumerate(files, start=1):
            im = Image.open(os.path.join(tmpdir, fname)).convert("RGB")
            w, h = im.size
            px = im.load()

            # Downsample stride for fast TAC proxy across large spreads.
            step = max(1, min(w, h) // 180)
            total_samples = 0
            high_tac_samples = 0
            max_tac = 0.0
            for y in range(0, h, step):
                for x in range(0, w, step):
                    r, g, b = px[x, y]
                    total_samples += 1
                    rn, gn, bn = r / 255.0, g / 255.0, b / 255.0
                    k = 1.0 - max(rn, gn, bn)
                    if k >= 0.999:
                        # Pure RGB black typically converts to ~300% rich black without CMYK profile.
                        tac = 300.0
                    else:
                        c = (1.0 - rn - k) / (1.0 - k)
                        m = (1.0 - gn - k) / (1.0 - k)
                        yv = (1.0 - bn - k) / (1.0 - k)
                        # Approximate ICC perceptual CMYK with 60% GCR lift on deep shadows.
                        gcr_lift = 0.65 * k if k > 0.70 else 0.0
                        tac = (c + m + yv + k + gcr_lift) * 100.0
                    if tac > max_tac:
                        max_tac = tac
                    if tac >= high_tac_threshold_pct:
                        high_tac_samples += 1

            bleed_issues: list[str] = []
            if bleed_px >= 3 and w > bleed_px * 4 and h > bleed_px * 4:
                edge_checks = [
                    ("top", [(x, 1, x, bleed_px + 2) for x in range(bleed_px, w - bleed_px, 2)]),
                    ("bottom", [(x, h - 2, x, h - bleed_px - 3) for x in range(bleed_px, w - bleed_px, 2)]),
                    ("left", [(1, y, bleed_px + 2, y) for y in range(bleed_px, h - bleed_px, 2)]),
                    ("right", [(w - 2, y, w - bleed_px - 3, y) for y in range(bleed_px, h - bleed_px, 2)]),
                ]
                for edge_name, pairs in edge_checks:
                    if not pairs:
                        continue
                    white_bleed_with_dark_inner = 0
                    for ox, oy, ix, iy in pairs:
                        or_, og, ob = px[ox, oy]
                        ir, ig, ib = px[ix, iy]
                        if min(or_, og, ob) >= 248 and max(ir, ig, ib) <= 215:
                            white_bleed_with_dark_inner += 1
                    ratio = white_bleed_with_dark_inner / len(pairs)
                    if ratio > 0.25:
                        bleed_issues.append(
                            f"{edge_name} bleed rim looks unbled ({ratio * 100:.0f}% white outer edge next to non-white trim)"
                        )

            results.append(
                RasterPageAudit(
                    page=idx,
                    max_tac_pct=round(max_tac, 1),
                    high_tac_pixel_pct=round((high_tac_samples / max(1, total_samples)) * 100.0, 2),
                    bleed_rim_issues=bleed_issues,
                )
            )
    return results


def _detect_kind(page_count: int, w_in: float, h_in: float, spec: BookSpec | None) -> str:
    if spec is None:
        return "cover" if page_count == 1 else "interior"
    tol = 0.05
    if page_count == 1 and abs(w_in - spec.cover_w_in) <= tol and abs(h_in - spec.cover_h_in) <= tol:
        return "cover"
    if page_count == spec.reader_pages and abs(w_in - spec.trim_w_in) <= tol and abs(h_in - spec.trim_h_in) <= tol:
        return "reader"
    return "interior"


def preflight_pdf(
    pdf_path: str | os.PathLike[str],
    *,
    spec: BookSpec | None = None,
    kind: str | None = None,
    dim_tolerance_in: float = 0.02,
    outer_margin_in: float = 0.50,
    gutter_margin_in: float = 0.50,
    allow_low_ppi: float | None = None,
    allow_margin_in: float | None = None,
    allow_gutter_in: float | None = None,
    allow_fonts: Sequence[str] = (),
    allow_smask: bool = False,
    allow_blank_pages: bool = False,
    check_raster: bool = False,
    raster_dpi: int = 72,
    tac_warn_area_pct: float = 15.0,
) -> PreflightReport:
    """Audit a print or reader PDF for dimensions, fonts, image PPI, margins, links, and bleed."""
    path = os.path.abspath(os.fspath(pdf_path))
    if not os.path.exists(path):
        raise FileNotFoundError(f"PDF not found: {path}")

    min_outer = allow_margin_in if allow_margin_in is not None else outer_margin_in
    min_gutter = (
        allow_gutter_in
        if allow_gutter_in is not None
        else (allow_margin_in if allow_margin_in is not None else gutter_margin_in)
    )
    ppi_error_floor = allow_low_ppi if allow_low_ppi is not None else 150.0
    ppi_warn_floor = allow_low_ppi if allow_low_ppi is not None else 300.0
    allowed_font_tokens = tuple(tok.lower() for tok in allow_fonts)

    with pdfplumber.open(path) as pdf:
        page_count = len(pdf.pages)
        if page_count == 0:
            rep = PreflightReport(
                pdf_path=path,
                kind=kind or "interior",
                spec_name=spec.name if spec else None,
                page_count=0,
                expected_pages=spec.pages if spec else None,
                mediabox_in=None,
                trimbox_in=None,
            )
            rep.errors.append("PDF has 0 pages")
            return rep

        p0 = pdf.pages[0]
        p0_w_in = float(p0.width) / 72.0
        p0_h_in = float(p0.height) / 72.0
        resolved_kind = kind or _detect_kind(page_count, p0_w_in, p0_h_in, spec)

        expected_pages: int | None = None
        expected_media: tuple[float, float] | None = None
        expected_trim: tuple[float, float] | None = None
        if spec is not None:
            if resolved_kind == "interior":
                expected_pages = spec.pages
                expected_media = (spec.interior_w_in, spec.interior_h_in)
                expected_trim = (spec.trim_w_in, spec.trim_h_in)
            elif resolved_kind == "cover":
                expected_pages = 1
                expected_media = (spec.cover_w_in, spec.cover_h_in)
                expected_trim = (
                    spec.cover_w_in - 2.0 * spec.cover_wrap_in,
                    spec.cover_h_in - 2.0 * spec.cover_wrap_in,
                )
            elif resolved_kind == "reader":
                expected_pages = spec.reader_pages
            else:
                raise ValueError(f"Unsupported PDF kind: {resolved_kind!r}")

        p0_tb = p0.trimbox
        p0_tb_in = (
            round((float(p0_tb[2]) - float(p0_tb[0])) / 72.0, 4),
            round((float(p0_tb[3]) - float(p0_tb[1])) / 72.0, 4),
        )
        report = PreflightReport(
            pdf_path=path,
            kind=resolved_kind,
            spec_name=spec.name if spec else None,
            page_count=page_count,
            expected_pages=expected_pages,
            mediabox_in=(round(p0_w_in, 4), round(p0_h_in, 4)),
            trimbox_in=p0_tb_in,
        )

        if expected_pages is not None and page_count != expected_pages:
            report.errors.append(
                f"Page count mismatch: got {page_count}, expected {expected_pages} ({spec.name} {resolved_kind})"
            )

        min_m: dict[str, float] = {}
        eps = 1e-3

        for idx, page in enumerate(pdf.pages, start=1):
            pw = float(page.width)
            ph = float(page.height)
            w_in = pw / 72.0
            h_in = ph / 72.0

            if expected_media is not None:
                ew, eh = expected_media
                if abs(w_in - ew) > dim_tolerance_in or abs(h_in - eh) > dim_tolerance_in:
                    report.errors.append(
                        f"Page {idx} MediaBox {w_in:.4f}\"x{h_in:.4f}\" exceeds ±{dim_tolerance_in}\" of {ew:.4f}\"x{eh:.4f}\""
                    )
            elif resolved_kind == "reader" and spec is not None:
                valid_single = abs(w_in - spec.trim_w_in) <= dim_tolerance_in and abs(h_in - spec.trim_h_in) <= dim_tolerance_in
                valid_spread = abs(w_in - 2.0 * spec.trim_w_in) <= dim_tolerance_in and abs(h_in - spec.trim_h_in) <= dim_tolerance_in
                if not (valid_single or valid_spread):
                    report.errors.append(
                        f"Reader page {idx} MediaBox {w_in:.4f}\"x{h_in:.4f}\" matches neither single nor spread trim"
                    )

            mb = tuple(float(v) for v in page.mediabox)
            tb = tuple(float(v) for v in page.trimbox)
            has_distinct_trim = any(abs(tb[i] - mb[i]) > 0.5 for i in range(4))
            if has_distinct_trim:
                tb_w_in = (tb[2] - tb[0]) / 72.0
                tb_h_in = (tb[3] - tb[1]) / 72.0
                if expected_trim is not None:
                    etw, eth = expected_trim
                    if abs(tb_w_in - etw) > dim_tolerance_in or abs(tb_h_in - eth) > dim_tolerance_in:
                        report.errors.append(
                            f"Page {idx} TrimBox {tb_w_in:.4f}\"x{tb_h_in:.4f}\" exceeds ±{dim_tolerance_in}\" of {etw:.4f}\"x{eth:.4f}\""
                        )
                tx0 = tb[0] - mb[0]
                tx1 = tb[2] - mb[0]
                ttop = mb[3] - tb[3]
                tbot = mb[3] - tb[1]
            else:
                if resolved_kind == "interior":
                    inset_pt = (spec.bleed_in if spec else 0.125) * 72.0
                elif resolved_kind == "cover":
                    inset_pt = (spec.cover_wrap_in if spec else 0.125) * 72.0
                else:
                    inset_pt = 0.0
                tx0, ttop, tx1, tbot = inset_pt, inset_pt, pw - inset_pt, ph - inset_pt

            # Print link annotations check.
            for annot in page.annots or []:
                subtype = str(annot.get("data", {}).get("Subtype", annot.get("subtype", ""))).lstrip("/")
                if subtype == "Link" or annot.get("uri"):
                    report.link_annotations += 1

            # Visible-MediaBox text safety margins.
            visible_words = 0
            for word in page.extract_words() or []:
                wx0 = float(word["x0"])
                wx1 = float(word["x1"])
                wtop = float(word["top"])
                wbot = float(word["bottom"])
                if wx1 <= 0.5 or wx0 >= pw - 0.5 or wbot <= 0.5 or wtop >= ph - 0.5:
                    report.offpage_clipped_words += 1
                    continue
                visible_words += 1

                margins = {
                    "left": (wx0 - tx0) / 72.0,
                    "right": (tx1 - wx1) / 72.0,
                    "top": (wtop - ttop) / 72.0,
                    "bottom": (tbot - wbot) / 72.0,
                }
                for edge_name, val in margins.items():
                    if edge_name not in min_m or val < min_m[edge_name]:
                        min_m[edge_name] = round(val, 4)

                if resolved_kind == "interior":
                    # Page 1 and odd pages are recto (inner gutter on left); even pages are verso (gutter on right).
                    gutter_edge = "left" if idx % 2 == 1 else "right"
                    edge_reqs = {
                        "top": min_outer,
                        "bottom": min_outer,
                        "left": min_gutter if gutter_edge == "left" else min_outer,
                        "right": min_gutter if gutter_edge == "right" else min_outer,
                    }
                    for edge_name, req in edge_reqs.items():
                        val = margins[edge_name]
                        if val + eps < req:
                            label = "gutter" if edge_name == gutter_edge else edge_name
                            report.margin_violations.append(
                                MarginFinding(
                                    page=idx,
                                    edge=label,
                                    margin_in=round(val, 4),
                                    required_in=req,
                                    word=str(word.get("text", "")),
                                )
                            )
                elif resolved_kind == "cover":
                    for edge_name, val in margins.items():
                        if val + eps < min_outer:
                            report.margin_violations.append(
                                MarginFinding(
                                    page=idx,
                                    edge=edge_name,
                                    margin_in=round(val, 4),
                                    required_in=min_outer,
                                    word=str(word.get("text", "")),
                                )
                            )

            # Blank page detection checks visible text, images, and vector primitives.
            has_visible_chars = any(
                float(c["x1"]) > 0.5
                and float(c["x0"]) < pw - 0.5
                and float(c["bottom"]) > 0.5
                and float(c["top"]) < ph - 0.5
                for c in (page.chars or [])
            )
            has_marks = (
                visible_words > 0
                or has_visible_chars
                or bool(page.images)
                or bool(page.lines)
                or bool(page.rects)
                or bool(page.curves)
            )
            if not has_marks:
                report.blank_pages.append(idx)

        report.min_margins_in = min_m

    if report.margin_violations:
        worst = min(report.margin_violations, key=lambda v: v.margin_in)
        report.errors.append(
            f"{len(report.margin_violations)} text safety-margin violation(s); worst p.{worst.page} "
            f"{worst.edge}={worst.margin_in:.3f}\" < {worst.required_in:.2f}\" ({worst.word!r})"
        )

    if report.blank_pages and not allow_blank_pages:
        report.errors.append(f"Blank page(s) detected: {report.blank_pages}")

    if report.link_annotations > 0:
        if resolved_kind in ("interior", "cover"):
            report.errors.append(
                f"Print PDF contains {report.link_annotations} link annotation(s) (must be 0)"
            )
        else:
            report.warnings.append(f"Reader PDF contains {report.link_annotations} link annotation(s)")

    # Font audit via pdffonts.
    pdffonts = find_poppler_tool("pdffonts")
    font_proc = subprocess.run([pdffonts, path], capture_output=True, text=True, check=True)
    report.fonts = parse_pdffonts_output(font_proc.stdout)
    for f in report.fonts:
        if not f.embedded:
            report.errors.append(f"Unembedded font: {f.name} ({f.font_type})")
        base_low = f.base_name.lower()
        is_allowed = any(tok in base_low for tok in allowed_font_tokens)
        if not is_allowed:
            for denied in DEFAULT_SYSTEM_FONT_DENYLIST:
                if denied.lower() in base_low:
                    report.errors.append(f"System font leak: {f.name} (matched {denied})")
                    break

    # Image PPI & SMask audit via pdfimages -list.
    pdfimages = find_poppler_tool("pdfimages")
    img_proc = subprocess.run([pdfimages, "-list", path], capture_output=True, text=True, check=True)
    img_rows = parse_pdfimages_output(img_proc.stdout)
    ppis: list[float] = []
    for row in img_rows:
        if row.kind == "smask":
            report.smask_count += 1
            continue
        if row.kind != "image":
            continue
        report.image_count += 1
        vals = [v for v in (row.x_ppi, row.y_ppi) if v is not None]
        if vals:
            eff_ppi = min(vals)
            ppis.append(eff_ppi)
            if eff_ppi < 150.0:
                report.images_under_150_ppi += 1
            if eff_ppi < 300.0:
                report.images_under_300_ppi += 1

    if ppis:
        report.min_image_ppi = round(min(ppis), 1)
        if report.min_image_ppi < ppi_error_floor:
            report.errors.append(
                f"Low-resolution raster image(s): min {report.min_image_ppi:.1f} PPI < {ppi_error_floor:.0f} PPI "
                f"({report.images_under_150_ppi} under 150 PPI)"
            )
        elif report.min_image_ppi < ppi_warn_floor:
            report.warnings.append(
                f"Raster image(s) below {ppi_warn_floor:.0f} PPI: min {report.min_image_ppi:.1f} PPI "
                f"({report.images_under_300_ppi} under 300 PPI)"
            )

    if report.smask_count > 0 and not allow_smask and resolved_kind in ("interior", "cover"):
        report.warnings.append(
            f"{report.smask_count} transparency SMask layer(s) present (verify POD press flattening)"
        )

    # Optional raster bleed-rim continuity & TAC ink proxy check.
    if check_raster:
        bleed_for_raster = 0.0
        if resolved_kind == "interior":
            bleed_for_raster = spec.bleed_in if spec else 0.125
        elif resolved_kind == "cover":
            bleed_for_raster = spec.cover_wrap_in if spec else 0.125
        report.raster_pages = _audit_raster_pages(
            path,
            bleed_in=bleed_for_raster,
            dpi=raster_dpi,
        )
        for rp in report.raster_pages:
            for issue in rp.bleed_rim_issues:
                report.warnings.append(f"Page {rp.page} raster bleed: {issue}")
            if rp.high_tac_pixel_pct > tac_warn_area_pct:
                report.warnings.append(
                    f"Page {rp.page} high dark-ink TAC proxy: {rp.high_tac_pixel_pct:.1f}% of pixels >=280% "
                    f"(max {rp.max_tac_pct:.0f}%)"
                )

    return report


def format_preflight_summary(report: PreflightReport, *, strict: bool = False) -> str:
    """Format a compact human-readable preflight report table."""
    status = "PASS" if report.passed(strict=strict) else "FAIL"
    lines = [
        f"[{status}] {os.path.basename(report.pdf_path)} ({report.kind}"
        + (f", spec={report.spec_name}" if report.spec_name else "")
        + ")",
        f"  Pages: {report.page_count}"
        + (f" / {report.expected_pages}" if report.expected_pages is not None else "")
        + (
            f"  |  MediaBox: {report.mediabox_in[0]:.4f}\"x{report.mediabox_in[1]:.4f}\""
            if report.mediabox_in
            else ""
        ),
        f"  Fonts: {len(report.fonts)} embedded={sum(1 for f in report.fonts if f.embedded)}/{len(report.fonts)}",
        f"  Images: {report.image_count} (min_ppi={report.min_image_ppi}, <150={report.images_under_150_ppi}, <300={report.images_under_300_ppi}, smask={report.smask_count})",
        f"  Margins (in from trim): {report.min_margins_in or 'no visible text'}"
        + (f"  |  offpage_clipped={report.offpage_clipped_words}" if report.offpage_clipped_words else ""),
        f"  Blank pages: {len(report.blank_pages)}  |  Link annotations: {report.link_annotations}",
    ]
    for err in report.errors:
        lines.append(f"  ERROR: {err}")
    for warn in report.warnings:
        lines.append(f"  WARN:  {warn}")
    return "\n".join(lines)
