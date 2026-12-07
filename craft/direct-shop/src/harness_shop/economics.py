"""Landed unit economics and margin gate checks for direct-sold physical books."""

from __future__ import annotations

import os
import subprocess
from dataclasses import asdict, dataclass, field
from typing import Any

from .sync import read_json

DEFAULT_STRIPE_PCT = 0.029
DEFAULT_STRIPE_FIXED = 0.30
COSTS_FILENAME = "shop.costs.json"
INLINE_COSTS = "inline costs in shop.json"
NO_COSTS = "none found (no --costs file, no shop.costs.json, no inline costs)"

REQUIRED_COSTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("print_cost", ("print_cost", "printCost")),
    ("inbound_ship", ("inbound_ship", "inboundShip")),
    ("packaging", ("packaging",)),
    ("outbound_ship", ("outbound_ship", "outboundShip")),
)

PASS = "PASS"
FAIL = "FAIL"
NO_VERDICT = "NO VERDICT"


@dataclass
class SkuEconomics:
    sku: str
    retail_price: float
    customer_ship: float
    gross_revenue: float
    print_cost: float
    inbound_ship: float
    packaging: float
    outbound_ship: float
    other_cost: float
    stripe_fee: float
    total_cost: float
    gross_profit: float
    net_margin_pct: float
    min_margin_pct: float | None
    status: str
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.status != FAIL


@dataclass
class NotEvaluated:
    sku: str
    missing: list[str]


@dataclass
class EconomicsReport:
    skus: list[SkuEconomics] = field(default_factory=list)
    not_evaluated: list[NotEvaluated] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    costs_source: str = INLINE_COSTS

    @property
    def evaluated_all(self) -> bool:
        return bool(self.skus) and not self.not_evaluated

    @property
    def ok(self) -> bool:
        """Every SKU was evaluated and none fell below a given minimum margin."""
        return self.evaluated_all and not self.errors

    @property
    def has_minimum(self) -> bool:
        return any(s.min_margin_pct is not None for s in self.skus)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "evaluated_all": self.evaluated_all,
            "costs_source": self.costs_source,
            "skus": [asdict(s) for s in self.skus],
            "not_evaluated": [asdict(n) for n in self.not_evaluated],
            "errors": list(self.errors),
            "notes": list(self.notes),
        }


