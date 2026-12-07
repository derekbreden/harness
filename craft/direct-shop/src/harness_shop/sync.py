"""Deterministic compiler from shop.json + shop_runtime.js into static docs/shop.js."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from typing import Any

MODULE_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_RUNTIME_PATH = os.path.join(MODULE_ROOT, "runtime", "shop_runtime.js")

_RUNTIME_KEY_MAP: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ctaClass", ("ctaClass", "cta_class")),
    ("statusPill", ("statusPill", "status_pill")),
    ("statusCopy", ("statusCopy", "status_copy")),
    ("statusNote", ("statusNote", "status_note")),
    ("footnoteLead", ("footnoteLead", "footnote_lead")),
    ("luluLead", ("luluLead", "lulu_lead")),
)


@dataclass
class SyncResult:
    shop_json: str
    output_js: str
    in_sync: bool
    wrote: bool
    bytes_written: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_shop_json(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Load and validate basic structure of a shop.json catalog file."""
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not isinstance(data.get("skus"), dict):
        raise ValueError(f"{path}: expected JSON object with a 'skus' mapping")
    return data


def _pick(mapping: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return default


def build_public_catalog(shop_data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Extract only public client-facing SKU fields, omitting internal costs and margins."""
    public: dict[str, dict[str, Any]] = {}
    for sku, item in (shop_data.get("skus") or {}).items():
        if not isinstance(item, dict):
            raise ValueError(f"SKU {sku!r} must be a JSON object")
        entry: dict[str, Any] = {
            "inStock": bool(_pick(item, "inStock", "in_stock", default=False)),
            "paymentLink": str(_pick(item, "paymentLink", "payment_link", default="")),
            "cta": str(_pick(item, "cta", default="")),
        }
        for js_key, aliases in (
            ("ctaClass", ("ctaClass", "cta_class")),
            ("statusPill", ("statusPill", "status_pill")),
            ("statusNote", ("statusNote", "status_note")),
            ("luluLead", ("luluLead", "lulu_lead")),
        ):
            val = _pick(item, *aliases)
            if val:
                entry[js_key] = str(val)
        public[str(sku)] = entry
    return public


def build_public_config(shop_data: dict[str, Any]) -> dict[str, str]:
    """Extract public browser runtime configuration keys from shop.json."""
    raw = shop_data.get("runtime") or {}
    cfg: dict[str, str] = {}
    for js_key, aliases in _RUNTIME_KEY_MAP:
        val = _pick(raw, *aliases)
        if val:
            cfg[js_key] = str(val)
    return cfg


def load_runtime_js(runtime_path: str | os.PathLike[str] = DEFAULT_RUNTIME_PATH) -> str:
    """Read the static zero-dependency shop_runtime.js source."""
    with open(runtime_path, "r", encoding="utf-8") as fh:
        return fh.read().strip() + "\n"


def render_shop_js(
    shop_data: dict[str, Any],
    *,
    runtime_js: str | None = None,
) -> str:
    """Deterministically compile shop.json + shop_runtime.js into a single static shop.js."""
    catalog = build_public_catalog(shop_data)
    config = build_public_config(shop_data)
    rt = runtime_js.strip() + "\n" if runtime_js is not None else load_runtime_js()

    header = (
        "// Generated from shop.json by craft-shop sync. Do not edit by hand.\n"
        "// Edit shop.json and re-run `craft-shop sync shop.json` to flip stock or links.\n"
    )
    config_block = f"const SHOP_CONFIG = {json.dumps(config, indent=2, ensure_ascii=False)};\n\n"
    catalog_block = f"const SHOP_CATALOG = {json.dumps(catalog, indent=2, ensure_ascii=False)};\n\n"
    return header + config_block + catalog_block + rt


def resolve_output_path(
    shop_json_path: str | os.PathLike[str],
    shop_data: dict[str, Any],
    output_path: str | os.PathLike[str] | None = None,
) -> str:
    """Resolve the target docs/shop.js path relative to shop.json."""
    if output_path is not None:
        return os.path.abspath(os.fspath(output_path))
    rel = str(shop_data.get("output") or os.path.join("docs", "shop.js"))
    base = os.path.dirname(os.path.abspath(os.fspath(shop_json_path)))
    return os.path.abspath(os.path.join(base, rel))


def sync_shop(
    shop_json_path: str | os.PathLike[str],
    *,
    output_path: str | os.PathLike[str] | None = None,
    check: bool = False,
) -> SyncResult:
    """Compile shop.json to docs/shop.js, or verify it is already up to date with --check."""
    src_path = os.path.abspath(os.fspath(shop_json_path))
    shop_data = load_shop_json(src_path)
    out_path = resolve_output_path(src_path, shop_data, output_path)
    expected = render_shop_js(shop_data)

    existing = ""
    if os.path.exists(out_path):
        with open(out_path, "r", encoding="utf-8") as fh:
            existing = fh.read()

    in_sync = os.path.exists(out_path) and existing == expected
    if check:
        return SyncResult(
            shop_json=src_path,
            output_js=out_path,
            in_sync=in_sync,
            wrote=False,
            bytes_written=0,
        )

    if not in_sync:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write(expected)
        return SyncResult(
            shop_json=src_path,
            output_js=out_path,
            in_sync=True,
            wrote=True,
            bytes_written=len(expected.encode("utf-8")),
        )

    return SyncResult(
        shop_json=src_path,
        output_js=out_path,
        in_sync=True,
        wrote=False,
        bytes_written=0,
    )
