"""Command-line interface for craft-shop (sync, economics, audit)."""

from __future__ import annotations

import argparse
import json
import sys

from .audit import audit_shop, format_audit_summary
from .economics import evaluate_economics, format_economics_table
from .sync import load_shop_json, sync_shop


def _cmd_sync(args: argparse.Namespace) -> int:
    res = sync_shop(args.shop_json, output_path=args.out, check=args.check)
    if args.json:
        print(json.dumps(res.to_dict(), indent=2))
    else:
        if args.check:
            state = "IN SYNC" if res.in_sync else "OUT OF SYNC"
            print(f"[{state}] {res.output_js}")
        elif res.wrote:
            print(f"Wrote {res.output_js} ({res.bytes_written} bytes)")
        else:
            print(f"Up to date: {res.output_js}")
    return 0 if res.in_sync else 1


def _cmd_economics(args: argparse.Namespace) -> int:
    data = load_shop_json(args.shop_json)
    report = evaluate_economics(data, min_margin_pct_override=args.min_margin_pct)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(format_economics_table(report))
    return 0 if report.ok else 1


def _cmd_audit(args: argparse.Namespace) -> int:
    report = audit_shop(args.target, shop_json_path=args.shop_json, live=args.live)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(format_audit_summary(report))
    return 0 if report.ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="craft-shop",
        description="Static Stripe Payment Link shop compiler, unit-economics checker, and site auditor.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_sync = sub.add_parser("sync", help="Compile shop.json + shop_runtime.js into static docs/shop.js.")
    p_sync.add_argument("shop_json", help="Path to shop.json.")
    p_sync.add_argument("--out", help="Override output JS path (defaults to shop.json output or docs/shop.js).")
    p_sync.add_argument("--check", action="store_true", help="Exit non-zero if docs/shop.js is missing or stale.")
    p_sync.add_argument("--json", action="store_true", help="Emit result as JSON.")
    p_sync.set_defaults(func=_cmd_sync)

    p_econ = sub.add_parser("economics", help="Check landed unit cost, Stripe fee, and net margin % per SKU.")
    p_econ.add_argument("shop_json", help="Path to shop.json.")
    p_econ.add_argument("--min-margin-pct", type=float, help="Override minimum net margin % threshold.")
    p_econ.add_argument("--json", action="store_true", help="Emit report as JSON.")
    p_econ.set_defaults(func=_cmd_economics)

    p_audit = sub.add_parser("audit", help="Audit HTML SKUs, prices, download PDFs, economics, and live Stripe links.")
    p_audit.add_argument("target", help="Repo root or docs/ directory to audit.")
    p_audit.add_argument("--shop-json", help="Optional explicit path to shop.json.")
    p_audit.add_argument("--live", action="store_true", help="Send HTTP requests to verify Stripe Payment Links.")
    p_audit.add_argument("--json", action="store_true", help="Emit report as JSON.")
    p_audit.set_defaults(func=_cmd_audit)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
