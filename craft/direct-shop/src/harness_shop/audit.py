"""Static direct-shop audit: SKU parity, HTML price parity, PDF link existence, economics, and live Stripe checks."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser
from typing import Any

from .economics import EconomicsReport, evaluate_economics
from .sync import build_public_catalog, load_shop_json, render_shop_js

UrlChecker = Callable[[str], tuple[bool, int | None, str]]

PRICE_RE = re.compile(r"\$\s*(\d+(?:\.\d{1,2})?)")


@dataclass
class HtmlSkuCard:
    html_file: str
    sku: str
    prices: list[float] = field(default_factory=list)
    ship_prices: list[float] = field(default_factory=list)
    has_cta: bool = False
    has_status_pill: bool = False


@dataclass
class LiveLinkResult:
    sku: str
    url: str
    ok: bool
    status_code: int | None
    detail: str


@dataclass
class AuditReport:
    target: str
    docs_dir: str
    shop_json: str | None
    shop_js: str | None
    html_files: list[str] = field(default_factory=list)
    catalog_skus: list[str] = field(default_factory=list)
    html_skus: list[str] = field(default_factory=list)
    checked_pdfs: list[str] = field(default_factory=list)
    live_links: list[LiveLinkResult] = field(default_factory=list)
    economics: dict[str, Any] | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["ok"] = self.ok
        return data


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


def parse_shop_js_catalog(js_text: str) -> dict[str, dict[str, Any]]:
    """Parse `const SHOP_CATALOG = { ... };` from a static docs/shop.js file."""
    clean = _strip_js_comments(js_text)
    match = re.search(r"\b(?:const|let|var)\s+SHOP_CATALOG\s*=\s*\{", clean)
    if not match:
        raise ValueError("Could not locate SHOP_CATALOG object in shop.js")
    brace_idx = match.end() - 1
    obj_literal = _extract_braced_object(clean, brace_idx)
    # Quote unquoted identifier keys and strip trailing commas for strict JSON parsing.
    json_like = re.sub(r'([{\[,]\s*)([A-Za-z_$][A-Za-z0-9_$]*)\s*:', r'\1"\2":', obj_literal)
    json_like = re.sub(r",(\s*[}\]])", r"\1", json_like)
    parsed = json.loads(json_like)
    if not isinstance(parsed, dict):
        raise ValueError("SHOP_CATALOG did not parse to an object")
    return parsed


class _ShopHtmlParser(HTMLParser):
    VOID_TAGS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"})

    def __init__(self, html_file: str) -> None:
        super().__init__(convert_charrefs=True)
        self.html_file = html_file
        self.cards: list[HtmlSkuCard] = []
        self.download_links: list[str] = []
        self._stack: list[tuple[str, dict[str, str]]] = []
        self._active_card: HtmlSkuCard | None = None
        self._card_depth: int | None = None
        self._capture_kind: str | None = None
        self._capture_depth: int | None = None
        self._capture_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k: ("" if v is None else v) for k, v in attrs}
        is_void = tag in self.VOID_TAGS
        if not is_void:
            self._stack.append((tag, attr_map))
        depth = len(self._stack)

        classes = set(attr_map.get("class", "").split())

        if tag == "a" and "href" in attr_map:
            href = attr_map["href"].strip()
            clean_href = href.split("#", 1)[0].split("?", 1)[0]
            if (
                clean_href
                and not re.match(r"^(?:https?:|mailto:|tel:|data:|javascript:)", clean_href, re.IGNORECASE)
                and (
                    clean_href.lower().endswith(".pdf")
                    or "download" in attr_map
                    or clean_href.startswith("downloads/")
                )
            ):
                self.download_links.append(clean_href)

        if "data-sku" in attr_map and self._active_card is None:
            self._active_card = HtmlSkuCard(html_file=self.html_file, sku=attr_map["data-sku"].strip())
            self._card_depth = depth
            self.cards.append(self._active_card)

        if self._active_card is not None:
            if "data-buy-cta" in attr_map:
                self._active_card.has_cta = True
            if "buy-status-pill" in classes:
                self._active_card.has_status_pill = True
            if self._capture_kind is None and not is_void:
                if "buy-price" in classes:
                    self._capture_kind = "price"
                    self._capture_depth = depth
                    self._capture_buf = []
                elif "buy-ship" in classes:
                    self._capture_kind = "ship"
                    self._capture_depth = depth
                    self._capture_buf = []

    def handle_data(self, data: str) -> None:
        if self._capture_kind is not None:
            self._capture_buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in self.VOID_TAGS:
            return
        depth = len(self._stack)
        if self._capture_kind is not None and self._capture_depth == depth and self._active_card is not None:
            text = "".join(self._capture_buf).strip()
            found = [float(m.group(1)) for m in PRICE_RE.finditer(text)]
            if self._capture_kind == "price":
                self._active_card.prices.extend(found)
            elif self._capture_kind == "ship":
                self._active_card.ship_prices.extend(found)
            self._capture_kind = None
            self._capture_depth = None
            self._capture_buf = []

        if self._active_card is not None and self._card_depth == depth:
            self._active_card = None
            self._card_depth = None

        if self._stack:
            self._stack.pop()


def _parse_html_file(path: str) -> tuple[list[HtmlSkuCard], list[str]]:
    with open(path, "r", encoding="utf-8") as fh:
        content = fh.read()
    parser = _ShopHtmlParser(os.path.basename(path))
    parser.feed(content)
    return parser.cards, parser.download_links


def check_live_stripe_url(url: str, *, timeout: float = 10.0) -> tuple[bool, int | None, str]:
    """Verify a Stripe Payment Link responds with HTTP 2xx."""
    headers = {"User-Agent": "harness-craft-shop-audit/1.0"}
    for method in ("HEAD", "GET"):
        req = urllib.request.Request(url, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                code = resp.getcode()
                if 200 <= code < 300:
                    return True, code, "ok"
                return False, code, f"unexpected status {code}"
        except urllib.error.HTTPError as exc:
            if method == "HEAD" and exc.code in (403, 405):
                continue
            return False, exc.code, f"HTTP {exc.code}: {exc.reason}"
        except Exception as exc:
            return False, None, str(exc)
    return False, None, "unreachable"


def _resolve_paths(
    target_path: str | os.PathLike[str],
    shop_json_path: str | os.PathLike[str] | None,
) -> tuple[str, str | None, str | None]:
    target = os.path.abspath(os.fspath(target_path))
    if not os.path.isdir(target):
        raise FileNotFoundError(f"Directory not found: {target}")

    if os.path.isdir(os.path.join(target, "docs")):
        repo_dir = target
        docs_dir = os.path.join(target, "docs")
    else:
        docs_dir = target
        repo_dir = os.path.dirname(target)

    resolved_json: str | None = None
    if shop_json_path is not None:
        resolved_json = os.path.abspath(os.fspath(shop_json_path))
    else:
        for candidate in (os.path.join(target, "shop.json"), os.path.join(repo_dir, "shop.json")):
            if os.path.isfile(candidate):
                resolved_json = candidate
                break

    shop_js = os.path.join(docs_dir, "shop.js")
    resolved_js = shop_js if os.path.isfile(shop_js) else None
    return docs_dir, resolved_json, resolved_js


def audit_shop(
    target_path: str | os.PathLike[str],
    *,
    shop_json_path: str | os.PathLike[str] | None = None,
    live: bool = False,
    url_checker: UrlChecker | None = None,
) -> AuditReport:
    """Audit HTML SKU cards, prices, download links, shop.js sync, economics, and optional live Stripe URLs."""
    target = os.path.abspath(os.fspath(target_path))
    docs_dir, resolved_json, resolved_js = _resolve_paths(target, shop_json_path)
    report = AuditReport(
        target=target,
        docs_dir=docs_dir,
        shop_json=resolved_json,
        shop_js=resolved_js,
    )

    shop_data: dict[str, Any] | None = None
    catalog: dict[str, dict[str, Any]] = {}

    if resolved_json is not None:
        try:
            shop_data = load_shop_json(resolved_json)
            catalog = build_public_catalog(shop_data)
        except Exception as exc:
            report.errors.append(f"Invalid shop.json ({resolved_json}): {exc}")

        if shop_data is not None and resolved_js is not None:
            expected_js = render_shop_js(shop_data)
            with open(resolved_js, "r", encoding="utf-8") as fh:
                actual_js = fh.read()
            if actual_js != expected_js:
                report.errors.append(
                    f"{os.path.basename(resolved_js)} is out of sync with shop.json (run `craft-shop sync`)"
                )
        elif shop_data is not None and resolved_js is None:
            report.errors.append(f"Missing compiled docs/shop.js in {docs_dir} (run `craft-shop sync`)")
    elif resolved_js is not None:
        try:
            with open(resolved_js, "r", encoding="utf-8") as fh:
                catalog = parse_shop_js_catalog(fh.read())
        except Exception as exc:
            report.errors.append(f"Failed to parse {resolved_js}: {exc}")
    else:
        report.errors.append(f"Neither shop.json nor {os.path.join(docs_dir, 'shop.js')} found")

    report.catalog_skus = list(catalog.keys())

    # Parse all top-level HTML files in docs/.
    html_files = sorted(f for f in os.listdir(docs_dir) if f.lower().endswith(".html"))
    report.html_files = html_files
    if not html_files:
        report.errors.append(f"No HTML files found in {docs_dir}")

    all_cards: list[HtmlSkuCard] = []
    seen_downloads: set[str] = set()
    for fname in html_files:
        fpath = os.path.join(docs_dir, fname)
        cards, downloads = _parse_html_file(fpath)
        all_cards.extend(cards)
        for rel_href in downloads:
            seen_downloads.add(rel_href)
            resolved_file = os.path.normpath(os.path.join(docs_dir, rel_href))
            if not os.path.isfile(resolved_file):
                report.errors.append(f"{fname}: broken download link -> {rel_href}")
            elif os.path.getsize(resolved_file) == 0:
                report.errors.append(f"{fname}: empty download file -> {rel_href}")

    report.checked_pdfs = sorted(seen_downloads)
    html_sku_set = {c.sku for c in all_cards}
    report.html_skus = sorted(html_sku_set)

    # Verify bidirectional SKU parity between HTML and catalog.
    for card in all_cards:
        if card.sku not in catalog:
            report.errors.append(f"{card.html_file}: data-sku={card.sku!r} missing from shop catalog")
            continue
        if not card.has_cta:
            report.errors.append(f"{card.html_file}: data-sku={card.sku!r} missing [data-buy-cta] element")
        if not card.has_status_pill:
            report.warnings.append(f"{card.html_file}: data-sku={card.sku!r} missing .buy-status-pill element")

        item = catalog[card.sku]
        cta_prices = [float(m.group(1)) for m in PRICE_RE.finditer(str(item.get("cta", "")))]
        if card.prices and cta_prices and abs(card.prices[0] - cta_prices[0]) > 0.005:
            report.errors.append(
                f"{card.html_file}: SKU {card.sku!r} HTML price ${card.prices[0]:g} != CTA price ${cta_prices[0]:g}"
            )
        if shop_data is not None:
            raw_sku = (shop_data.get("skus") or {}).get(card.sku, {})
            retail = raw_sku.get("retail_price", raw_sku.get("retailPrice"))
            if retail is not None and card.prices and abs(card.prices[0] - float(retail)) > 0.005:
                report.errors.append(
                    f"{card.html_file}: SKU {card.sku!r} HTML price ${card.prices[0]:g} != shop.json retail_price ${float(retail):g}"
                )
            if retail is not None and cta_prices and abs(cta_prices[0] - float(retail)) > 0.005:
                report.errors.append(
                    f"SKU {card.sku!r} CTA price ${cta_prices[0]:g} != shop.json retail_price ${float(retail):g}"
                )
            ship = raw_sku.get("customer_ship", raw_sku.get("customerShip"))
            if ship is not None and card.ship_prices and abs(card.ship_prices[0] - float(ship)) > 0.005:
                report.errors.append(
                    f"{card.html_file}: SKU {card.sku!r} HTML shipping ${card.ship_prices[0]:g} != shop.json customer_ship ${float(ship):g}"
                )

    for sku, item in catalog.items():
        if sku not in html_sku_set:
            report.errors.append(f"Catalog SKU {sku!r} has no matching [data-sku] card in docs/*.html")
        link = str(item.get("paymentLink") or "").strip()
        if item.get("inStock") and not link.startswith("https://"):
            report.errors.append(f"SKU {sku!r} is marked inStock=true without an https:// paymentLink")
        if link and not link.startswith("https://buy.stripe.com/"):
            report.warnings.append(f"SKU {sku!r} paymentLink is not a standard https://buy.stripe.com/ URL")

    # Unit economics gate when shop.json is present.
    if shop_data is not None:
        econ_report: EconomicsReport = evaluate_economics(shop_data)
        report.economics = econ_report.to_dict()
        for err in econ_report.errors:
            report.errors.append(f"Economics: {err}")

    # Optional live Stripe Payment Link verification.
    if live:
        checker = url_checker or check_live_stripe_url
        for sku, item in catalog.items():
            link = str(item.get("paymentLink") or "").strip()
            if not link.startswith("https://buy.stripe.com/"):
                continue
            ok, code, detail = checker(link)
            report.live_links.append(
                LiveLinkResult(sku=sku, url=link, ok=ok, status_code=code, detail=detail)
            )
            if not ok:
                report.errors.append(f"Live Stripe link failed for SKU {sku!r} ({link}): {detail}")

    return report


def format_audit_summary(report: AuditReport) -> str:
    """Format a compact human-readable audit report."""
    status = "PASS" if report.ok else "FAIL"
    lines = [
        f"[{status}] direct-shop audit: {report.docs_dir}",
        f"  HTML files: {', '.join(report.html_files) or 'none'}",
        f"  SKUs: catalog={report.catalog_skus}  |  html={report.html_skus}",
        f"  Verified download links: {len(report.checked_pdfs)}",
    ]
    if report.economics is not None:
        econ_status = "PASS" if report.economics.get("ok") else "FAIL"
        lines.append(f"  Unit economics: {econ_status}")
    if report.live_links:
        passed = sum(1 for item in report.live_links if item.ok)
        lines.append(f"  Live Stripe links: {passed}/{len(report.live_links)} OK")
    for err in report.errors:
        lines.append(f"  ERROR: {err}")
    for warn in report.warnings:
        lines.append(f"  WARN:  {warn}")
    return "\n".join(lines)
