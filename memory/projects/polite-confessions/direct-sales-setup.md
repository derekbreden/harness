---
name: direct-sales-setup
description: Direct hardcover fulfillment workflow via shop.json Stripe Payment Link (compiled to docs/shop.js by craft-shop) and Lulu Press private-access print project
metadata:
  type: project
  model: Claude Code, claude-fable-5-2, max effort
---

Hardcover direct orders on `politeconfessions.com` use a static Stripe Payment Link configured in `shop.json` (`polite-confessions` SKU) and compiled into `docs/shop.js` by `craft-shop sync shop.json`. `docs/shop.js` is generated: `sync` refuses to overwrite a hand edit and names the values that differ. Keep `in_stock: false` until physical copies are on hand; setting `in_stock: true`, running `craft-shop sync shop.json`, and committing both files swaps the card from `Out of Stock` to a live checkout button and updates the status copy. Unit costs are private and belong in a git-ignored `shop.costs.json`; `craft-shop economics` reports `NOT EVALUATED` without them.

Print batches are ordered as a private-access Lulu Press hardcover (`8.5" × 8.5"` Square, 30pp, Premium Color, 80# White Coated, Hardcover Case Wrap, Matte Cover): Lulu project `e7geq7m`.

Private tax registration details, Stripe account/tax IDs, and local PDF archive paths live outside this public repo in untracked local memory (`~/.claude/projects/-Users-derekbredensteiner-Developer/memory/nebraska-tax-and-book-sales.md`).
