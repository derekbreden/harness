"""Offline unit and integration tests for harness_shop and craft-shop."""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from harness_shop import (
    ShopConfigError,
    audit_shop,
    evaluate_economics,
    evaluate_shop_economics,
    load_costs,
    parse_shop_js_catalog,
    render_shop_js,
    sync_shop,
)
from harness_shop import audit as audit_module
from harness_shop.sync import HAND_EDITED, HEADER, IN_SYNC, OUT_OF_DATE, STAMP_PREFIX, body_stamp, split_stamp

MODULE_ROOT = Path(__file__).resolve().parent.parent
CRAFT_SHOP_BIN = str(MODULE_ROOT / "craft-shop")
LINK = "https://buy.stripe.com/test_demo_link_001"

COSTS = {"print_cost": 10.50, "inbound_ship": 1.25, "packaging": 1.50, "outbound_ship": 4.63}


def _shop(*, in_stock: bool = False, costs: dict | None = None, min_margin_pct: float | None = None) -> dict:
    """A one-SKU shop.json; costs and a minimum margin are inline only when given."""
    sku = {
        "title": "Demo Hardcover",
        "in_stock": in_stock,
        "payment_link": LINK,
        "cta": "Buy Hardcover — $28",
        "retail_price": 28.00,
        "customer_ship": 6.00,
    }
    if costs is not None:
        sku["costs"] = dict(costs)
    data = {
        "version": 1,
        "output": "docs/shop.js",
        "runtime": {
            "ctaClass": "btn btn-buy btn-full",
            "statusPill": "In Stock",
            "statusCopy": "In stock now—ships in 3–5 business days.",
            "statusNote": "Ships in 3–5 business days",
            "footnoteLead": "In stock now",
            "luluLead": "Prefer to print your own?",
        },
        "skus": {"book-1": sku},
    }
    if min_margin_pct is not None:
        data["economics"] = {"min_margin_pct": min_margin_pct}
    return data


SAMPLE_HTML = """<!DOCTYPE html>
<html lang="en">
<body>
  <a href="downloads/demo_book.pdf" download>Download PDF</a>
  <p><span data-buy-status-copy>Currently out of stock.</span></p>
  <article class="buy-card" data-sku="book-1">
    <span class="buy-status-pill">Out of Stock</span>
    <span data-buy-status-note>Opening soon</span>
    <span data-buy-lulu-lead>Want it sooner?</span>
    <span class="buy-price">$28</span>
    <span class="buy-ship">+ $6 flat U.S. shipping</span>
    <button type="button" data-buy-cta disabled>Out of Stock</button>
  </article>
  <p><span data-buy-footnote-lead>Direct orders opening soon</span></p>
</body>
</html>
"""

# The storefront script as it was written by hand before craft-shop generated it.
HANDWRITTEN_JS = """// Hardcover direct-order availability and Stripe Payment Link.
// To open orders, paste the https://buy.stripe.com/... URL
// and set inStock to true.
const SHOP_CATALOG = {
  "book-1": {
    inStock: %s,
    paymentLink: "https://buy.stripe.com/test_demo_link_001",
    cta: "Buy Hardcover — $28",
  },
};

function applyShopState(catalog) {
  document.querySelectorAll("[data-sku]").forEach((card) => {
    const item = catalog[card.getAttribute("data-sku")];
    if (!item || !item.inStock || !/^https:\\/\\//.test(item.paymentLink)) return;
  });
}

applyShopState(SHOP_CATALOG);
"""


def _cli(*args: str, cwd: str | None = None) -> subprocess.CompletedProcess:
    """Run craft-shop under the interpreter running these tests."""
    return subprocess.run([sys.executable, CRAFT_SHOP_BIN, *args], capture_output=True, text=True, cwd=cwd)


class FixtureCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.addCleanup(self._tmp.cleanup)
        self.shop_json = os.path.join(self.root, "shop.json")
        self.shop_js = os.path.join(self.root, "docs", "shop.js")

    def write_shop(self, data: dict) -> None:
        with open(self.shop_json, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)

    def write_js(self, text: str) -> None:
        os.makedirs(os.path.dirname(self.shop_js), exist_ok=True)
        with open(self.shop_js, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)

    def read_js(self) -> str:
        with open(self.shop_js, "r", encoding="utf-8", newline="") as fh:
            return fh.read()

    def make_site(self, data: dict | None = None, html: str = SAMPLE_HTML, *, sync: bool = True) -> dict:
        """Write a storefront with one page, one download, shop.json, and (by default) a synced shop.js."""
        data = data if data is not None else _shop()
        downloads = os.path.join(self.root, "docs", "downloads")
        os.makedirs(downloads, exist_ok=True)
        with open(os.path.join(downloads, "demo_book.pdf"), "wb") as fh:
            fh.write(b"%PDF-1.7\n%%EOF\n")
        with open(os.path.join(self.root, "docs", "index.html"), "w", encoding="utf-8") as fh:
            fh.write(html)
        self.write_shop(data)
        if sync:
            sync_shop(self.shop_json)
        return data

    def audit_text(self, **kwargs) -> tuple[list[str], list[str]]:
        rep = audit_shop(self.root, **kwargs)
        return rep.errors, rep.warnings


class TestCliHelp(unittest.TestCase):
    def test_every_help_exits_zero(self) -> None:
        for args in (["--help"], ["sync", "--help"], ["economics", "--help"], ["audit", "--help"]):
            proc = _cli(*args)
            self.assertEqual(proc.returncode, 0, f"{args}: {proc.stderr}")
            self.assertIn("usage: craft-shop", proc.stdout)

    def test_bad_input_is_a_message_not_a_traceback(self) -> None:
        proc = _cli("sync", "/nonexistent/shop.json")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("craft-shop:", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)


