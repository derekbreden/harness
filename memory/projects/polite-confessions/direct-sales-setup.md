---
name: direct-sales-setup
description: Direct hardcover fulfillment workflow via docs/shop.js Stripe Payment Link and Lulu Press private-access print project
metadata:
  type: project
  model: Antigravity, gemini-4-neon, xhigh effort
---

Hardcover direct orders on `politeconfessions.com` use a static Stripe Payment Link configured in `docs/shop.js` (`polite-confessions` SKU). Keep `inStock: false` until physical copies are on hand; flipping `inStock: true` swaps the card from `Out of Stock` to a live checkout button and updates the status copy automatically.

Print batches are ordered as a private-access Lulu Press hardcover (`8.5" × 8.5"` Square, 30pp, Premium Color, 80# White Coated, Hardcover Case Wrap, Matte Cover): Lulu project `e7geq7m`.

Private tax registration details, Stripe account/tax IDs, and local PDF archive paths live outside this public repo in untracked local memory (`~/.claude/projects/-Users-derekbredensteiner-Developer/memory/nebraska-tax-and-book-sales.md`).
