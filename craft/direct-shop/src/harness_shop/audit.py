"""Static direct-shop audit: SKU and price parity, download links, shop.js state, runtime copy, and economics."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser
from typing import Any
from urllib.parse import unquote

from .economics import COSTS_FILENAME, NO_COSTS, evaluate_shop_economics
from .sync import (
    HAND_EDITED,
    IN_SYNC,
    build_public_catalog,
    build_public_config,
    catalog_problems,
    is_payment_link,
    load_shop_json,
    output_state,
    parse_shop_js_catalog,
    parse_shop_js_object,
)

PRICE_RE = re.compile(r"\$\s*(\d+(?:\.\d{1,2})?)")
EXTERNAL_HREF_RE = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//)", re.IGNORECASE)


@dataclass
class HtmlSkuCard:
    html_file: str
    sku: str
    prices: list[float] = field(default_factory=list)
    ship_prices: list[float] = field(default_factory=list)
    has_cta: bool = False
    has_status_pill: bool = False
    has_price: bool = False
    has_ship: bool = False
    cta_class_attr: str = ""
    cta_in_stock_text: str = ""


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


_CELL = (frozenset({"td", "th"}), frozenset({"tr", "table"}))
_ROW = (frozenset({"tr"}), frozenset({"table"}))
_ROW_GROUP = (frozenset({"thead", "tbody", "tfoot"}), frozenset({"table"}))
# HTML "special" elements bound the search for an <li>, <dt> or <dd> to close.
_ITEM_SCOPE = frozenset(
    {
        "applet", "article", "aside", "blockquote", "body", "button", "caption", "center", "details", "dialog",
        "dir", "dl", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6",
        "header", "hgroup", "html", "main", "marquee", "menu", "nav", "object", "ol", "pre", "search", "section",
        "select", "summary", "table", "tbody", "td", "template", "tfoot", "th", "thead", "tr", "ul",
    }
)


class _ShopHtmlParser(HTMLParser):
    """Collect SKU cards, download links, and status-copy hooks, closing optional end tags as browsers do."""

    VOID_TAGS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"})
    # Start tags that close an open <p>.
    P_CLOSERS = frozenset(
        {
            "address", "article", "aside", "blockquote", "center", "details", "dialog", "dir", "div", "dl",
            "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header",
            "hgroup", "hr", "main", "menu", "nav", "ol", "p", "pre", "search", "section", "summary", "table", "ul",
        }
    )
    P_SCOPE = frozenset({"applet", "button", "caption", "html", "marquee", "object", "table", "td", "template", "th"})
    # Start tag -> rules applied in order; each closes the nearest open tag of its
    # first set unless a tag of its second set is met first.
    IMPLIED_END = {
        "li": ((frozenset({"li"}), _ITEM_SCOPE),),
        "dt": ((frozenset({"dt", "dd"}), _ITEM_SCOPE),),
        "dd": ((frozenset({"dt", "dd"}), _ITEM_SCOPE),),
        "td": (_CELL,),
        "th": (_CELL,),
        "tr": (_CELL, _ROW),
        "thead": (_CELL, _ROW, _ROW_GROUP),
        "tbody": (_CELL, _ROW, _ROW_GROUP),
        "tfoot": (_CELL, _ROW, _ROW_GROUP),
        "option": ((frozenset({"option"}), frozenset({"select", "datalist", "optgroup"})),),
        "optgroup": (
            (frozenset({"option"}), frozenset({"select", "optgroup"})),
            (frozenset({"optgroup"}), frozenset({"select"})),
        ),
    }

    def __init__(self, html_file: str) -> None:
        super().__init__(convert_charrefs=True)
        self.html_file = html_file
        self.cards: list[HtmlSkuCard] = []
        self.download_links: list[str] = []
        # One entry per [data-buy-status-copy]: True when it carries its own data-in-stock-text.
        self.status_copy_overrides: list[bool] = []
        self._stack: list[str] = []
        self._active_card: HtmlSkuCard | None = None
        self._card_depth: int | None = None
        self._capture_kind: str | None = None
        self._capture_depth: int | None = None
        self._capture_buf: list[str] = []

    def _finish_capture(self) -> None:
        if self._capture_kind is not None and self._active_card is not None:
            found = [float(m.group(1)) for m in PRICE_RE.finditer("".join(self._capture_buf))]
            if self._capture_kind == "price":
                self._active_card.prices.extend(found)
            else:
                self._active_card.ship_prices.extend(found)
        self._capture_kind = None
        self._capture_depth = None
        self._capture_buf = []

    def _truncate(self, new_len: int) -> None:
        """Close every open element from stack index new_len upward."""
        del self._stack[new_len:]
        if self._capture_depth is not None and self._capture_depth > new_len:
            self._finish_capture()
        if self._card_depth is not None and self._card_depth > new_len:
            self._active_card = None
            self._card_depth = None

    def _close_nearest(self, closable: frozenset[str], stop: frozenset[str]) -> None:
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx] in closable:
                self._truncate(idx)
                return
            if self._stack[idx] in stop:
                return

    def _close_implied(self, tag: str) -> None:
        if tag in self.P_CLOSERS:
            self._close_nearest(frozenset({"p"}), self.P_SCOPE)
        for closable, stop in self.IMPLIED_END.get(tag, ()):
            self._close_nearest(closable, stop)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k: ("" if v is None else v) for k, v in attrs}
        self._close_implied(tag)
        is_void = tag in self.VOID_TAGS
        if not is_void:
            self._stack.append(tag)
        depth = len(self._stack)

        classes = set(attr_map.get("class", "").split())

        if tag == "a" and "href" in attr_map:
            href = attr_map["href"].strip()
            clean_href = href.split("#", 1)[0].split("?", 1)[0]
            if (
                clean_href
                and not EXTERNAL_HREF_RE.match(clean_href)
                and (
                    clean_href.lower().endswith(".pdf")
                    or "download" in attr_map
                    or clean_href.lstrip("/").startswith("downloads/")
                )
            ):
                self.download_links.append(clean_href)

        if "data-buy-status-copy" in attr_map:
            self.status_copy_overrides.append(bool(attr_map.get("data-in-stock-text", "").strip()))

        if "data-sku" in attr_map and self._active_card is None:
            card = HtmlSkuCard(html_file=self.html_file, sku=attr_map["data-sku"].strip())
            self.cards.append(card)
            if not is_void:
                self._active_card = card
                self._card_depth = depth

        card = self._active_card
        if card is None:
            return
        if "data-buy-cta" in attr_map and not card.has_cta:
            card.has_cta = True
            card.cta_class_attr = attr_map.get("data-buy-cta-class", "").strip()
            card.cta_in_stock_text = attr_map.get("data-in-stock-text", "").strip()
        if "buy-status-pill" in classes:
            card.has_status_pill = True
        for kind in ("price", "ship"):
            if f"buy-{kind}" not in classes:
                continue
            if kind == "price":
                card.has_price = True
            else:
                card.has_ship = True
            if self._capture_kind is None and not is_void:
                self._capture_kind = kind
                self._capture_depth = depth
                self._capture_buf = []

    def handle_data(self, data: str) -> None:
        if self._capture_kind is not None:
            self._capture_buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in self.VOID_TAGS:
            return
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx] == tag:
                self._truncate(idx)
                return

    def close(self) -> None:
        super().close()
        self._truncate(0)


def _parse_html_file(path: str) -> _ShopHtmlParser:
    with open(path, "r", encoding="utf-8") as fh:
        content = fh.read()
    parser = _ShopHtmlParser(os.path.basename(path))
    parser.feed(content)
    parser.close()
    return parser


def _download_path(docs_dir: str, href: str) -> str:
    """Map a page-relative or root-absolute href in a top-level docs page to a file under docs/."""
    return os.path.normpath(os.path.join(docs_dir, unquote(href).lstrip("/")))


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


def _shop_js_catalog_problems(catalog: dict[str, Any]) -> list[str]:
    """catalog_problems for a catalog read back out of a shop.js with no shop.json beside it."""
    problems: list[str] = []
    for sku, item in catalog.items():
        if not isinstance(item, dict):
            problems.append(f"SKU {sku!r} must be an object")
            continue
        flag = item.get("inStock", False)
        if not isinstance(flag, bool):
            problems.append(f"SKU {sku!r}: inStock must be true or false, not {json.dumps(flag, ensure_ascii=False)}")
        if flag and not is_payment_link(item.get("paymentLink", "")):
            problems.append(
                f"SKU {sku!r} is in stock but its payment link is not "
                f"https://buy.stripe.com/<id>: {json.dumps(item.get('paymentLink', ''), ensure_ascii=False)}"
            )
    return problems


def audit_shop(
    target_path: str | os.PathLike[str],
    *,
    shop_json_path: str | os.PathLike[str] | None = None,
    costs_path: str | os.PathLike[str] | None = None,
) -> AuditReport:
    """Audit SKU cards, prices, download links, shop.js state, runtime copy, and unit economics."""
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
    # None when the storefront predates SHOP_CONFIG and keeps its copy inside shop.js itself.
    config: dict[str, Any] | None = None

    actual_js: str | None = None
    if resolved_js is not None:
        with open(resolved_js, "r", encoding="utf-8", newline="") as fh:
            actual_js = fh.read()

    if resolved_json is not None:
        try:
            shop_data = load_shop_json(resolved_json)
        except (OSError, ValueError) as exc:
            report.errors.append(f"Invalid shop.json ({resolved_json}): {exc}")
        if shop_data is not None:
            problems = catalog_problems(shop_data)
            report.errors.extend(problems)
            catalog = build_public_catalog(shop_data, strict=False)
            config = build_public_config(shop_data)
            if actual_js is None:
                report.errors.append(f"Missing compiled docs/shop.js in {docs_dir} (run `craft-shop sync shop.json`)")
            elif not problems:
                state, differences, _ = output_state(actual_js, shop_data)
                if state == HAND_EDITED:
                    report.errors.append(
                        f"shop.js was edited by hand ({'; '.join(differences)}); "
                        "move the change into shop.json, then run `craft-shop sync shop.json`"
                    )
                elif state != IN_SYNC:
                    report.errors.append("shop.js is out of date with shop.json (run `craft-shop sync shop.json`)")
    elif actual_js is not None:
        try:
            catalog = parse_shop_js_catalog(actual_js)
        except ValueError as exc:
            report.errors.append(f"Failed to parse {resolved_js}: {exc}")
        else:
            report.errors.extend(_shop_js_catalog_problems(catalog))
            catalog = {sku: item for sku, item in catalog.items() if isinstance(item, dict)}
        try:
            config = parse_shop_js_object(actual_js, "SHOP_CONFIG")
        except ValueError:
            config = None
    else:
        report.errors.append(f"Neither shop.json nor {os.path.join(docs_dir, 'shop.js')} found")

    report.catalog_skus = list(catalog.keys())

    html_files = sorted(f for f in os.listdir(docs_dir) if f.lower().endswith(".html"))
    report.html_files = html_files
    if not html_files:
        report.errors.append(f"No HTML files found in {docs_dir}")

    all_cards: list[HtmlSkuCard] = []
    seen_downloads: set[str] = set()
    status_copy_files: list[str] = []
    for fname in html_files:
        page = _parse_html_file(os.path.join(docs_dir, fname))
        all_cards.extend(page.cards)
        if not all(page.status_copy_overrides):
            status_copy_files.append(fname)
        for rel_href in page.download_links:
            seen_downloads.add(rel_href)
            resolved_file = _download_path(docs_dir, rel_href)
            if not os.path.isfile(resolved_file):
                report.errors.append(f"{fname}: broken download link -> {rel_href}")
            elif os.path.getsize(resolved_file) == 0:
                report.errors.append(f"{fname}: empty download file -> {rel_href}")

    report.checked_pdfs = sorted(seen_downloads)
    html_sku_set = {c.sku for c in all_cards}
    report.html_skus = sorted(html_sku_set)

    raw_skus = (shop_data.get("skus") or {}) if shop_data is not None else {}

    for card in all_cards:
        if card.sku not in catalog:
            report.errors.append(f"{card.html_file}: data-sku={card.sku!r} missing from shop catalog")
            continue
        if not card.has_cta:
            report.errors.append(f"{card.html_file}: data-sku={card.sku!r} missing [data-buy-cta] element")
        if not card.has_status_pill:
            report.warnings.append(f"{card.html_file}: data-sku={card.sku!r} missing .buy-status-pill element")

        item = catalog[card.sku]
        raw_sku = raw_skus.get(card.sku) if isinstance(raw_skus.get(card.sku), dict) else {}
        cta_prices = [float(m.group(1)) for m in PRICE_RE.finditer(str(item.get("cta", "")))]
        retail = raw_sku.get("retail_price", raw_sku.get("retailPrice"))
        ship = raw_sku.get("customer_ship", raw_sku.get("customerShip"))

        if card.prices:
            if cta_prices and abs(card.prices[0] - cta_prices[0]) > 0.005:
                report.errors.append(
                    f"{card.html_file}: SKU {card.sku!r} HTML price ${card.prices[0]:g} != CTA price ${cta_prices[0]:g}"
                )
            if retail is not None and abs(card.prices[0] - float(retail)) > 0.005:
                report.errors.append(
                    f"{card.html_file}: SKU {card.sku!r} HTML price ${card.prices[0]:g} != shop.json retail_price ${float(retail):g}"
                )
        elif cta_prices or retail is not None:
            why = "no price in its .buy-price" if card.has_price else "the card has no .buy-price"
            report.warnings.append(f"{card.html_file}: SKU {card.sku!r} price parity NOT CHECKED: {why}")
        if retail is not None and cta_prices and abs(cta_prices[0] - float(retail)) > 0.005:
            report.errors.append(
                f"SKU {card.sku!r} CTA price ${cta_prices[0]:g} != shop.json retail_price ${float(retail):g}"
            )
        if ship is not None:
            if card.ship_prices:
                if abs(card.ship_prices[0] - float(ship)) > 0.005:
                    report.errors.append(
                        f"{card.html_file}: SKU {card.sku!r} HTML shipping ${card.ship_prices[0]:g} != shop.json customer_ship ${float(ship):g}"
                    )
            else:
                why = "no price in its .buy-ship" if card.has_ship else "the card has no .buy-ship"
                report.warnings.append(f"{card.html_file}: SKU {card.sku!r} shipping parity NOT CHECKED: {why}")

    unclassed: list[str] = []
    for sku, item in catalog.items():
        cards = [c for c in all_cards if c.sku == sku]
        if not cards:
            report.errors.append(f"Catalog SKU {sku!r} has no matching [data-sku] card in docs/*.html")
        link = str(item.get("paymentLink") or "")
        if link and not item.get("inStock") and not is_payment_link(link):
            report.warnings.append(f"SKU {sku!r} paymentLink is not a https://buy.stripe.com/<id> URL")
        if not str(item.get("cta") or "").strip() and not (cards and all(c.cta_in_stock_text for c in cards)):
            report.errors.append(f"SKU {sku!r} has an empty cta, so its buy link would have no label")
        if not item.get("ctaClass") and not (cards and all(c.cta_class_attr for c in cards)):
            unclassed.append(sku)

    if config is not None:
        if unclassed and not config.get("ctaClass"):
            report.errors.append(
                f"runtime.ctaClass is not set and SKU(s) {', '.join(unclassed)} have no class of their own, "
                "so the buy link would get the runtime's built-in classes"
            )
        if status_copy_files and not config.get("statusCopy"):
            report.errors.append(
                f"{', '.join(status_copy_files)}: [data-buy-status-copy] is present but runtime.statusCopy is empty, "
                "so an in-stock page would keep its out-of-stock sentence"
            )

    if shop_data is not None and resolved_json is not None:
        try:
            econ = evaluate_shop_economics(resolved_json, shop_data, costs_path=costs_path)
        except (OSError, ValueError) as exc:
            report.errors.append(f"Economics: {exc}")
        else:
            report.economics = econ.to_dict()
            report.errors.extend(f"Economics: {err}" for err in econ.errors)
            if econ.costs_source == NO_COSTS:
                report.warnings.append(
                    f"Unit economics NOT EVALUATED: no costs found (add a git-ignored {COSTS_FILENAME} "
                    "beside shop.json or pass --costs FILE)"
                )
            elif econ.not_evaluated:
                report.warnings.append(
                    "Unit economics NOT EVALUATED: "
                    + "; ".join(f"{n.sku} (missing {', '.join(n.missing)})" for n in econ.not_evaluated)
                )
            report.warnings.extend(econ.notes)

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
    econ = report.economics
    if econ is not None and not econ["not_evaluated"]:
        if econ["errors"]:
            lines.append("  Unit economics: FAIL")
        elif any(s["min_margin_pct"] is not None for s in econ["skus"]):
            lines.append("  Unit economics: PASS")
        else:
            lines.append("  Unit economics: evaluated; no minimum margin given")
    for err in report.errors:
        lines.append(f"  ERROR: {err}")
    for warn in report.warnings:
        lines.append(f"  WARN:  {warn}")
    return "\n".join(lines)
