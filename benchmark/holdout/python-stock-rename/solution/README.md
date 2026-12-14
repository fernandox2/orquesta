# inventory

Tracks stock levels by SKU.

- `inventory.stock_level(sku)` returns the units on hand, or 0 for an unknown SKU.
- `reorder.needs_reorder(sku)` is true when `stock_level(sku)` is below the reorder point.
- `report.stock_report(skus)` prints one `<sku>: <units>` line per SKU.
