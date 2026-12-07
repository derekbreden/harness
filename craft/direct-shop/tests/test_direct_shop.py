"""Automated unit and integration tests for harness_shop and craft-shop."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from harness_shop import (
    audit_shop,
    evaluate_economics,
    parse_shop_js_catalog,
    render_shop_js,
    sync_shop,
)

MODULE_ROOT = Path(__file__).resolve().parent.parent
CRAFT_SHOP_BIN = str(MODULE_ROOT / "craft-shop")
DEV_ROOT = Path.home() / "Developer"


def _sample_shop_data(*, in_stock: bool = False, print_cost: float = 10.50, min_margin_pct: float = 15.0) -> dict:
    return {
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
        "economics": {
            "stripe_pct": 0.029,
            "stripe_fixed": 0.30,
            "min_margin_pct": min_margin_pct,
        },
        "skus": {
            "book-1": {
                "title": "Demo Hardcover",
                "in_stock": in_stock,
                "payment_link": "https://buy.stripe.com/test_demo_link_001",
                "cta": "Buy Hardcover — $28",
                "retail_price": 28.00,
                "customer_ship": 6.00,
                "costs": {
                    "print_cost": print_cost,
                    "inbound_ship": 1.25,
                    "packaging": 1.50,
                    "outbound_ship": 4.63,
                },
            }
        },
    }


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


class TestEconomics(unittest.TestCase):
    def test_profitable_sku_math(self) -> None:
        rep = evaluate_economics(_sample_shop_data(print_cost=10.50, min_margin_pct=20.0))
        self.assertTrue(rep.ok, rep.errors)
        sku = rep.skus[0]
        # Revenue = 28 + 6 = 34; Stripe = round(34 * 0.029 + 0.30, 2) = 1.29
        self.assertEqual(sku.gross_revenue, 34.00)
        self.assertEqual(sku.stripe_fee, 1.29)
        # Total cost = 10.50 + 1.25 + 1.50 + 4.63 + 1.29 = 19.17
        self.assertEqual(sku.total_cost, 19.17)
        self.assertEqual(sku.gross_profit, 14.83)
        self.assertAlmostEqual(sku.net_margin_pct, 43.62, places=2)

    def test_underwater_sku_fails(self) -> None:
        rep = evaluate_economics(_sample_shop_data(print_cost=30.00, min_margin_pct=0.0))
        self.assertFalse(rep.ok)
        self.assertFalse(rep.skus[0].ok)
        self.assertLess(rep.skus[0].gross_profit, 0.0)
        self.assertTrue(any("negative profit" in e for e in rep.errors))

    def test_below_min_margin_fails(self) -> None:
        rep = evaluate_economics(_sample_shop_data(print_cost=24.00, min_margin_pct=20.0))
        self.assertFalse(rep.ok)
        self.assertGreater(rep.skus[0].gross_profit, 0.0)
        self.assertTrue(any("margin" in e for e in rep.errors))


class TestSyncAndRuntime(unittest.TestCase):
    def test_sync_is_deterministic_and_omits_internal_costs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            shop_json = os.path.join(td, "shop.json")
            with open(shop_json, "w", encoding="utf-8") as fh:
                json.dump(_sample_shop_data(), fh)

            # --check fails before sync.
            pre = sync_shop(shop_json, check=True)
            self.assertFalse(pre.in_sync)

            res = sync_shop(shop_json)
            self.assertTrue(res.in_sync)
            self.assertTrue(res.wrote)
            self.assertGreater(res.bytes_written, 100)

            js_text = Path(res.output_js).read_text(encoding="utf-8")
            # Internal landed-cost keys must never leak into public static shop.js.
            for secret_key in ("print_cost", "inbound_ship", "packaging", "outbound_ship", "min_margin_pct"):
                self.assertNotIn(secret_key, js_text)

            parsed = parse_shop_js_catalog(js_text)
            self.assertEqual(parsed["book-1"]["cta"], "Buy Hardcover — $28")

            # Re-running check passes; mutating shop.js breaks check.
            self.assertTrue(sync_shop(shop_json, check=True).in_sync)
            with open(res.output_js, "a", encoding="utf-8") as fh:
                fh.write("// drift\n")
            self.assertFalse(sync_shop(shop_json, check=True).in_sync)

    @unittest.skipUnless(shutil.which("node"), "node runtime not installed")
    def test_static_runtime_js_dom_transitions_in_node(self) -> None:
        js_in_stock = render_shop_js(_sample_shop_data(in_stock=True))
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
        self.assertEqual(out["linkHref"], "https://buy.stripe.com/test_demo_link_001")
        self.assertEqual(out["linkClass"], "btn btn-custom")
        self.assertEqual(out["linkText"], "Buy Hardcover — $28")
        self.assertEqual(out["linkRel"], "noopener noreferrer")


class TestAuditFixturesAndCli(unittest.TestCase):
    def _make_fixture_repo(self, root: str, *, shop_data: dict | None = None, html: str = SAMPLE_HTML) -> str:
        docs = os.path.join(root, "docs")
        os.makedirs(os.path.join(docs, "downloads"), exist_ok=True)
        with open(os.path.join(docs, "downloads", "demo_book.pdf"), "wb") as fh:
            fh.write(b"%PDF-1.7\n%%EOF\n")
        with open(os.path.join(docs, "index.html"), "w", encoding="utf-8") as fh:
            fh.write(html)
        shop_json = os.path.join(root, "shop.json")
        with open(shop_json, "w", encoding="utf-8") as fh:
            json.dump(shop_data or _sample_shop_data(), fh)
        sync_shop(shop_json)
        return root

    def test_clean_fixture_passes_audit_and_live_check(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self._make_fixture_repo(td)
            rep = audit_shop(td, live=True, url_checker=lambda url: (True, 200, "ok"))
            self.assertTrue(rep.ok, rep.errors)
            self.assertEqual(rep.catalog_skus, ["book-1"])
            self.assertEqual(rep.checked_pdfs, ["downloads/demo_book.pdf"])
            self.assertEqual(len(rep.live_links), 1)

            rep_bad_live = audit_shop(td, live=True, url_checker=lambda url: (False, 404, "HTTP 404: Not Found"))
            self.assertFalse(rep_bad_live.ok)
            self.assertTrue(any("Live Stripe link failed" in e for e in rep_bad_live.errors))

    def test_audit_catches_price_mismatch_dead_pdf_orphan_sku_and_underwater_cost(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bad_html = SAMPLE_HTML.replace("$28", "$32").replace("demo_book.pdf", "missing.pdf")
            bad_shop = _sample_shop_data(print_cost=35.00)
            bad_shop["skus"]["orphan-sku"] = {
                "in_stock": False,
                "payment_link": "https://buy.stripe.com/test_orphan",
                "cta": "Buy Orphan — $20",
                "retail_price": 20.0,
                "customer_ship": 6.0,
                "costs": {"print_cost": 5.0, "outbound_ship": 4.0},
            }
            self._make_fixture_repo(td, shop_data=bad_shop, html=bad_html)
            rep = audit_shop(td)
            self.assertFalse(rep.ok)
            joined = "\n".join(rep.errors)
            self.assertIn("broken download link", joined)
            self.assertIn("HTML price $32", joined)
            self.assertIn("orphan-sku", joined)
            self.assertIn("Economics:", joined)

    def test_cli_commands_and_skill_frontmatter(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self._make_fixture_repo(td)
            shop_json = os.path.join(td, "shop.json")

            p_sync = subprocess.run([CRAFT_SHOP_BIN, "sync", shop_json, "--check", "--json"], capture_output=True, text=True, check=True)
            self.assertTrue(json.loads(p_sync.stdout)["in_sync"])

            p_econ = subprocess.run([CRAFT_SHOP_BIN, "economics", shop_json, "--json"], capture_output=True, text=True, check=True)
            self.assertTrue(json.loads(p_econ.stdout)["ok"])

            p_audit = subprocess.run([CRAFT_SHOP_BIN, "audit", td, "--json"], capture_output=True, text=True, check=True)
            self.assertTrue(json.loads(p_audit.stdout)["ok"])

            # Underwater SKU returns non-zero from CLI.
            bad_json = os.path.join(td, "bad.json")
            with open(bad_json, "w", encoding="utf-8") as fh:
                json.dump(_sample_shop_data(print_cost=40.0), fh)
            p_fail = subprocess.run([CRAFT_SHOP_BIN, "economics", bad_json], capture_output=True, text=True)
            self.assertNotEqual(p_fail.returncode, 0)

        skill_path = MODULE_ROOT / "SKILL.md"
        if skill_path.exists():
            text = skill_path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---\n"))
            fm = text.split("---\n", 2)[1]
            desc_line = next(line for line in fm.splitlines() if line.startswith("description:"))
            desc = desc_line.split(":", 1)[1].strip().strip('"').strip("'")
            self.assertLessEqual(len(desc), 310)


class TestRealBookRepos(unittest.TestCase):
    @unittest.skipUnless((DEV_ROOT / "shortbigwords/docs/shop.js").exists(), "shortbigwords/docs not present")
    def test_audit_real_shortbigwords_docs(self) -> None:
        rep = audit_shop(DEV_ROOT / "shortbigwords/docs")
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(set(rep.catalog_skus), {"book-1", "making-of", "pair"})
        self.assertGreaterEqual(len(rep.checked_pdfs), 6)

    @unittest.skipUnless((DEV_ROOT / "polite-confessions/docs/shop.js").exists(), "polite-confessions/docs not present")
    def test_audit_real_polite_confessions_docs(self) -> None:
        rep = audit_shop(DEV_ROOT / "polite-confessions/docs")
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(rep.catalog_skus, ["polite-confessions"])
        self.assertEqual(len(rep.checked_pdfs), 3)


if __name__ == "__main__":
    unittest.main()