class TestEconomics(unittest.TestCase):
    def test_profitable_sku_math(self) -> None:
        rep = evaluate_economics(_shop(costs=COSTS, min_margin_pct=20.0))
        self.assertTrue(rep.ok, rep.errors)
        sku = rep.skus[0]
        # Revenue = 28 + 6 = 34; Stripe = round(34 * 0.029 + 0.30, 2) = 1.29
        self.assertEqual(sku.gross_revenue, 34.00)
        self.assertEqual(sku.stripe_fee, 1.29)
        # Total cost = 10.50 + 1.25 + 1.50 + 4.63 + 1.29 = 19.17
        self.assertEqual(sku.total_cost, 19.17)
        self.assertEqual(sku.gross_profit, 14.83)
        self.assertAlmostEqual(sku.net_margin_pct, 43.62, places=2)
        self.assertEqual(sku.status, "PASS")

    def test_underwater_sku_fails(self) -> None:
        rep = evaluate_economics(_shop(costs=dict(COSTS, print_cost=30.00), min_margin_pct=0.0))
        self.assertFalse(rep.ok)
        self.assertEqual(rep.skus[0].status, "FAIL")
        self.assertLess(rep.skus[0].gross_profit, 0.0)
        self.assertTrue(any("negative profit" in e for e in rep.errors))

    def test_below_min_margin_fails(self) -> None:
        rep = evaluate_economics(_shop(costs=dict(COSTS, print_cost=24.00), min_margin_pct=20.0))
        self.assertFalse(rep.ok)
        self.assertGreater(rep.skus[0].gross_profit, 0.0)
        self.assertTrue(any("margin" in e for e in rep.errors))

    def test_each_missing_cost_is_not_evaluated_and_named(self) -> None:
        for name in COSTS:
            partial = {k: v for k, v in COSTS.items() if k != name}
            rep = evaluate_economics(_shop(costs=partial, min_margin_pct=0.0))
            self.assertFalse(rep.ok, name)
            self.assertEqual(rep.skus, [], name)
            self.assertEqual([(n.sku, n.missing) for n in rep.not_evaluated], [("book-1", [name])])

    def test_no_costs_at_all_is_not_evaluated(self) -> None:
        rep = evaluate_economics(_shop())
        self.assertFalse(rep.ok)
        self.assertEqual(rep.not_evaluated[0].missing, list(COSTS))
        self.assertTrue(rep.costs_source.startswith("none found"))
        self.assertEqual(evaluate_economics(_shop(costs={"print_cost": 1.0})).costs_source, "inline costs in shop.json")

    def test_null_and_non_numeric_costs_are_not_evaluated(self) -> None:
        rep = evaluate_economics(_shop(costs=dict(COSTS, print_cost=None, packaging="1.50")))
        self.assertEqual(rep.not_evaluated[0].missing, ["print_cost", "packaging (not a number)"])

    def test_without_a_minimum_there_is_no_verdict(self) -> None:
        rep = evaluate_economics(_shop(costs=dict(COSTS, print_cost=30.00)))
        self.assertTrue(rep.ok)
        self.assertFalse(rep.has_minimum)
        self.assertEqual(rep.skus[0].status, "NO VERDICT")
        self.assertIsNone(rep.skus[0].min_margin_pct)
        self.assertEqual(rep.errors, [])

    def test_minimum_override_gives_a_verdict(self) -> None:
        shop = _shop(costs=COSTS)
        self.assertEqual(evaluate_economics(shop, min_margin_pct_override=40.0).skus[0].status, "PASS")
        failing = evaluate_economics(shop, min_margin_pct_override=50.0)
        self.assertEqual(failing.skus[0].status, "FAIL")
        self.assertFalse(failing.ok)

    def test_costs_file_supplies_costs_minimum_and_stripe_rates(self) -> None:
        costs_file = {
            "economics": {"min_margin_pct": 20.0, "stripe_pct": 0.05, "stripe_fixed": 0.50},
            "skus": {"book-1": COSTS, "book-9": COSTS},
        }
        # Inline costs are ignored once a costs file is in play.
        rep = evaluate_economics(_shop(costs=dict(COSTS, print_cost=99.0)), costs_data=costs_file, costs_source="costs.json")
        self.assertTrue(rep.ok, rep.errors)
        sku = rep.skus[0]
        self.assertEqual(sku.print_cost, 10.50)
        self.assertEqual(sku.stripe_fee, 2.20)  # round(34 * 0.05 + 0.50, 2)
        self.assertEqual(sku.min_margin_pct, 20.0)
        self.assertTrue(any("book-9" in note for note in rep.notes))

    def test_shop_json_economics_block_is_ignored_once_a_costs_file_is_used(self) -> None:
        shop = _shop(costs=COSTS, min_margin_pct=99.0)
        self.assertEqual(evaluate_economics(shop).skus[0].status, "FAIL")
        rep = evaluate_economics(shop, costs_data={"skus": {"book-1": COSTS}}, costs_source="costs.json")
        self.assertEqual(rep.skus[0].status, "NO VERDICT")
        self.assertTrue(rep.ok)

    def test_per_sku_minimum_and_explicit_stripe_fee(self) -> None:
        entry = dict(COSTS, stripe_fee=2.00, other_cost=1.00, min_margin_pct=45.0)
        rep = evaluate_economics(_shop(), costs_data={"skus": {"book-1": entry}}, costs_source="costs.json")
        sku = rep.skus[0]
        self.assertEqual(sku.stripe_fee, 2.00)
        self.assertEqual(sku.total_cost, 20.88)  # 10.50 + 1.25 + 1.50 + 4.63 + 1.00 + 2.00
        self.assertEqual(sku.status, "FAIL")  # (34 - 20.88) / 34 = 38.59% < 45%
        self.assertEqual(evaluate_economics(_shop(), costs_data={"skus": {"book-1": entry}}, min_margin_pct_override=30.0).skus[0].status, "PASS")

    def test_costs_file_without_the_sku_is_not_evaluated(self) -> None:
        rep = evaluate_economics(_shop(costs=COSTS), costs_data={"skus": {}}, costs_source="costs.json")
        self.assertFalse(rep.ok)
        self.assertEqual(rep.not_evaluated[0].missing, list(COSTS))


