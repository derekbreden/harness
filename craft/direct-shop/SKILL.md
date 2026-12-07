---
name: direct-shop
description: Manage static Stripe Payment Link book storefronts with craft-shop. Use when defining shop.json catalogs, checking landed unit economics and net margins, compiling static docs/shop.js, auditing HTML SKU/price/PDF parity, or safely flipping in-stock status.
---

# Direct Shop

Zero-dependency static storefront toolchain (`craft-shop`, `shop_runtime.js`, `harness_shop`) for direct-fulfilled books on GitHub Pages using Stripe Payment Links.

## Architecture

- **`shop.json`** (repo root): single source of truth holding SKU metadata, Stripe Payment Links, runtime copy/CSS class settings, and private landed unit costs (`print_cost`, `inbound_ship`, `packaging`, `outbound_ship`, `min_margin_pct`).
- **`docs/shop.js`** (compiled artifact): generated deterministically by `craft-shop sync` from `shop.json` + `runtime/shop_runtime.js`. Never includes internal cost or margin fields.
- **HTML contract**: every product card carries `data-sku="<sku>"`, `.buy-status-pill`, `.buy-price`, and `[data-buy-cta]` (optional `data-buy-cta-class` and `data-in-stock-text` overrides); page-level copy uses `[data-buy-status-copy]`, `[data-buy-status-note]`, `[data-buy-footnote-lead]`, and `[data-buy-lulu-lead]`.

## Multi-Pass Stock-Flip & Launch Workflow

### Pass 1: Verify Unit Economics Before Pricing or Printing
1. Record actual per-unit `print_cost`, `inbound_ship`, `packaging`, `outbound_ship`, `retail_price`, and `customer_ship` in `shop.json`.
2. Run the landed-economics gate (includes Stripe `2.9% + $0.30` on `retail_price + customer_ship`):

```sh
craft-shop economics shop.json
```

3. Fix any SKU with negative gross profit or net margin below `min_margin_pct` before generating Stripe Payment Links.

### Pass 2: Compile Static `docs/shop.js`
1. Paste each verified `https://buy.stripe.com/...` URL into `shop.json` and set `in_stock` (`true` only once physical inventory is in hand and inspected).
2. Compile `docs/shop.js`:

```sh
craft-shop sync shop.json
```

### Pass 3: Run Full Pre-Publish Audit
Run both offline parity checks and live Stripe endpoint verification before pushing:

```sh
craft-shop sync shop.json --check
craft-shop audit . --live
```

## Falsifiable Verification Gates

Every storefront edit or stock flip must pass all five checks with exit code `0`:

- **Compiled sync**: `craft-shop sync shop.json --check` confirms `docs/shop.js` matches `shop.json` + `shop_runtime.js` byte-for-byte with zero internal cost fields exposed.
- **Unit economics**: `craft-shop economics shop.json` confirms positive gross profit and `net_margin_pct >= min_margin_pct` on every SKU.
- **Bidirectional SKU & price parity**: `craft-shop audit` confirms every `[data-sku]` in `docs/*.html` exists in the catalog, every catalog SKU has a rendered card with `[data-buy-cta]`, and HTML `.buy-price` / `.buy-ship` match catalog `cta`, `retail_price`, and `customer_ship`.
- **Zero broken downloads**: every local `.pdf` / `download` link in `docs/*.html` resolves to a non-empty file on disk.
- **Live Stripe links**: `craft-shop audit . --live` confirms every `https://buy.stripe.com/...` URL returns HTTP `2xx` before flipping `in_stock: true`.
