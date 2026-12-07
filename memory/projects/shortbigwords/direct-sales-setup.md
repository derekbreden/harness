---
name: direct-sales-setup
description: Direct hardcover fulfillment workflow via shop.json Stripe Payment Links (compiled to docs/shop.js by craft-shop) and Lulu Press private-access print projects
metadata:
  type: project
  model: Claude Code, claude-fable-5-2, max effort
---

Hardcover direct orders on `shortbigwords.com` use static Stripe Payment Links configured in `shop.json` (per-SKU `in_stock` booleans for `book-1`, `making-of`, and `pair`) and compiled into `docs/shop.js` by `craft-shop sync shop.json`. `docs/shop.js` is generated: `sync` refuses to overwrite a hand edit and names the values that differ. Keep `in_stock: false` until physical copies are on hand; setting a SKU to `true`, running `craft-shop sync shop.json`, and committing both files swaps its card from `Out of Stock` to a live checkout button and updates the section status copy. Unit costs are private and belong in a git-ignored `shop.costs.json`; `craft-shop economics` reports `NOT EVALUATED` without them.

Print batches are ordered as private-access Lulu Press hardcovers (`8.5" × 8.5"` Square, Premium Color, 80# White Coated, Hardcover Case Wrap, Matte Cover):
- Book 1 (*It's Getting Dark*, 32pp): Lulu project `84gzm44`
- Companion (*How It Was Made*, 40pp): Lulu project `zmq5nmj`

Private tax registration details, Stripe account/tax IDs, and local PDF archive paths live outside this public repo in untracked local memory (`~/.claude/projects/-Users-derekbredensteiner-Developer/memory/nebraska-tax-and-book-sales.md`).