class TestCostsLocation(FixtureCase):
    def test_precedence_explicit_then_sibling_then_inline(self) -> None:
        self.write_shop(_shop(costs=COSTS))
        self.assertEqual(load_costs(self.shop_json), (None, "inline costs in shop.json"))

        sibling = os.path.join(self.root, "shop.costs.json")
        with open(sibling, "w", encoding="utf-8") as fh:
            json.dump({"skus": {"book-1": dict(COSTS, print_cost=11.0)}}, fh)
        data, source = load_costs(self.shop_json)
        self.assertEqual(source, sibling)
        self.assertEqual(data["skus"]["book-1"]["print_cost"], 11.0)

        explicit = os.path.join(self.root, "elsewhere.json")
        with open(explicit, "w", encoding="utf-8") as fh:
            json.dump({"skus": {"book-1": dict(COSTS, print_cost=12.0)}}, fh)
        data, source = load_costs(self.shop_json, explicit)
        self.assertEqual(source, explicit)
        self.assertEqual(data["skus"]["book-1"]["print_cost"], 12.0)

        with self.assertRaises(OSError):
            load_costs(self.shop_json, os.path.join(self.root, "missing.json"))

    def test_cli_exit_codes_and_table(self) -> None:
        self.write_shop(_shop())
        proc = _cli("economics", self.shop_json)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("NOT EVALUATED - missing: print_cost, inbound_ship, packaging, outbound_ship", proc.stdout)
        self.assertNotIn("PASS", proc.stdout)

        costs = os.path.join(self.root, "costs.json")
        with open(costs, "w", encoding="utf-8") as fh:
            json.dump({"skus": {"book-1": COSTS}}, fh)
        proc = _cli("economics", self.shop_json, "--costs", costs)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("NO VERDICT", proc.stdout)
        self.assertIn("Minimum margin: none given", proc.stdout)
        self.assertNotIn("PASS", proc.stdout)

        self.assertEqual(_cli("economics", self.shop_json, "--costs", costs, "--min-margin", "40").returncode, 0)
        proc = _cli("economics", self.shop_json, "--costs", costs, "--min-margin", "50")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("FAIL", proc.stdout)

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_unignored_costs_file_in_a_git_repo_is_flagged(self) -> None:
        subprocess.run(["git", "init", "-q", self.root], check=True, capture_output=True)
        shop = _shop()
        self.write_shop(shop)
        with open(os.path.join(self.root, "shop.costs.json"), "w", encoding="utf-8") as fh:
            json.dump({"skus": {"book-1": COSTS}}, fh)
        rep = evaluate_shop_economics(self.shop_json, shop)
        self.assertTrue(any("not git-ignored" in note for note in rep.notes), rep.notes)

        with open(os.path.join(self.root, ".gitignore"), "w", encoding="utf-8") as fh:
            fh.write("shop.costs.json\n")
        self.assertEqual(evaluate_shop_economics(self.shop_json, shop).notes, [])


class TestCatalogValidation(FixtureCase):
    def test_in_stock_must_be_a_json_boolean(self) -> None:
        for bad in ("false", "true", 0, 1, None, "yes"):
            shop = _shop()
            shop["skus"]["book-1"]["in_stock"] = bad
            with self.assertRaises(ShopConfigError) as ctx:
                render_shop_js(shop)
            self.assertIn("'book-1'", str(ctx.exception))
            self.assertIn("in_stock", str(ctx.exception))

    def test_string_false_never_reaches_the_storefront(self) -> None:
        shop = _shop()
        shop["skus"]["book-1"]["in_stock"] = "false"
        self.write_shop(shop)
        proc = _cli("sync", self.shop_json)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("SKU 'book-1': in_stock must be the JSON boolean", proc.stderr)
        self.assertFalse(os.path.exists(self.shop_js))

    def test_conflicting_stock_aliases_are_rejected(self) -> None:
        shop = _shop()
        shop["skus"]["book-1"]["inStock"] = True
        with self.assertRaises(ShopConfigError):
            render_shop_js(shop)

    def test_absent_stock_flag_means_out_of_stock(self) -> None:
        shop = _shop()
        del shop["skus"]["book-1"]["in_stock"]
        self.assertFalse(parse_shop_js_catalog(render_shop_js(shop))["book-1"]["inStock"])

    def test_in_stock_requires_a_stripe_payment_link(self) -> None:
        for bad in ("", "http://buy.stripe.com/abc", "https://buy.strpe.com/abc", "https://buy.stripe.com/",
                    "https://example.com/buy.stripe.com/abc", " https://buy.stripe.com/abc", "https://buy.stripe.com/a b"):
            shop = _shop(in_stock=True)
            shop["skus"]["book-1"]["payment_link"] = bad
            with self.assertRaises(ShopConfigError, msg=bad) as ctx:
                render_shop_js(shop)
            self.assertIn("'book-1' is in stock but its payment link", str(ctx.exception))
        for good in (LINK, "https://buy.stripe.com/28EeVe5Zw9Ka94M7l6bV603", LINK + "?locale=en"):
            shop = _shop(in_stock=True)
            shop["skus"]["book-1"]["payment_link"] = good
            self.assertTrue(parse_shop_js_catalog(render_shop_js(shop))["book-1"]["inStock"])

    def test_out_of_stock_sku_may_have_no_link_yet(self) -> None:
        shop = _shop()
        shop["skus"]["book-1"]["payment_link"] = ""
        self.assertEqual(parse_shop_js_catalog(render_shop_js(shop))["book-1"]["paymentLink"], "")

    def test_audit_reports_the_same_catalog_errors(self) -> None:
        shop = self.make_site()
        shop["skus"]["book-1"].update(in_stock=True, payment_link="https://buy.strpe.com/abc")
        self.write_shop(shop)
        errors, _ = self.audit_text()
        self.assertTrue(any("in stock but its payment link is not" in e for e in errors), errors)

        shop["skus"]["book-1"].update(in_stock="false", payment_link=LINK)
        self.write_shop(shop)
        errors, _ = self.audit_text()
        self.assertTrue(any("in_stock must be the JSON boolean" in e for e in errors), errors)


