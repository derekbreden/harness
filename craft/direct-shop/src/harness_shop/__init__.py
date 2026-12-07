"""Static Stripe Payment Link shop compiler, landed unit economics, and site audit library."""

from .audit import AuditReport, audit_shop
from .economics import (
    EconomicsReport,
    SkuEconomics,
    evaluate_economics,
    evaluate_shop_economics,
    load_costs,
)
from .sync import (
    ShopConfigError,
    SyncResult,
    load_shop_json,
    parse_shop_js_catalog,
    render_shop_js,
    sync_shop,
)

__all__ = [
    "AuditReport",
    "EconomicsReport",
    "ShopConfigError",
    "SkuEconomics",
    "SyncResult",
    "audit_shop",
    "evaluate_economics",
    "evaluate_shop_economics",
    "load_costs",
    "load_shop_json",
    "parse_shop_js_catalog",
    "render_shop_js",
    "sync_shop",
]
