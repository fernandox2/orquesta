"""Sales and stock reports.

Sales cover every order that was not cancelled, in the store's currency.
"""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Dict

from .currency import format_amount, format_money, percentage, round_minor
from .models import ORDER_CANCELLED, Order
from .settings import get_settings


@dataclass
class SalesSummary:
    """Totals of a period, in minor units."""

    currency: str
    orders: int = 0
    units: int = 0
    gross: int = 0
    discount: int = 0
    net: int = 0
    tax: int = 0
    shipping: int = 0
    total: int = 0
    refunded: int = 0
    by_product: Dict[str, Dict[str, int]] = field(default_factory=dict)
    bundles: Dict[str, Dict[str, int]] = field(default_factory=dict)
    by_category: Dict[str, int] = field(default_factory=dict)


def _line_amounts(order, line):
    """Net and tax of a stored line."""
    factor = Decimal(100 - line.discount_percent) / 100 * Decimal(100 - order.coupon_percent) / 100
    net = round_minor(Decimal(line.gross) * factor)
    return net, percentage(net, line.tax_rate)


class ReportService:
    """Read-only views over orders and stock."""

    def __init__(self, store, catalog):
        self.store = store
        self.catalog = catalog

    def sales_summary(self, since=None, until=None):
        """Totals for orders placed from ``since`` to ``until``, both included."""
        summary = SalesSummary(currency=get_settings().currency)
        bundles = {product.sku for product in self.catalog.find(include_inactive=True) if product.is_bundle}
        for order in self._sales(since, until):
            summary.orders += 1
            summary.shipping += order.shipping
            summary.refunded += order.refunded
            for line in order.lines:
                net, tax = _line_amounts(order, line)
                summary.units += line.quantity
                summary.gross += line.gross
                summary.discount += line.gross - net
                summary.net += net
                summary.tax += tax
                table = summary.bundles if line.sku in bundles else summary.by_product
                row = table.setdefault(line.sku, {"quantity": 0, "net": 0})
                row["quantity"] += line.quantity
                row["net"] += net
                summary.by_category[line.category] = summary.by_category.get(line.category, 0) + net
        summary.total = summary.net + summary.tax + summary.shipping
        return summary

    def customer_totals(self, since=None, until=None):
        """What each customer was charged."""
        totals = {}
        for order in self._sales(since, until):
            totals[order.customer_id] = totals.get(order.customer_id, 0) + order.total
        return totals

    def stock_report(self):
        """Stock of every active product, the ones running low and the bundles."""
        products, bundles = [], []
        for product in self.catalog.find():
            if product.is_bundle:
                bundles.append({
                    "sku": product.sku,
                    "name": product.name,
                    "available": self.catalog.available(product.sku),
                })
            else:
                products.append({
                    "sku": product.sku,
                    "name": product.name,
                    "stock": product.stock,
                    "reserved": product.reserved,
                    "available": product.available,
                })
        threshold = get_settings().low_stock_threshold
        return {
            "products": products,
            "bundles": bundles,
            "low_stock": [product.sku for product in self.catalog.low_stock(threshold)],
        }

    def _sales(self, since, until):
        currency = get_settings().currency
        for data in self.store.all("orders"):
            order = Order.from_dict(data)
            if order.status == ORDER_CANCELLED or order.currency != currency:
                continue
            if since is not None and order.placed_on < since.isoformat():
                continue
            if until is not None and order.placed_on > until.isoformat():
                continue
            yield order


def format_summary(summary):
    """Render a sales summary for the terminal."""
    lines = [
        f"orders: {summary.orders}",
        f"units: {summary.units}",
    ]
    for name in ("gross", "discount", "net", "tax", "shipping", "total", "refunded"):
        lines.append(f"{name}: {format_money(getattr(summary, name), summary.currency)}")
    for heading, table in (("by product:", summary.by_product), ("bundles:", summary.bundles)):
        if table:
            lines.append(heading)
            for sku, row in sorted(table.items()):
                lines.append(f"  {sku} x{row['quantity']} {format_money(row['net'], summary.currency)}")
    return "\n".join(lines)


def sales_csv(summary):
    """One CSV row per product or bundle sold."""
    rows = ["sku,quantity,net"]
    for sku, row in sorted({**summary.by_product, **summary.bundles}.items()):
        rows.append(f"{sku},{row['quantity']},{format_amount(row['net'], summary.currency)}")
    return "\n".join(rows)