class TestRenderAndRuntime(unittest.TestCase):
    def test_output_is_header_stamp_then_the_unstamped_body(self) -> None:
        shop = _shop(costs=COSTS, min_margin_pct=20.0)
        text = render_shop_js(shop)
        self.assertEqual(text, render_shop_js(copy.deepcopy(shop)))
        lines = text.split("\n")
        self.assertEqual("\n".join(lines[:2]) + "\n", HEADER)
        self.assertTrue(lines[2].startswith(STAMP_PREFIX))
        stamp, body = split_stamp(text)
        self.assertEqual(stamp, body_stamp(body))
        self.assertTrue(body.startswith("const SHOP_CONFIG = {"))
        runtime = (MODULE_ROOT / "runtime" / "shop_runtime.js").read_text(encoding="utf-8").strip() + "\n"
        self.assertTrue(body.endswith(runtime))
        for private_key in ("print_cost", "inbound_ship", "packaging", "outbound_ship", "min_margin_pct", "retail_price"):
            self.assertNotIn(private_key, text)
        self.assertEqual(parse_shop_js_catalog(text)["book-1"]["cta"], "Buy Hardcover — $28")

    @unittest.skipUnless(shutil.which("node"), "node runtime not installed")
    def test_static_runtime_js_dom_transitions_in_node(self) -> None:
        js_in_stock = render_shop_js(_shop(in_stock=True))
        harness = r"""
const makeEl = (tag, attrs = {}, text = "") => {
  const classes = new Set((attrs.class || "").split(/\s+/).filter(Boolean));
  const el = {
    tagName: tag.toUpperCase(),
    attrs: { ...attrs },
    textContent: text,
    className: attrs.class || "",
    href: "",
    rel: "",
    replacedBy: null,
    classList: {
      add: (c) => { classes.add(c); el.className = [...classes].join(" "); },
      contains: (c) => classes.has(c),
    },
    getAttribute: (k) => (k in el.attrs ? el.attrs[k] : null),
    replaceWith: (n) => { el.replacedBy = n; },
    children: {},
    querySelector: (sel) => el.children[sel] || null,
  };
  return el;
};

const pill = makeEl("span", { class: "buy-status-pill", "data-in-stock-text": "Ready to Ship" }, "Out of Stock");
const note = makeEl("span", {}, "Opening soon");
const lulu = makeEl("span", {}, "Want sooner?");
const btn = makeEl("button", { "data-buy-cta-class": "btn btn-custom" }, "Out of Stock");
const card = makeEl("article", { "data-sku": "book-1" });
card.children[".buy-status-pill"] = pill;
card.children["[data-buy-status-note]"] = note;
card.children["[data-buy-lulu-lead]"] = lulu;
card.children["[data-buy-cta]"] = btn;

const copy = makeEl("span", {}, "Out of stock");
const foot = makeEl("span", {}, "Opening soon");

global.document = {
  querySelectorAll: (sel) => {
    if (sel === "[data-sku]") return [card];
    if (sel === "[data-buy-status-copy]") return [copy];
    if (sel === "[data-buy-footnote-lead]") return [foot];
    return [];
  },
  createElement: (tag) => makeEl(tag),
};
"""
        verify = r"""
console.log(JSON.stringify({
  pillText: pill.textContent,
  pillInStock: pill.classList.contains("is-in-stock"),
  noteText: note.textContent,
  luluText: lulu.textContent,
  copyText: copy.textContent,
  footText: foot.textContent,
  linkHref: btn.replacedBy && btn.replacedBy.href,
  linkClass: btn.replacedBy && btn.replacedBy.className,
  linkText: btn.replacedBy && btn.replacedBy.textContent,
  linkRel: btn.replacedBy && btn.replacedBy.rel,
}));
"""
        proc = subprocess.run(
            ["node", "-e", harness + "\n" + js_in_stock + "\n" + verify],
            capture_output=True,
            text=True,
            check=True,
        )
        out = json.loads(proc.stdout)
        self.assertEqual(out["pillText"], "Ready to Ship")
        self.assertTrue(out["pillInStock"])
        self.assertEqual(out["noteText"], "Ships in 3–5 business days")
        self.assertEqual(out["luluText"], "Prefer to print your own?")
        self.assertEqual(out["copyText"], "In stock now—ships in 3–5 business days.")
        self.assertEqual(out["footText"], "In stock now")
        self.assertEqual(out["linkHref"], LINK)
        self.assertEqual(out["linkClass"], "btn btn-custom")
        self.assertEqual(out["linkText"], "Buy Hardcover — $28")
        self.assertEqual(out["linkRel"], "noopener noreferrer")


