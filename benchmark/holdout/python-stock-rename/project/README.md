# inventory

Tracks stock levels by SKU.

- `inventory.get_stock(sku)` returns the units on hand, or 0 for an unknown SKU.
- `reorder.needs_reorder(sku)` is true when `get_stock(sku)` is below the reorder point.
- `report.stock_report(skus)` prints one `<sku>: <units>` line per SKU.
