"""Landed unit economics and margin gate checks for direct-sold physical books."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

DEFAULT_STRIPE_PCT = 0.029
DEFAULT_STRIPE_FIXED = 0.30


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
    min_margin_pct: float
    ok: bool
    reason: str = ""


@dataclass
class EconomicsReport:
    skus: list[SkuEconomics] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0 and all(s.ok for s in self.skus)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "skus": [asdict(s) for s in self.skus],
            "errors": list(self.errors),
        }


def _num(mapping: dict[str, Any], *keys: str, default: float = 0.0) -> float:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return float(mapping[key])
    return default


def _opt_num(mapping: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return float(mapping[key])
    return None


def evaluate_economics(
    shop_data: dict[str, Any],
    *,
    min_margin_pct_override: float | None = None,
) -> EconomicsReport:
    """Compute landed cost, Stripe fee, gross profit, and net margin % for every SKU."""
    econ_cfg = shop_data.get("economics") or {}
    stripe_pct = _num(econ_cfg, "stripe_pct", "stripePct", default=DEFAULT_STRIPE_PCT)
    stripe_fixed = _num(econ_cfg, "stripe_fixed", "stripeFixed", default=DEFAULT_STRIPE_FIXED)
    default_min_margin = (
        min_margin_pct_override
        if min_margin_pct_override is not None
        else _num(econ_cfg, "min_margin_pct", "minMarginPct", default=0.0)
    )

    skus_map = shop_data.get("skus") or {}
    if not isinstance(skus_map, dict) or not skus_map:
        return EconomicsReport(errors=["shop.json defines no SKUs"])

    rows: list[SkuEconomics] = []
    errors: list[str] = []

    for sku, item in skus_map.items():
        if not isinstance(item, dict):
            errors.append(f"SKU {sku!r} must be an object")
            continue

        retail_price = _opt_num(item, "retail_price", "retailPrice")
        if retail_price is None:
            errors.append(f"SKU {sku!r} missing retail_price")
            continue
        customer_ship = _num(item, "customer_ship", "customerShip", default=0.0)
        costs = item.get("costs") if isinstance(item.get("costs"), dict) else item

        print_cost = _num(costs, "print_cost", "printCost", default=0.0)
        inbound_ship = _num(costs, "inbound_ship", "inboundShip", default=0.0)
        packaging = _num(costs, "packaging", default=0.0)
        outbound_ship = _num(costs, "outbound_ship", "outboundShip", default=0.0)
        other_cost = _num(costs, "other_cost", "otherCost", default=0.0)

        gross_revenue = round(retail_price + customer_ship, 2)
        explicit_stripe = _opt_num(costs, "stripe_fee", "stripeFee")
        stripe_fee = (
            round(explicit_stripe, 2)
            if explicit_stripe is not None
            else round(gross_revenue * stripe_pct + stripe_fixed, 2)
        )
        total_cost = round(
            print_cost + inbound_ship + packaging + outbound_ship + other_cost + stripe_fee,
            2,
        )
        gross_profit = round(gross_revenue - total_cost, 2)
        net_margin_pct = round((gross_profit / gross_revenue) * 100.0, 2) if gross_revenue > 0 else -100.0

        sku_min_margin = (
            min_margin_pct_override
            if min_margin_pct_override is not None
            else _num(item, "min_margin_pct", "minMarginPct", default=default_min_margin)
        )

        ok = True
        reason = ""
        if gross_profit < 0:
            ok = False
            reason = f"negative profit (${gross_profit:.2f})"
        elif net_margin_pct < sku_min_margin:
            ok = False
            reason = f"margin {net_margin_pct:.2f}% < min {sku_min_margin:.2f}%"

        if not ok:
            errors.append(f"SKU {sku}: {reason}")

        rows.append(
            SkuEconomics(
                sku=sku,
                retail_price=round(retail_price, 2),
                customer_ship=round(customer_ship, 2),
                gross_revenue=gross_revenue,
                print_cost=round(print_cost, 2),
                inbound_ship=round(inbound_ship, 2),
                packaging=round(packaging, 2),
                outbound_ship=round(outbound_ship, 2),
                other_cost=round(other_cost, 2),
                stripe_fee=stripe_fee,
                total_cost=total_cost,
                gross_profit=gross_profit,
                net_margin_pct=net_margin_pct,
                min_margin_pct=round(sku_min_margin, 2),
                ok=ok,
                reason=reason,
            )
        )

    return EconomicsReport(skus=rows, errors=errors)


def format_economics_table(report: EconomicsReport) -> str:
    """Render an aligned unit-economics table with gross profit and margin %."""
    header = (
        f"{'SKU':20} {'REV':>7} {'PRINT':>7} {'INBD':>6} {'PACK':>6} "
        f"{'OUTBD':>7} {'STRIPE':>7} {'COST':>7} {'PROFIT':>8} {'MARGIN':>7} {'STATUS':>6}"
    )
    lines = [header, "-" * len(header)]
    for s in report.skus:
        status = "PASS" if s.ok else "FAIL"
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
            f"{status:>6}"
        )
    for err in report.errors:
        lines.append(f"ERROR: {err}")
    return "\n".join(lines)