class TestHandEditGuard(FixtureCase):
    def setUp(self) -> None:
        super().setUp()
        self.write_shop(_shop())

    def flip_in_stock_by_hand(self) -> None:
        edited = self.read_js().replace('"inStock": false', '"inStock": true')
        self.assertNotEqual(edited, self.read_js())
        self.write_js(edited)

    def test_first_sync_writes_and_second_is_a_no_op(self) -> None:
        self.assertEqual(sync_shop(self.shop_json, check=True).state, OUT_OF_DATE)
        res = sync_shop(self.shop_json)
        self.assertTrue(res.wrote)
        self.assertEqual(res.state, IN_SYNC)
        self.assertGreater(res.bytes_written, 100)
        again = sync_shop(self.shop_json)
        self.assertFalse(again.wrote)
        self.assertTrue(sync_shop(self.shop_json, check=True).in_sync)

    def test_shop_json_change_overwrites_an_untouched_generated_file(self) -> None:
        sync_shop(self.shop_json)
        self.write_shop(_shop(in_stock=True))
        self.assertEqual(sync_shop(self.shop_json, check=True).state, OUT_OF_DATE)
        res = sync_shop(self.shop_json)
        self.assertTrue(res.wrote)
        self.assertTrue(parse_shop_js_catalog(self.read_js())["book-1"]["inStock"])

    def test_hand_edit_is_refused_and_the_value_is_named(self) -> None:
        sync_shop(self.shop_json)
        self.flip_in_stock_by_hand()
        edited = self.read_js()

        res = sync_shop(self.shop_json)
        self.assertEqual(res.state, HAND_EDITED)
        self.assertFalse(res.wrote)
        self.assertEqual(res.differences, ["book-1.inStock: shop.js has true, shop.json gives false"])
        self.assertEqual(self.read_js(), edited)

        proc = _cli("sync", self.shop_json)
        self.assertEqual(proc.returncode, 3)
        self.assertIn("Refusing to overwrite", proc.stderr)
        self.assertIn("book-1.inStock: shop.js has true, shop.json gives false", proc.stderr)
        self.assertIn("Move the change into shop.json", proc.stderr)
        self.assertEqual(self.read_js(), edited)

    def test_force_discards_the_hand_edit(self) -> None:
        sync_shop(self.shop_json)
        self.flip_in_stock_by_hand()
        proc = _cli("sync", self.shop_json, "--force")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("discarded hand edit: book-1.inStock", proc.stdout)
        self.assertFalse(parse_shop_js_catalog(self.read_js())["book-1"]["inStock"])
        self.assertTrue(sync_shop(self.shop_json, check=True).in_sync)

    def test_hand_edit_that_matches_shop_json_is_just_restamped(self) -> None:
        sync_shop(self.shop_json)
        self.flip_in_stock_by_hand()
        self.write_shop(_shop(in_stock=True))
        self.assertEqual(sync_shop(self.shop_json, check=True).state, OUT_OF_DATE)
        res = sync_shop(self.shop_json)
        self.assertTrue(res.wrote)
        self.assertEqual(res.differences, [])
        self.assertTrue(sync_shop(self.shop_json, check=True).in_sync)

    def test_check_tells_hand_edited_from_out_of_date(self) -> None:
        sync_shop(self.shop_json)
        self.flip_in_stock_by_hand()
        proc = _cli("sync", self.shop_json, "--check")
        self.assertEqual(proc.returncode, 3)
        self.assertIn("[HAND-EDITED]", proc.stdout)
        self.assertIn("book-1.inStock", proc.stdout)

        sync_shop(self.shop_json, force=True)
        self.write_shop(_shop(in_stock=True))
        proc = _cli("sync", self.shop_json, "--check")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("[OUT OF DATE]", proc.stdout)
        self.assertNotIn("HAND-EDITED", proc.stdout)

        _cli("sync", self.shop_json)
        proc = _cli("sync", self.shop_json, "--check", "--json")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout)["state"], IN_SYNC)

    def test_config_and_code_edits_are_hand_edits_too(self) -> None:
        sync_shop(self.shop_json)
        pristine = self.read_js()

        self.write_js(pristine.replace('"statusPill": "In Stock"', '"statusPill": "Back in Stock"'))
        res = sync_shop(self.shop_json)
        self.assertEqual(res.state, HAND_EDITED)
        self.assertEqual(res.differences, ['SHOP_CONFIG.statusPill: shop.js has "Back in Stock", shop.json gives "In Stock"'])

        self.write_js(pristine.replace('link.rel = "noopener noreferrer";', 'link.rel = "noopener";'))
        res = sync_shop(self.shop_json)
        self.assertEqual(res.state, HAND_EDITED)
        self.assertIn("the edit is elsewhere in the file", res.differences[0])

    def test_line_ending_and_trailing_whitespace_changes_are_not_hand_edits(self) -> None:
        sync_shop(self.shop_json)
        pristine = self.read_js()
        self.write_js(pristine.replace("\n", "\r\n") + "\r\n")
        self.assertEqual(sync_shop(self.shop_json, check=True).state, OUT_OF_DATE)
        self.assertTrue(sync_shop(self.shop_json).wrote)
        self.assertEqual(self.read_js(), pristine)

    def test_unstamped_generated_file_with_matching_catalog_gets_stamped(self) -> None:
        sync_shop(self.shop_json)
        unstamped = "".join(line for line in self.read_js().splitlines(keepends=True) if not line.startswith(STAMP_PREFIX))
        self.assertEqual(split_stamp(unstamped)[0], None)
        self.write_js(unstamped)
        self.assertEqual(sync_shop(self.shop_json, check=True).state, OUT_OF_DATE)
        self.assertTrue(sync_shop(self.shop_json).wrote)
        self.assertEqual(self.read_js().replace(self.read_js().split("\n")[2] + "\n", ""), unstamped)

    def test_unstamped_generated_file_with_other_catalog_is_refused(self) -> None:
        sync_shop(self.shop_json)
        unstamped = "".join(line for line in self.read_js().splitlines(keepends=True) if not line.startswith(STAMP_PREFIX))
        self.write_js(unstamped.replace('"inStock": false', '"inStock": true'))
        res = sync_shop(self.shop_json)
        self.assertEqual(res.state, HAND_EDITED)
        self.assertFalse(res.wrote)

    def test_handwritten_file_with_matching_catalog_is_replaced(self) -> None:
        self.write_js(HANDWRITTEN_JS % "false")
        self.assertEqual(sync_shop(self.shop_json, check=True).state, OUT_OF_DATE)
        self.assertTrue(sync_shop(self.shop_json).wrote)
        self.assertTrue(self.read_js().startswith(HEADER + STAMP_PREFIX))

    def test_handwritten_file_opened_by_hand_is_refused(self) -> None:
        handwritten = HANDWRITTEN_JS % "true"
        self.write_js(handwritten)
        res = sync_shop(self.shop_json)
        self.assertEqual(res.state, HAND_EDITED)
        self.assertEqual(res.differences, ["book-1.inStock: shop.js has true, shop.json gives false"])
        self.assertEqual(self.read_js(), handwritten)
        self.assertEqual(_cli("sync", self.shop_json).returncode, 3)

    def test_unreadable_existing_file_is_refused(self) -> None:
        self.write_js("console.log('not a storefront');\n")
        res = sync_shop(self.shop_json)
        self.assertEqual(res.state, HAND_EDITED)
        self.assertIn("SHOP_CATALOG could not be read", res.differences[0])
        self.assertTrue(sync_shop(self.shop_json, force=True).wrote)

    def test_audit_reports_a_hand_edit_distinctly(self) -> None:
        self.make_site()
        self.flip_in_stock_by_hand()
        errors, _ = self.audit_text()
        self.assertTrue(any("edited by hand" in e and "book-1.inStock" in e for e in errors), errors)
        self.assertFalse(any("out of date" in e for e in errors), errors)

        sync_shop(self.shop_json, force=True)
        self.write_shop(_shop(in_stock=True))
        errors, _ = self.audit_text()
        self.assertTrue(any("out of date" in e for e in errors), errors)
        self.assertFalse(any("edited by hand" in e for e in errors), errors)


