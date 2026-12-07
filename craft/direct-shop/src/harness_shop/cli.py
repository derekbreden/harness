"""Command-line interface for craft-shop (sync, economics, audit)."""

from __future__ import annotations

import argparse
import json
import sys

from .audit import audit_shop, format_audit_summary
from .economics import evaluate_shop_economics, format_economics_table
from .sync import HAND_EDITED, IN_SYNC, load_shop_json, sync_shop

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_INVALID = 2
EXIT_HAND_EDITED = 3

HAND_EDIT_ADVICE = (
    "Move the change into shop.json and run `craft-shop sync shop.json` again, "
    "or pass --force to discard the edit."
)


def _cmd_sync(args: argparse.Namespace) -> int:
    res = sync_shop(args.shop_json, output_path=args.out, check=args.check, force=args.force)
    refused = res.state == HAND_EDITED and not res.wrote
    if args.json:
        print(json.dumps(res.to_dict(), indent=2))
    elif refused:
        out = sys.stdout if args.check else sys.stderr
        head = f"[HAND-EDITED] {res.output_js}" if args.check else f"Refusing to overwrite {res.output_js}: it was edited by hand."
        print(head, file=out)
        for diff in res.differences:
            print(f"  {diff}", file=out)
        print(HAND_EDIT_ADVICE, file=out)
    elif args.check:
        print(f"[IN SYNC] {res.output_js}" if res.in_sync else f"[OUT OF DATE] {res.output_js} (run `craft-shop sync shop.json`)")
    elif res.wrote:
        print(f"Wrote {res.output_js} ({res.bytes_written} bytes)")
        for diff in res.differences:
            print(f"  discarded hand edit: {diff}")
    else:
        print(f"Up to date: {res.output_js}")
    if refused:
        return EXIT_HAND_EDITED
    return EXIT_OK if res.state == IN_SYNC else EXIT_FAILED


def _cmd_economics(args: argparse.Namespace) -> int:
    data = load_shop_json(args.shop_json)
    report = evaluate_shop_economics(
        args.shop_json,
        data,
        costs_path=args.costs,
        min_margin_pct_override=args.min_margin_pct,
    )
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(format_economics_table(report))
    return EXIT_OK if report.ok else EXIT_FAILED


def _cmd_audit(args: argparse.Namespace) -> int:
    report = audit_shop(args.target, shop_json_path=args.shop_json, costs_path=args.costs)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(format_audit_summary(report))
    return EXIT_OK if report.ok else EXIT_FAILED


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="craft-shop",
        description="Static Stripe Payment Link shop compiler, unit-economics checker, and site auditor.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_sync = sub.add_parser("sync", help="Compile shop.json + shop_runtime.js into static docs/shop.js.")
    p_sync.add_argument("shop_json", help="Path to shop.json.")
    p_sync.add_argument("--out", help="Override output JS path (defaults to shop.json output or docs/shop.js).")
    p_sync.add_argument(
        "--check",
        action="store_true",
        help="Write nothing; exit 1 if docs/shop.js is missing or out of date, 3 if it was edited by hand.",
    )
    p_sync.add_argument("--force", action="store_true", help="Overwrite a hand-edited docs/shop.js.")
    p_sync.add_argument("--json", action="store_true", help="Emit result as JSON.")
    p_sync.set_defaults(func=_cmd_sync)

    p_econ = sub.add_parser("economics", help="Check landed unit cost, Stripe fee, and net margin %% per SKU.")
    p_econ.add_argument("shop_json", help="Path to shop.json.")
    p_econ.add_argument("--costs", help="Private costs file (default: shop.costs.json beside shop.json, else inline costs).")
    p_econ.add_argument(
        "--min-margin",
        "--min-margin-pct",
        dest="min_margin_pct",
        type=float,
        help="Minimum net margin %% each SKU must clear; without one, margins carry no pass/fail verdict.",
    )
    p_econ.add_argument("--json", action="store_true", help="Emit report as JSON.")
    p_econ.set_defaults(func=_cmd_economics)

    p_audit = sub.add_parser("audit", help="Audit HTML SKUs, prices, download links, shop.js state, and economics.")
    p_audit.add_argument("target", help="Repo root or docs/ directory to audit.")
    p_audit.add_argument("--shop-json", help="Optional explicit path to shop.json.")
    p_audit.add_argument("--costs", help="Private costs file (default: shop.costs.json beside shop.json, else inline costs).")
    p_audit.add_argument("--json", action="store_true", help="Emit report as JSON.")
    p_audit.set_defaults(func=_cmd_audit)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, ValueError) as exc:
        print(f"craft-shop: {exc}", file=sys.stderr)
        return EXIT_INVALID


if __name__ == "__main__":
    sys.exit(main())
