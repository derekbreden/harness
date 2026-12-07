"""Deterministic compiler from shop.json + shop_runtime.js into static docs/shop.js."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass, field
from typing import Any

MODULE_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_RUNTIME_PATH = os.path.join(MODULE_ROOT, "runtime", "shop_runtime.js")

HEADER = (
    "// Generated from shop.json by craft-shop sync. Do not edit by hand.\n"
    "// Edit shop.json and re-run `craft-shop sync shop.json` to flip stock or links.\n"
)
STAMP_PREFIX = "// craft-shop-stamp: "
STAMP_RE = re.compile(r"^// craft-shop-stamp: ([0-9a-f]{16})\s*$")
PAYMENT_LINK_RE = re.compile(r"https://buy\.stripe\.com/[A-Za-z0-9_]+(?:\?[^\s#]*)?")

IN_SYNC = "in-sync"
OUT_OF_DATE = "out-of-date"
HAND_EDITED = "hand-edited"

_RUNTIME_KEY_MAP: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ctaClass", ("ctaClass", "cta_class")),
    ("statusPill", ("statusPill", "status_pill")),
    ("statusCopy", ("statusCopy", "status_copy")),
    ("statusNote", ("statusNote", "status_note")),
    ("footnoteLead", ("footnoteLead", "footnote_lead")),
    ("luluLead", ("luluLead", "lulu_lead")),
)

_MISSING = object()


class ShopConfigError(ValueError):
    """shop.json holds a value that must not reach the storefront."""


@dataclass
class SyncResult:
    shop_json: str
    output_js: str
    in_sync: bool
    wrote: bool
    bytes_written: int
    state: str = IN_SYNC
    differences: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def read_json(path: str | os.PathLike[str]) -> Any:
    """json.load that names the file in its error."""
    with open(path, "r", encoding="utf-8") as fh:
        try:
            return json.load(fh)
        except ValueError as exc:
            raise ValueError(f"{path}: {exc}") from exc


def load_shop_json(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Load and validate basic structure of a shop.json catalog file."""
    data = read_json(path)
    if not isinstance(data, dict) or not isinstance(data.get("skus"), dict):
        raise ValueError(f"{path}: expected JSON object with a 'skus' mapping")
    return data