class TestAudit(FixtureCase):
    def test_clean_site_passes_with_one_economics_warning(self) -> None:
        self.make_site()
        rep = audit_shop(self.root)
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(rep.catalog_skus, ["book-1"])
        self.assertEqual(rep.checked_pdfs, ["downloads/demo_book.pdf"])
        self.assertEqual(
            rep.warnings,
            ["Unit economics NOT EVALUATED: no costs found (add a git-ignored shop.costs.json beside shop.json or pass --costs FILE)"],
        )
        summary = audit_module.format_audit_summary(rep)
        self.assertEqual(summary.count("Unit economics"), 1)
        self.assertNotIn("Unit economics: PASS", summary)

    def test_partly_recorded_costs_name_the_sku_and_fields_in_one_warning(self) -> None:
        shop = self._two_sku_shop()
        shop["skus"]["book-1"]["costs"] = dict(COSTS)
        shop["skus"]["book-2"]["costs"] = {"print_cost": 10.0, "packaging": 1.0}
        cards = self._card("book-1") + self._card("book-2")
        self.make_site(shop, html=self._page(cards))
        rep = audit_shop(self.root)
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(rep.warnings, ["Unit economics NOT EVALUATED: book-2 (missing inbound_ship, outbound_ship)"])

    def test_economics_summary_line_reflects_what_was_checked(self) -> None:
        self.make_site(_shop(costs=COSTS))
        summary = audit_module.format_audit_summary(audit_shop(self.root))
        self.assertIn("Unit economics: evaluated; no minimum margin given", summary)

        self.make_site(_shop(costs=COSTS, min_margin_pct=20.0))
        self.assertIn("Unit economics: PASS", audit_module.format_audit_summary(audit_shop(self.root)))

        self.make_site(_shop(costs=dict(COSTS, print_cost=35.0), min_margin_pct=20.0))
        rep = audit_shop(self.root)
        self.assertFalse(rep.ok)
        self.assertIn("Unit economics: FAIL", audit_module.format_audit_summary(rep))

    def test_private_costs_file_is_used_by_audit(self) -> None:
        self.make_site()
        costs = os.path.join(self.root, "costs.json")
        with open(costs, "w", encoding="utf-8") as fh:
            json.dump({"economics": {"min_margin_pct": 20.0}, "skus": {"book-1": COSTS}}, fh)
        rep = audit_shop(self.root, costs_path=costs)
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(rep.warnings, [])
        self.assertEqual(rep.economics["costs_source"], costs)

    def test_live_check_is_gone(self) -> None:
        self.make_site()
        proc = _cli("audit", self.root, "--live")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("unrecognized arguments: --live", proc.stderr)
        self.assertFalse(hasattr(audit_module, "check_live_stripe_url"))

    def test_audit_catches_price_mismatch_dead_pdf_orphan_sku_and_underwater_cost(self) -> None:
        bad_html = SAMPLE_HTML.replace("$28", "$32").replace("demo_book.pdf", "missing.pdf")
        bad_shop = _shop(costs=dict(COSTS, print_cost=35.00), min_margin_pct=15.0)
        bad_shop["skus"]["orphan-sku"] = {
            "in_stock": False,
            "payment_link": "https://buy.stripe.com/test_orphan",
            "cta": "Buy Orphan — $20",
            "retail_price": 20.0,
            "customer_ship": 6.0,
            "costs": {"print_cost": 5.0, "inbound_ship": 1.0, "packaging": 1.0, "outbound_ship": 4.0},
        }
        self.make_site(bad_shop, html=bad_html)
        rep = audit_shop(self.root)
        self.assertFalse(rep.ok)
        joined = "\n".join(rep.errors)
        self.assertIn("broken download link", joined)
        self.assertIn("HTML price $32", joined)
        self.assertIn("orphan-sku", joined)
        self.assertIn("Economics:", joined)

    def test_shipping_mismatch_and_unknown_html_sku_are_errors(self) -> None:
        self.make_site(html=SAMPLE_HTML.replace("+ $6 flat", "+ $7 flat").replace("</body>", '<div data-sku="ghost"></div></body>'))
        errors, _ = self.audit_text()
        joined = "\n".join(errors)
        self.assertIn("HTML shipping $7 != shop.json customer_ship $6", joined)
        self.assertIn("data-sku='ghost' missing from shop catalog", joined)

    def test_status_copy_hook_needs_runtime_status_copy(self) -> None:
        shop = _shop()
        del shop["runtime"]["statusCopy"]
        self.make_site(shop)
        errors, _ = self.audit_text()
        self.assertTrue(any("runtime.statusCopy is empty" in e and "index.html" in e for e in errors), errors)

        self.make_site(shop, html=SAMPLE_HTML.replace("<span data-buy-status-copy>", '<span data-buy-status-copy data-in-stock-text="In stock now.">'))
        self.assertEqual(self.audit_text()[0], [])

        self.make_site(shop, html=SAMPLE_HTML.replace("<span data-buy-status-copy>", "<span>"))
        self.assertEqual(self.audit_text()[0], [])

    def test_missing_cta_class_is_an_error(self) -> None:
        shop = _shop()
        del shop["runtime"]["ctaClass"]
        self.make_site(shop)
        errors, _ = self.audit_text()
        self.assertTrue(any("runtime.ctaClass is not set" in e and "book-1" in e for e in errors), errors)

        self.make_site(shop, html=SAMPLE_HTML.replace("data-buy-cta disabled", 'data-buy-cta data-buy-cta-class="btn btn-own" disabled'))
        self.assertEqual(self.audit_text()[0], [])

        shop["skus"]["book-1"]["ctaClass"] = "btn btn-own"
        self.make_site(shop)
        self.assertEqual(self.audit_text()[0], [])

    def test_empty_cta_is_an_error(self) -> None:
        shop = _shop()
        shop["skus"]["book-1"]["cta"] = ""
        self.make_site(shop)
        errors, _ = self.audit_text()
        self.assertTrue(any("'book-1' has an empty cta" in e for e in errors), errors)

        self.make_site(shop, html=SAMPLE_HTML.replace("data-buy-cta disabled", 'data-buy-cta data-in-stock-text="Buy now" disabled'))
        self.assertEqual(self.audit_text()[0], [])

    def test_unchecked_parity_is_a_visible_warning(self) -> None:
        html = SAMPLE_HTML.replace('class="buy-price"', 'class="price"').replace('class="buy-ship"', 'class="ship"')
        shop = _shop()
        shop["skus"]["book-1"]["customer_ship"] = 9.0
        self.make_site(shop, html=html)
        rep = audit_shop(self.root)
        self.assertTrue(rep.ok, rep.errors)
        joined = "\n".join(rep.warnings)
        self.assertIn("SKU 'book-1' price parity NOT CHECKED: the card has no .buy-price", joined)
        self.assertIn("SKU 'book-1' shipping parity NOT CHECKED: the card has no .buy-ship", joined)
        self.assertIn("price parity NOT CHECKED", audit_module.format_audit_summary(rep))

        self.make_site(html=SAMPLE_HTML.replace('<span class="buy-price">$28</span>', '<span class="buy-price">Twenty-eight</span>'))
        self.assertIn("no price in its .buy-price", "\n".join(self.audit_text()[1]))

    def test_root_absolute_and_percent_encoded_downloads_resolve(self) -> None:
        html = SAMPLE_HTML.replace(
            '<a href="downloads/demo_book.pdf" download>Download PDF</a>',
            '<a href="/downloads/demo_book.pdf">A</a> <a href="downloads/demo%5Fbook.pdf?v=2#top">B</a> '
            '<a href="https://example.com/x.pdf">C</a> <a href="//cdn.example.com/y.pdf">D</a>',
        )
        self.make_site(html=html)
        rep = audit_shop(self.root)
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(rep.checked_pdfs, ["/downloads/demo_book.pdf", "downloads/demo%5Fbook.pdf"])

        self.make_site(html=html.replace("/downloads/demo_book.pdf", "/downloads/gone.pdf"))
        self.assertIn("index.html: broken download link -> /downloads/gone.pdf", self.audit_text()[0])

    def _two_sku_shop(self) -> dict:
        shop = _shop()
        shop["skus"]["book-2"] = dict(shop["skus"]["book-1"], title="Second", payment_link="https://buy.stripe.com/test_demo_link_002")
        return shop

    def _card(self, sku: str, open_tag: str = '<article class="buy-card" data-sku="%s">', close_tag: str = "</article>", extra: str = "") -> str:
        return (
            (open_tag % sku) + extra
            + '<span class="buy-status-pill">Out of Stock</span><span class="buy-price">$28</span>'
            + '<span class="buy-ship">+ $6 flat U.S. shipping</span><button data-buy-cta disabled>Out of Stock</button>'
            + close_tag
        )

    def _page(self, cards: str) -> str:
        return (
            '<!DOCTYPE html><html><body><a href="downloads/demo_book.pdf" download>PDF</a>'
            f"<p><span data-buy-status-copy>Out.</span></p>{cards}</body></html>"
        )

    def test_unclosed_paragraph_does_not_hide_later_cards(self) -> None:
        cards = self._card("book-1", extra="<p>An unclosed paragraph<p>and another <em>with an unclosed em") + self._card("book-2")
        self.make_site(self._two_sku_shop(), html=self._page(cards))
        rep = audit_shop(self.root)
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(rep.html_skus, ["book-1", "book-2"])
        self.assertFalse(any("NOT CHECKED" in w for w in rep.warnings), rep.warnings)

    def test_cards_as_list_items_and_table_rows_without_end_tags(self) -> None:
        for wrap_open, card_open, wrap_close in (
            ("<ul>", '<li data-sku="%s">', "</ul>"),
            ("<table>", '<tr data-sku="%s"><td>', "</table>"),
            ("<dl>", '<dd data-sku="%s">', "</dl>"),
        ):
            cards = wrap_open + self._card("book-1", open_tag=card_open, close_tag="") + self._card("book-2", open_tag=card_open, close_tag="") + wrap_close
            self.make_site(self._two_sku_shop(), html=self._page(cards))
            rep = audit_shop(self.root)
            self.assertTrue(rep.ok, (card_open, rep.errors))
            self.assertEqual(rep.html_skus, ["book-1", "book-2"], card_open)

    def test_nested_lists_and_tables_inside_a_card_do_not_end_it(self) -> None:
        inner = "<ul><li>32 pages<li>Hardcover</ul><table><tr><td>8.5 in<td>8.5 in<tr><td>matte</table>"
        cards = "<ul>" + self._card("book-1", open_tag='<li data-sku="%s">', close_tag="", extra=inner) + self._card("book-2", open_tag='<li data-sku="%s">', close_tag="") + "</ul>"
        self.make_site(self._two_sku_shop(), html=self._page(cards))
        rep = audit_shop(self.root)
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(rep.html_skus, ["book-1", "book-2"])
        self.assertFalse(any("NOT CHECKED" in w or "missing" in w and "status-pill" in w for w in rep.warnings), rep.warnings)

    def test_price_of_one_card_is_not_read_into_the_next(self) -> None:
        cards = self._card("book-1", extra="<p>stray") + self._card("book-2").replace("$28", "$31")
        self.make_site(self._two_sku_shop(), html=self._page(cards))
        errors, _ = self.audit_text()
        self.assertEqual([e for e in errors if "book-1" in e], [])
        self.assertTrue(any("SKU 'book-2' HTML price $31" in e for e in errors), errors)

    def test_handwritten_shop_js_without_shop_json_is_audited(self) -> None:
        self.make_site(sync=False)
        os.remove(self.shop_json)
        self.write_js(HANDWRITTEN_JS % "false")
        rep = audit_shop(self.root)
        self.assertTrue(rep.ok, rep.errors)
        self.assertIsNone(rep.economics)

        self.write_js((HANDWRITTEN_JS % "true").replace("https://buy.stripe.com/test_demo_link_001", "https://example.com/pay"))
        errors, _ = self.audit_text()
        self.assertTrue(any("in stock but its payment link is not" in e for e in errors), errors)

    def test_cli_commands_and_skill_frontmatter(self) -> None:
        self.make_site(_shop(costs=COSTS))

        p_sync = _cli("sync", self.shop_json, "--check", "--json")
        self.assertEqual(p_sync.returncode, 0, p_sync.stderr)
        self.assertTrue(json.loads(p_sync.stdout)["in_sync"])

        p_econ = _cli("economics", self.shop_json, "--json")
        self.assertEqual(p_econ.returncode, 0, p_econ.stderr)
        self.assertTrue(json.loads(p_econ.stdout)["ok"])

        p_audit = _cli("audit", self.root, "--json")
        self.assertEqual(p_audit.returncode, 0, p_audit.stderr)
        self.assertTrue(json.loads(p_audit.stdout)["ok"])

        text = (MODULE_ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"))
        frontmatter = text.split("---\n", 2)[1].splitlines()
        self.assertEqual([line.split(":", 1)[0] for line in frontmatter], ["name", "description"])
        description = frontmatter[1].split(":", 1)[1].strip()
        self.assertLessEqual(len(description), 310)
        self.assertNotIn("--live", text)


if __name__ == "__main__":
    unittest.main()
