"""Command-line interface for craft-press (specs, preflight, diff)."""

from __future__ import annotations

import argparse
import json
import sys

from .diff import diff_pdfs, format_diff_summary
from .preflight import format_preflight_summary, preflight_pdf
from .specs import BookSpec, get_spec, list_specs, lulu_casewrap_spec, lulu_perfect_bound_spec


def _cmd_specs(args: argparse.Namespace) -> int:
    specs = list_specs()
    if args.json:
        print(json.dumps([s.to_dict() for s in specs], indent=2))
        return 0
    header = f"{'SPEC':22} {'BINDING':14} {'PAGES':>5} {'INTERIOR (in)':17} {'SPINE (in)':>10} {'COVER (in)':21}"
    print(header)
    print("-" * len(header))
    for s in specs:
        interior = f"{s.interior_w_in:.2f} x {s.interior_h_in:.2f}"
        cover = f"{s.cover_w_in:.4f} x {s.cover_h_in:.2f}"
        print(f"{s.name:22} {s.binding:14} {s.pages:5d} {interior:17} {s.spine_w_in:10.6f} {cover:21}")
    return 0


def _resolve_spec(args: argparse.Namespace) -> BookSpec | None:
    if args.spec:
        return get_spec(args.spec)
    if args.trim_w is not None and args.trim_h is not None and args.pages is not None:
        if args.binding == "perfect-bound":
            return lulu_perfect_bound_spec(args.trim_w, args.trim_h, args.pages, stock=args.stock)
        return lulu_casewrap_spec(args.trim_w, args.trim_h, args.pages, stock=args.stock)
    return None


def _cmd_preflight(args: argparse.Namespace) -> int:
    spec = _resolve_spec(args)
    report = preflight_pdf(
        args.pdf,
        spec=spec,
        kind=args.kind,
        dim_tolerance_in=args.dim_tolerance_in,
        allow_low_ppi=args.allow_low_ppi,
        allow_margin_in=args.allow_margin_in,
        allow_gutter_in=args.allow_gutter_in,
        allow_fonts=args.allow_font or (),
        allow_smask=args.allow_smask,
        allow_blank_pages=args.allow_blank_pages,
        check_raster=args.check_raster,
        raster_dpi=args.raster_dpi,
    )
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(format_preflight_summary(report, strict=args.strict))
    return 0 if report.passed(strict=args.strict) else 1


def _cmd_diff(args: argparse.Namespace) -> int:
    report = diff_pdfs(
        args.baseline,
        args.after,
        dpi=args.dpi,
        max_delta=args.max_delta,
        save_diffs_dir=args.save_diffs,
    )
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(format_diff_summary(report))
    return 0 if report.ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="craft-press",
        description="Shared Lulu Press book spec, PDF preflight, and pixel-diff bench.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_specs = sub.add_parser("specs", help="List canonical Lulu Press book specifications.")
    p_specs.add_argument("--json", action="store_true", help="Emit specs as JSON.")
    p_specs.set_defaults(func=_cmd_specs)

    p_pre = sub.add_parser("preflight", help="Audit a PDF against Lulu print-readiness gates.")
    p_pre.add_argument("pdf", help="Path to PDF to audit.")
    p_pre.add_argument("--spec", help="Named Lulu spec (e.g. lulu-8.5x8.5-cw-32, lulu-9x7-pb-32).")
    p_pre.add_argument("--trim-w", type=float, help="Custom trim width in inches.")
    p_pre.add_argument("--trim-h", type=float, help="Custom trim height in inches.")
    p_pre.add_argument("--pages", type=int, help="Custom interior page count.")
    p_pre.add_argument("--binding", choices=("casewrap", "perfect-bound"), default="casewrap")
    p_pre.add_argument("--stock", default="80#", help="Paper stock for perfect-bound spine calculation.")
    p_pre.add_argument("--kind", choices=("interior", "cover", "reader"), help="Override PDF kind auto-detection.")
    p_pre.add_argument("--dim-tolerance-in", type=float, default=0.02, help="Dimension tolerance in inches.")
    p_pre.add_argument("--allow-low-ppi", type=float, help="Waive image PPI floor down to this value.")
    p_pre.add_argument("--allow-margin-in", type=float, help="Waive outer/gutter text safety margin floor (in).")
    p_pre.add_argument("--allow-gutter-in", type=float, help="Waive inner gutter text margin floor (in).")
    p_pre.add_argument("--allow-font", action="append", help="Allowlist a font substring against system-font checks.")
    p_pre.add_argument("--allow-smask", action="store_true", help="Suppress SMask transparency warnings.")
    p_pre.add_argument("--allow-blank-pages", action="store_true", help="Allow intentionally blank pages.")
    p_pre.add_argument("--check-raster", action="store_true", help="Rasterize pages to inspect bleed rim & TAC proxy.")
    p_pre.add_argument("--raster-dpi", type=int, default=72, help="DPI for --check-raster (default 72).")
    p_pre.add_argument("--strict", action="store_true", help="Treat warnings as failures.")
    p_pre.add_argument("--json", action="store_true", help="Emit preflight report as JSON.")
    p_pre.set_defaults(func=_cmd_preflight)

    p_diff = sub.add_parser("diff", help="Compute per-page pixel delta between baseline and updated PDF.")
    p_diff.add_argument("baseline", help="Baseline PNG directory or PDF path.")
    p_diff.add_argument("after", help="Updated PDF or PNG directory path.")
    p_diff.add_argument("--dpi", type=int, default=150, help="Rasterization DPI for PDF inputs (default 150).")
    p_diff.add_argument("--max-delta", type=int, default=0, help="Maximum allowed per-channel pixel delta (default 0).")
    p_diff.add_argument("--save-diffs", help="Directory to save amplified diff PNGs for failing pages.")
    p_diff.add_argument("--json", action="store_true", help="Emit diff report as JSON.")
    p_diff.set_defaults(func=_cmd_diff)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
