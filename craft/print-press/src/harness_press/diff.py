"""Per-page pixel regression diff between baseline PNGs/PDF and an updated PDF."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from dataclasses import asdict, dataclass, field
from typing import Any

from PIL import Image, ImageChops

from .web_assets import find_poppler_tool

# Two pixels per PDF point: a page sized in whole or half points rasterizes to whole pixels.
# At 150 DPI an 8.75" page is 1312.5 px wide, and its half-covered last column and row show
# sub-pixel differences under the page edge that no fully covered pixel does.
DEFAULT_DIFF_DPI = 144


@dataclass
class PageDiff:
    page: int
    width: int
    height: int
    max_delta: int
    mean_abs_delta: float
    size_mismatch: bool = False
    diff_image: str | None = None


@dataclass
class DiffReport:
    baseline: str
    after: str
    dpi: int
    max_delta_limit: int
    baseline_pages: int
    after_pages: int
    max_delta: int
    mean_abs_delta: float
    pages: list[PageDiff] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0 and self.max_delta <= self.max_delta_limit

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["ok"] = self.ok
        return data


def _natural_key(name: str) -> list[int | str]:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name)]


def _collect_pngs(source: str, tmpdir: str, tag: str, dpi: int, pdftoppm: str) -> list[str]:
    if os.path.isdir(source):
        files = sorted(
            (f for f in os.listdir(source) if f.lower().endswith(".png")),
            key=_natural_key,
        )
        return [os.path.join(source, f) for f in files]
    if not os.path.isfile(source):
        raise FileNotFoundError(f"Diff input not found: {source}")
    if source.lower().endswith(".png"):
        return [source]
    prefix = os.path.join(tmpdir, tag)
    subprocess.run([pdftoppm, "-png", "-r", str(dpi), source, prefix], check=True)
    files = sorted(
        (f for f in os.listdir(tmpdir) if f.startswith(f"{tag}-") and f.endswith(".png")),
        key=_natural_key,
    )
    return [os.path.join(tmpdir, f) for f in files]


def _image_delta_metrics(im_a: Image.Image, im_b: Image.Image) -> tuple[int, float, Image.Image]:
    diff = ImageChops.difference(im_a, im_b)
    hist = diff.histogram()
    # RGB histogram has 3 blocks of 256 bins.
    max_delta = 0
    weighted_sum = 0
    total_channels = im_a.width * im_a.height * 3
    for ch in range(3):
        offset = ch * 256
        for val in range(255, 0, -1):
            count = hist[offset + val]
            if count:
                if val > max_delta:
                    max_delta = val
                weighted_sum += val * count
    mean_abs = weighted_sum / max(1, total_channels)
    return max_delta, mean_abs, diff


def diff_pdfs(
    baseline: str | os.PathLike[str],
    after: str | os.PathLike[str],
    *,
    dpi: int = DEFAULT_DIFF_DPI,
    max_delta: int = 0,
    save_diffs_dir: str | os.PathLike[str] | None = None,
) -> DiffReport:
    """Compare baseline PNG directory/PDF against an updated PDF page-by-page."""
    base_path = os.path.abspath(os.fspath(baseline))
    after_path = os.path.abspath(os.fspath(after))
    pdftoppm = find_poppler_tool("pdftoppm")

    if save_diffs_dir is not None:
        os.makedirs(os.fspath(save_diffs_dir), exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="press_diff_") as tmpdir:
        base_pngs = _collect_pngs(base_path, tmpdir, "base", dpi, pdftoppm)
        after_pngs = _collect_pngs(after_path, tmpdir, "after", dpi, pdftoppm)

        errors: list[str] = []
        if len(base_pngs) != len(after_pngs):
            errors.append(f"Page count mismatch: baseline={len(base_pngs)}, after={len(after_pngs)}")
        if len(base_pngs) == 0:
            errors.append("No pages found to compare")

        page_diffs: list[PageDiff] = []
        worst_delta = 0
        mean_sum = 0.0

        for idx, (bp, ap) in enumerate(zip(base_pngs, after_pngs), start=1):
            im_a = Image.open(bp).convert("RGB")
            im_b = Image.open(ap).convert("RGB")
            if im_a.size != im_b.size:
                errors.append(
                    f"Page {idx} dimension mismatch: baseline={im_a.size[0]}x{im_a.size[1]}, "
                    f"after={im_b.size[0]}x{im_b.size[1]}"
                )
                page_diffs.append(
                    PageDiff(
                        page=idx,
                        width=im_b.width,
                        height=im_b.height,
                        max_delta=255,
                        mean_abs_delta=255.0,
                        size_mismatch=True,
                    )
                )
                worst_delta = 255
                mean_sum += 255.0
                continue

            p_max, p_mean, diff_img = _image_delta_metrics(im_a, im_b)
            diff_out: str | None = None
            if p_max > max_delta:
                errors.append(
                    f"Page {idx} pixel delta {p_max} exceeds limit {max_delta} (mean={p_mean:.4f})"
                )
                if save_diffs_dir is not None:
                    diff_out = os.path.join(os.path.abspath(os.fspath(save_diffs_dir)), f"diff-p{idx:02d}.png")
                    amplified = diff_img.point(lambda v: min(255, v * 8))
                    amplified.save(diff_out)

            if p_max > worst_delta:
                worst_delta = p_max
            mean_sum += p_mean
            page_diffs.append(
                PageDiff(
                    page=idx,
                    width=im_a.width,
                    height=im_a.height,
                    max_delta=p_max,
                    mean_abs_delta=round(p_mean, 6),
                    diff_image=diff_out,
                )
            )

        overall_mean = round(mean_sum / max(1, len(page_diffs)), 6)
        return DiffReport(
            baseline=base_path,
            after=after_path,
            dpi=dpi,
            max_delta_limit=max_delta,
            baseline_pages=len(base_pngs),
            after_pages=len(after_pngs),
            max_delta=worst_delta,
            mean_abs_delta=overall_mean,
            pages=page_diffs,
            errors=errors,
        )


def format_diff_summary(report: DiffReport) -> str:
    """Format a compact summary of per-page pixel diffs."""
    status = "PASS" if report.ok else "FAIL"
    lines = [
        f"[{status}] pixel diff @ {report.dpi} DPI (limit max_delta<={report.max_delta_limit})",
        f"  Pages: baseline={report.baseline_pages}, after={report.after_pages}  |  "
        f"max_delta={report.max_delta}  |  mean_abs_delta={report.mean_abs_delta:.6f}",
    ]
    for p in report.pages:
        if p.max_delta > report.max_delta_limit or p.size_mismatch:
            lines.append(
                f"  DIFF p.{p.page:02d}: max_delta={p.max_delta}, mean={p.mean_abs_delta:.6f}"
                + (" [SIZE MISMATCH]" if p.size_mismatch else "")
                + (f" -> {p.diff_image}" if p.diff_image else "")
            )
    for err in report.errors:
        lines.append(f"  ERROR: {err}")
    return "\n".join(lines)