def _pick(mapping: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return default


def _stock_flag(sku: str, item: dict[str, Any]) -> tuple[bool, str | None]:
    """Return (in stock, problem). Absent means out of stock; only JSON true/false are accepted."""
    values = [item[key] for key in ("in_stock", "inStock") if key in item]
    for value in values:
        if not isinstance(value, bool):
            return False, (
                f"SKU {sku!r}: in_stock must be the JSON boolean true or false, "
                f"not {json.dumps(value, ensure_ascii=False)}"
            )
    if len(set(values)) > 1:
        return False, f"SKU {sku!r}: in_stock and inStock disagree"
    return (values[0] if values else False), None


def is_payment_link(link: Any) -> bool:
    """True for https://buy.stripe.com/<id>, with an optional query string."""
    return isinstance(link, str) and PAYMENT_LINK_RE.fullmatch(link) is not None


def catalog_problems(shop_data: dict[str, Any]) -> list[str]:
    """Name every SKU whose stock flag or payment link must not be compiled."""
    problems: list[str] = []
    for sku, item in (shop_data.get("skus") or {}).items():
        if not isinstance(item, dict):
            problems.append(f"SKU {sku!r} must be a JSON object")
            continue
        in_stock, problem = _stock_flag(sku, item)
        if problem:
            problems.append(problem)
        link = _pick(item, "paymentLink", "payment_link", default="")
        if in_stock and not is_payment_link(link):
            problems.append(
                f"SKU {sku!r} is in stock but its payment link is not "
                f"https://buy.stripe.com/<id>: {json.dumps(link, ensure_ascii=False)}"
            )
    return problems


def build_public_catalog(shop_data: dict[str, Any], *, strict: bool = True) -> dict[str, dict[str, Any]]:
    """Extract only public client-facing SKU fields, omitting internal costs and margins.

    strict raises ShopConfigError on any catalog_problems; otherwise a SKU with an
    invalid stock flag is treated as out of stock so an audit can keep going.
    """
    if strict:
        problems = catalog_problems(shop_data)
        if problems:
            raise ShopConfigError("; ".join(problems))
    public: dict[str, dict[str, Any]] = {}
    for sku, item in (shop_data.get("skus") or {}).items():
        if not isinstance(item, dict):
            continue
        in_stock, problem = _stock_flag(sku, item)
        entry: dict[str, Any] = {
            "inStock": in_stock and problem is None,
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


def body_stamp(body: str) -> str:
    """Hash of a shop.js body, ignoring line-ending and trailing-whitespace changes."""
    lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    normalized = "\n".join(line.rstrip() for line in lines).strip("\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def split_stamp(js_text: str) -> tuple[str | None, str]:
    """Return (stamp in the leading // comment block or None, everything after that block)."""
    lines = js_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    stamp: str | None = None
    idx = 0
    while idx < len(lines) and lines[idx].startswith("//"):
        match = STAMP_RE.match(lines[idx])
        if match:
            stamp = match.group(1)
        idx += 1
    return stamp, "\n".join(lines[idx:])


def render_shop_js(
    shop_data: dict[str, Any],
    *,
    runtime_js: str | None = None,
) -> str:
    """Deterministically compile shop.json + shop_runtime.js into a single stamped shop.js."""
    catalog = build_public_catalog(shop_data)
    config = build_public_config(shop_data)
    rt = runtime_js.strip() + "\n" if runtime_js is not None else load_runtime_js()

    config_block = f"const SHOP_CONFIG = {json.dumps(config, indent=2, ensure_ascii=False)};\n\n"
    catalog_block = f"const SHOP_CATALOG = {json.dumps(catalog, indent=2, ensure_ascii=False)};\n\n"
    body = config_block + catalog_block + rt
    return f"{HEADER}{STAMP_PREFIX}{body_stamp(body)}\n{body}"


def _strip_js_comments(text: str) -> str:
    """Remove // and /* */ comments outside string literals."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str: str | None = None
    while i < n:
        ch = text[i]
        if in_str is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_str = ch
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _extract_braced_object(text: str, start_brace: int) -> str:
    depth = 0
    in_str: str | None = None
    i = start_brace
    n = len(text)
    while i < n:
        ch = text[i]
        if in_str is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_str:
                in_str = None
        else:
            if ch in ('"', "'"):
                in_str = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start_brace : i + 1]
        i += 1
    raise ValueError("Unterminated JS object literal in shop.js")


def parse_shop_js_object(js_text: str, name: str) -> dict[str, Any]:
    """Parse `const <name> = { ... };` from a shop.js file, generated or hand-written."""
    clean = _strip_js_comments(js_text)
    match = re.search(rf"\b(?:const|let|var)\s+{re.escape(name)}\s*=\s*\{{", clean)
    if not match:
        raise ValueError(f"Could not locate {name} object in shop.js")
    literal = _extract_braced_object(clean, match.end() - 1)
    try:
        parsed = json.loads(literal)
    except ValueError:
        # Hand-written JS: quote bare identifier keys and drop trailing commas.
        relaxed = re.sub(r'([{\[,]\s*)([A-Za-z_$][A-Za-z0-9_$]*)\s*:', r'\1"\2":', literal)
        relaxed = re.sub(r",(\s*[}\]])", r"\1", relaxed)
        parsed = json.loads(relaxed)
    if not isinstance(parsed, dict):
        raise ValueError(f"{name} did not parse to an object")
    return parsed


def parse_shop_js_catalog(js_text: str) -> dict[str, dict[str, Any]]:
    """Parse `const SHOP_CATALOG = { ... };` from a static docs/shop.js file."""
    return parse_shop_js_object(js_text, "SHOP_CATALOG")


def _shown(mapping: dict[str, Any], key: str) -> str:
    value = mapping.get(key, _MISSING)
    return "nothing" if value is _MISSING else json.dumps(value, ensure_ascii=False)


def _ordered_keys(first: dict[str, Any], second: dict[str, Any]) -> list[str]:
    return list(first) + [key for key in second if key not in first]


def catalog_differences(existing: dict[str, Any], expected: dict[str, Any]) -> list[str]:
    """Describe each SHOP_CATALOG value where an existing shop.js departs from shop.json."""
    diffs: list[str] = []
    for sku in _ordered_keys(expected, existing):
        if sku not in existing:
            diffs.append(f"{sku}: in shop.json, missing from shop.js")
            continue
        if sku not in expected:
            diffs.append(f"{sku}: in shop.js, missing from shop.json")
            continue
        have, want = existing[sku], expected[sku]
        if not isinstance(have, dict):
            diffs.append(f"{sku}: shop.js has {json.dumps(have, ensure_ascii=False)}")
            continue
        for key in _ordered_keys(want, have):
            if have.get(key, _MISSING) != want.get(key, _MISSING):
                diffs.append(f"{sku}.{key}: shop.js has {_shown(have, key)}, shop.json gives {_shown(want, key)}")
    return diffs


def config_differences(existing: dict[str, Any], expected: dict[str, Any]) -> list[str]:
    """Describe each SHOP_CONFIG value where an existing shop.js departs from shop.json."""
    return [
        f"SHOP_CONFIG.{key}: shop.js has {_shown(existing, key)}, shop.json gives {_shown(expected, key)}"
        for key in _ordered_keys(expected, existing)
        if existing.get(key, _MISSING) != expected.get(key, _MISSING)
    ]


def classify_existing(existing_js: str, expected_js: str, shop_data: dict[str, Any]) -> tuple[str, list[str]]:
    """Decide whether a shop.js that differs from the expected output is stale or hand-edited.

    A stamped file is hand-edited when its body no longer matches its stamp. An
    unstamped file is hand-edited when its SHOP_CATALOG values differ from what
    shop.json produces, or cannot be read. A body identical to the expected one
    is never a hand edit, whatever its stamp says.
    """
    catalog = build_public_catalog(shop_data)
    stamp, body = split_stamp(existing_js)
    if body_stamp(body) == body_stamp(split_stamp(expected_js)[1]):
        return OUT_OF_DATE, []

    if stamp is not None:
        if stamp == body_stamp(body):
            return OUT_OF_DATE, []
        diffs: list[str] = []
        try:
            diffs.extend(catalog_differences(parse_shop_js_object(existing_js, "SHOP_CATALOG"), catalog))
        except ValueError as exc:
            diffs.append(f"SHOP_CATALOG could not be read ({exc})")
        try:
            existing_config = parse_shop_js_object(existing_js, "SHOP_CONFIG")
            diffs.extend(config_differences(existing_config, build_public_config(shop_data)))
        except ValueError as exc:
            diffs.append(f"SHOP_CONFIG could not be read ({exc})")
        return HAND_EDITED, diffs or ["no SHOP_CATALOG or SHOP_CONFIG value differs; the edit is elsewhere in the file"]

    try:
        diffs = catalog_differences(parse_shop_js_object(existing_js, "SHOP_CATALOG"), catalog)
    except ValueError as exc:
        return HAND_EDITED, [f"SHOP_CATALOG could not be read ({exc})"]
    return (HAND_EDITED, diffs) if diffs else (OUT_OF_DATE, [])


def output_state(existing_js: str | None, shop_data: dict[str, Any]) -> tuple[str, list[str], str]:
    """Return (state, differences, expected text) for the current contents of docs/shop.js."""
    expected = render_shop_js(shop_data)
    if existing_js is None:
        return OUT_OF_DATE, [], expected
    if existing_js == expected:
        return IN_SYNC, [], expected
    state, differences = classify_existing(existing_js, expected, shop_data)
    return state, differences, expected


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
    force: bool = False,
) -> SyncResult:
    """Compile shop.json to docs/shop.js, or report its state with check.

    A hand-edited docs/shop.js is left untouched unless force is set; the result
    then carries state "hand-edited" and the differing values.
    """
    src_path = os.path.abspath(os.fspath(shop_json_path))
    shop_data = load_shop_json(src_path)
    out_path = resolve_output_path(src_path, shop_data, output_path)

    existing: str | None = None
    if os.path.exists(out_path):
        with open(out_path, "r", encoding="utf-8", newline="") as fh:
            existing = fh.read()

    state, differences, expected = output_state(existing, shop_data)

    if check or state == IN_SYNC or (state == HAND_EDITED and not force):
        return SyncResult(
            shop_json=src_path,
            output_js=out_path,
            in_sync=state == IN_SYNC,
            wrote=False,
            bytes_written=0,
            state=state,
            differences=differences,
        )

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="") as fh:
        fh.write(expected)
    return SyncResult(
        shop_json=src_path,
        output_js=out_path,
        in_sync=True,
        wrote=True,
        bytes_written=len(expected.encode("utf-8")),
        state=IN_SYNC,
        differences=differences,
    )
