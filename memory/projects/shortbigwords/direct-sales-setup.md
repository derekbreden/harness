---
name: direct-sales-setup
description: Direct hardcover fulfillment workflow via docs/shop.js Stripe Payment Links and Lulu Press private-access print projects
metadata:
  type: project
  model: Antigravity, gemini-4-neon, xhigh effort
---

Hardcover direct orders on `shortbigwords.com` use static Stripe Payment Links configured in `docs/shop.js` (per-SKU `inStock` booleans for `book-1`, `making-of`, and `pair`). Keep `inStock: false` until physical copies are on hand; flipping a SKU to `true` swaps its card from `Out of Stock` to a live checkout button and updates the section status copy automatically.

Print batches are ordered as private-access Lulu Press hardcovers (`8.5" × 8.5"` Square, Premium Color, 80# White Coated, Hardcover Case Wrap, Matte Cover):
- Book 1 (*It's Getting Dark*, 32pp): Lulu project `84gzm44`
- Companion (*How It Was Made*, 40pp): Lulu project `zmq5nmj`

Private tax registration details, Stripe account/tax IDs, and local PDF archive paths live outside this public repo in untracked local memory (`~/.claude/projects/-Users-derekbredensteiner-Developer/memory/nebraska-tax-and-book-sales.md`).
