"""Command-line interface for craft-press (specs, preflight, diff)."""

from __future__ import annotations

import argparse
import json
import sys

from .diff import DEFAULT_DIFF_DPI, diff_pdfs, format_diff_summary
from .preflight import format_preflight_summary, preflight_pdf
from .specs import SPECS, BookSpec, list_specs, lulu_casewrap_spec, lulu_perfect_bound_spec


class UsageError(Exception):
    """A command-line mistake reported as one line with exit status 2."""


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
    custom = {"--trim-w": args.trim_w, "--trim-h": args.trim_h, "--pages": args.pages}
    given = [flag for flag, value in custom.items() if value is not None]
    if args.spec:
        if given:
            raise UsageError(f"give --spec or a custom spec ({', '.join(custom)}), not both")
        if args.spec not in SPECS:
            raise UsageError(f"unknown spec {args.spec!r}; known specs: {', '.join(sorted(SPECS))}")
        return SPECS[args.spec]
    if not given:
        return None
    if len(given) != len(custom):
        missing = [flag for flag in custom if flag not in given]
        raise UsageError(
            f"a custom spec needs --trim-w, --trim-h and --pages together; missing {', '.join(missing)}"
        )
    build = lulu_perfect_bound_spec if args.binding == "perfect-bound" else lulu_casewrap_spec
    try:
        return build(args.trim_w, args.trim_h, args.pages, stock=args.stock)
    except ValueError as exc:
        raise UsageError(str(exc)) from None


def _cmd_preflight(args: argparse.Namespace) -> int:
    spec = _resolve_spec(args)
    try:
        report = preflight_pdf(
            args.pdf,
            spec=spec,
            kind=args.kind,
            dim_tolerance_in=args.dim_tolerance_in,
            allow_low_ppi=args.allow_low_ppi,
            allow_margin_in=args.allow_margin_in,
            allow_gutter_in=args.allow_gutter_in,
            allow_fonts=args.allow_font or (),
            expect_fonts=args.expect_font or (),
            allow_smask=args.allow_smask,
            allow_blank_pages=args.allow_blank_pages,
            check_raster=args.check_raster,
            raster_dpi=args.raster_dpi,
        )
    except FileNotFoundError as exc:
        raise UsageError(str(exc)) from None
    if args.json:
        print(json.dumps(report.to_dict(strict=args.strict), indent=2))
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
    p_pre.add_argument(
        "--spec",
        help="Named Lulu spec (e.g. lulu-8.5x8.5-cw-32, lulu-9x7-pb-32). Without a spec, page count and page size are not checked.",
    )
    p_pre.add_argument("--trim-w", type=float, help="Custom trim width in inches (with --trim-h and --pages).")
    p_pre.add_argument("--trim-h", type=float, help="Custom trim height in inches (with --trim-w and --pages).")
    p_pre.add_argument("--pages", type=int, help="Custom interior page count (with --trim-w and --trim-h).")
    p_pre.add_argument("--binding", choices=("casewrap", "perfect-bound"), default="casewrap")
    p_pre.add_argument("--stock", default="80#", help="Paper stock for perfect-bound spine calculation.")
    p_pre.add_argument("--kind", choices=("interior", "cover", "reader"), help="Override PDF kind auto-detection.")
    p_pre.add_argument("--dim-tolerance-in", type=float, default=0.02, help="Dimension tolerance in inches.")
    p_pre.add_argument(
        "--expect-font",
        action="append",
        help="Intended font family (repeatable). When given, any embedded font from another family is an error; "
        "without it, fallback fonts are caught only by a denylist of system faces.",
    )
    p_pre.add_argument("--allow-low-ppi", type=float, help="Waive image PPI floor down to this value.")
    p_pre.add_argument("--allow-margin-in", type=float, help="Waive outer/gutter text safety margin floor (in).")
    p_pre.add_argument("--allow-gutter-in", type=float, help="Waive inner gutter text margin floor (in).")
    p_pre.add_argument("--allow-font", action="append", help="Skip the font check for names containing this text.")
    p_pre.add_argument("--allow-smask", action="store_true", help="Suppress SMask transparency warnings.")
    p_pre.add_argument("--allow-blank-pages", action="store_true", help="Allow intentionally blank pages.")
    p_pre.add_argument(
        "--check-raster",
        action="store_true",
        help="Rasterize pages to warn about unbled white rims and heavy near-black coverage.",
    )
    p_pre.add_argument("--raster-dpi", type=int, default=72, help="DPI for --check-raster (default 72).")
    p_pre.add_argument("--strict", action="store_true", help="Treat warnings as failures.")
    p_pre.add_argument("--json", action="store_true", help="Emit preflight report as JSON.")
    p_pre.set_defaults(func=_cmd_preflight)

    p_diff = sub.add_parser("diff", help="Compute per-page pixel delta between baseline and updated PDF.")
    p_diff.add_argument("baseline", help="Baseline PNG directory or PDF path.")
    p_diff.add_argument("after", help="Updated PDF or PNG directory path.")
    p_diff.add_argument(
        "--dpi",
        type=int,
        default=DEFAULT_DIFF_DPI,
        help=f"Rasterization DPI for PDF inputs (default {DEFAULT_DIFF_DPI}: two pixels per PDF point, "
        "so point-sized pages have no partly covered edge pixels).",
    )
    p_diff.add_argument("--max-delta", type=int, default=0, help="Maximum allowed per-channel pixel delta (default 0).")
    p_diff.add_argument("--save-diffs", help="Directory to save amplified diff PNGs for failing pages.")
    p_diff.add_argument("--json", action="store_true", help="Emit diff report as JSON.")
    p_diff.set_defaults(func=_cmd_diff)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except UsageError as exc:
        print(f"craft-press: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