def _number(mapping: dict[str, Any], *keys: str) -> float | None:
    """Return the first present key as a float, None when absent; reject non-numbers."""
    for key in keys:
        if key in mapping and mapping[key] is not None:
            value = mapping[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{key} (not a number)")
            return float(value)
    return None


def load_costs(
    shop_json_path: str | os.PathLike[str],
    costs_path: str | os.PathLike[str] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Locate private unit costs: an explicit file, else shop.costs.json beside shop.json, else inline.

    Returns (costs data or None for inline, source label).
    """
    if costs_path is not None:
        path = os.path.abspath(os.fspath(costs_path))
    else:
        path = os.path.join(os.path.dirname(os.path.abspath(os.fspath(shop_json_path))), COSTS_FILENAME)
        if not os.path.isfile(path):
            return None, INLINE_COSTS
    data = read_json(path)
    if not isinstance(data, dict) or not isinstance(data.get("skus"), dict):
        raise ValueError(f"{path}: expected JSON object with a 'skus' mapping")
    return data, path


def unignored_costs_warning(costs_file: str) -> str | None:
    """Warn when a costs file sits in a git work tree without being git-ignored."""
    try:
        proc = subprocess.run(
            ["git", "-C", os.path.dirname(costs_file), "check-ignore", "-q", "--", costs_file],
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 1:
        return None
    return (
        f"{costs_file} is not git-ignored; add {os.path.basename(costs_file)} to .gitignore "
        "so private costs are never committed"
    )


def evaluate_shop_economics(
    shop_json_path: str | os.PathLike[str],
    shop_data: dict[str, Any],
    *,
    costs_path: str | os.PathLike[str] | None = None,
    min_margin_pct_override: float | None = None,
) -> EconomicsReport:
    """Evaluate a shop.json with its private costs located by load_costs."""
    costs_data, source = load_costs(shop_json_path, costs_path)
    report = evaluate_economics(
        shop_data,
        costs_data=costs_data,
        costs_source=source,
        min_margin_pct_override=min_margin_pct_override,
    )
    if costs_data is not None:
        warning = unignored_costs_warning(source)
        if warning:
            report.notes.append(warning)
    return report


def evaluate_economics(
    shop_data: dict[str, Any],
    *,
    costs_data: dict[str, Any] | None = None,
    costs_source: str = INLINE_COSTS,
    min_margin_pct_override: float | None = None,
) -> EconomicsReport:
    """Compute landed cost, Stripe fee, gross profit, and net margin % for every SKU.

    Costs and the economics block (Stripe rates, minimum margin) come from costs_data
    when given, otherwise from shop.json itself. A SKU lacking retail_price or any
    required cost is not evaluated. A SKU gets a PASS/FAIL verdict only when a
    minimum margin is given.
    """
    report = EconomicsReport(costs_source=costs_source)
    skus_map = shop_data.get("skus") or {}
    if not isinstance(skus_map, dict) or not skus_map:
        report.errors.append("shop.json defines no SKUs")
        return report

    # The economics block is read from wherever the costs are.
    econ_cfg = (shop_data if costs_data is None else costs_data).get("economics") or {}
    cost_skus: dict[str, Any] = {}
    if costs_data is not None:
        cost_skus = costs_data.get("skus") or {}
        for sku in cost_skus:
            if sku not in skus_map:
                report.notes.append(f"{costs_source} lists SKU {sku!r}, which shop.json does not define")

    stripe_pct = _number(econ_cfg, "stripe_pct", "stripePct")
    stripe_fixed = _number(econ_cfg, "stripe_fixed", "stripeFixed")
    stripe_pct = DEFAULT_STRIPE_PCT if stripe_pct is None else stripe_pct
    stripe_fixed = DEFAULT_STRIPE_FIXED if stripe_fixed is None else stripe_fixed
    default_min = (
        min_margin_pct_override
        if min_margin_pct_override is not None
        else _number(econ_cfg, "min_margin_pct", "minMarginPct")
    )

    cost_keys = {key for _, keys in REQUIRED_COSTS for key in keys}
    if costs_data is None and not any(
        isinstance(item, dict) and (isinstance(item.get("costs"), dict) or cost_keys & set(item))
        for item in skus_map.values()
    ):
        report.costs_source = NO_COSTS

    for sku, item in skus_map.items():
        if not isinstance(item, dict):
            report.not_evaluated.append(NotEvaluated(sku=str(sku), missing=["SKU is not a JSON object"]))
            continue

        if costs_data is not None:
            settings = cost_skus.get(sku) if isinstance(cost_skus.get(sku), dict) else {}
        else:
            settings = item
        costs = settings.get("costs") if isinstance(settings.get("costs"), dict) else settings

        wanted: list[tuple[dict[str, Any], str, tuple[str, ...], bool]] = [
            (item, "retail_price", ("retail_price", "retailPrice"), True),
            *((costs, name, keys, True) for name, keys in REQUIRED_COSTS),
            (item, "customer_ship", ("customer_ship", "customerShip"), False),
            (costs, "other_cost", ("other_cost", "otherCost"), False),
            (costs, "stripe_fee", ("stripe_fee", "stripeFee"), False),
            (settings, "min_margin_pct", ("min_margin_pct", "minMarginPct"), False),
        ]
        missing: list[str] = []
        found: dict[str, float] = {}
        for source, name, keys, required in wanted:
            try:
                value = _number(source, *keys)
            except ValueError as exc:
                missing.append(str(exc))
                continue
            if value is not None:
                found[name] = value
            elif required:
                missing.append(name)
        if missing:
            report.not_evaluated.append(NotEvaluated(sku=str(sku), missing=missing))
            continue

        retail_price = found["retail_price"]
        customer_ship = found.get("customer_ship", 0.0)
        other_cost = found.get("other_cost", 0.0)
        gross_revenue = round(retail_price + customer_ship, 2)
        stripe_fee = round(found.get("stripe_fee", gross_revenue * stripe_pct + stripe_fixed), 2)
        total_cost = round(sum(found[name] for name, _ in REQUIRED_COSTS) + other_cost + stripe_fee, 2)
        gross_profit = round(gross_revenue - total_cost, 2)
        net_margin_pct = round((gross_profit / gross_revenue) * 100.0, 2) if gross_revenue > 0 else -100.0

        sku_min = min_margin_pct_override if min_margin_pct_override is not None else found.get("min_margin_pct", default_min)

        status, reason = NO_VERDICT, ""
        if sku_min is not None:
            status = PASS
            if gross_profit < 0:
                status, reason = FAIL, f"negative profit (${gross_profit:.2f})"
            elif net_margin_pct < sku_min:
                status, reason = FAIL, f"margin {net_margin_pct:.2f}% < min {sku_min:.2f}%"
        if status == FAIL:
            report.errors.append(f"SKU {sku}: {reason}")

        report.skus.append(
            SkuEconomics(
                sku=str(sku),
                retail_price=round(retail_price, 2),
                customer_ship=round(customer_ship, 2),
                gross_revenue=gross_revenue,
                print_cost=round(found["print_cost"], 2),
                inbound_ship=round(found["inbound_ship"], 2),
                packaging=round(found["packaging"], 2),
                outbound_ship=round(found["outbound_ship"], 2),
                other_cost=round(other_cost, 2),
                stripe_fee=stripe_fee,
                total_cost=total_cost,
                gross_profit=gross_profit,
                net_margin_pct=net_margin_pct,
                min_margin_pct=None if sku_min is None else round(sku_min, 2),
                status=status,
                reason=reason,
            )
        )

    return report


def format_economics_table(report: EconomicsReport) -> str:
    """Render an aligned unit-economics table with gross profit and margin %."""
    header = (
        f"{'SKU':20} {'REV':>7} {'PRINT':>7} {'INBD':>6} {'PACK':>6} "
        f"{'OUTBD':>7} {'STRIPE':>7} {'COST':>7} {'PROFIT':>8} {'MARGIN':>7} {'STATUS':>10}"
    )
    lines = [header, "-" * len(header)]
    for s in report.skus:
        lines.append(
            f"{s.sku:20} "
            f"${s.gross_revenue:6.2f} "
            f"${s.print_cost:6.2f} "
            f"${s.inbound_ship:5.2f} "
            f"${s.packaging:5.2f} "
            f"${s.outbound_ship:6.2f} "
            f"${s.stripe_fee:6.2f} "
            f"${s.total_cost:6.2f} "
            f"${s.gross_profit:7.2f} "
            f"{s.net_margin_pct:6.1f}% "
            f"{s.status:>10}"
        )
    for n in report.not_evaluated:
        lines.append(f"{n.sku:20} NOT EVALUATED - missing: {', '.join(n.missing)}")
    lines.append(f"Costs: {report.costs_source}")
    if report.skus and not report.has_minimum:
        lines.append("Minimum margin: none given; margins carry no pass/fail verdict")
    for err in report.errors:
        lines.append(f"ERROR: {err}")
    for note in report.notes:
        lines.append(f"WARN:  {note}")
    return "\n".join(lines)
