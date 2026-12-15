"""Price an order before it is placed."""

from dataclasses import dataclass, field
from datetime import date
from typing import List, Optional

from .currency import allocate, percentage
from .discounts import line_percent
from .errors import ValidationError
from .models import OrderLine
from .settings import get_settings
from .taxes import rate_for, tax_on


@dataclass
class PricedLine:
    """A line with every amount the customer is charged for it."""

    line: OrderLine
    discount: int
    net: int
    tax: int


@dataclass
class Quote:
    """The merchandise part of an order; shipping is added when it is placed."""

    currency: str
    tax_region: str
    lines: List[PricedLine] = field(default_factory=list)
    coupon_code: Optional[str] = None
    coupon_percent: int = 0

    @property
    def subtotal(self):
        return sum(item.line.gross for item in self.lines)

    @property
    def discount_total(self):
        return sum(item.discount for item in self.lines)

    @property
    def merchandise_total(self):
        return sum(item.net for item in self.lines)

    @property
    def tax_total(self):
        return sum(item.tax for item in self.lines)


def price_lines(lines, coupon_percent=0):
    """Amounts charged for the lines of one order.

    Both quotes and reports use this, so that they round the same way. The
    coupon is rounded once on the order and then shared out between the lines.
    """
    discounts = [percentage(line.gross, line.discount_percent) for line in lines]
    after_line = [line.gross - discount for line, discount in zip(lines, discounts)]
    shares = allocate(percentage(sum(after_line), coupon_percent), after_line)
    return [
        PricedLine(line, discount + share, amount - share, tax_on(amount - share, line.tax_rate))
        for line, discount, amount, share in zip(lines, discounts, after_line, shares)
    ]


class PricingEngine:
    """Apply prices, discounts and taxes to a list of items."""

    def __init__(self, catalog, coupons):
        self.catalog = catalog
        self.coupons = coupons

    def quote(self, customer, items, coupon_code=None, today=None):
        """Price ``items``, a list of ``(sku, quantity)`` pairs."""
        settings = get_settings()
        today = today or date.today()
        lines = [self._line(customer, sku, quantity, settings.tax_region) for sku, quantity in items]
        quote = Quote(settings.currency, settings.tax_region)
        if coupon_code:
            discounted = sum(item.net for item in price_lines(lines))
            coupon = self.coupons.validate(coupon_code, discounted, today)
            quote.coupon_code = coupon.code
            quote.coupon_percent = coupon.percent
        quote.lines = price_lines(lines, quote.coupon_percent)
        return quote

    def _line(self, customer, sku, quantity, region):
        if type(quantity) is not int or quantity <= 0:
            raise ValidationError("quantity must be a positive whole number")
        product = self.catalog.get(sku)
        if not product.active:
            raise ValidationError(f"{sku} is no longer sold")
        return OrderLine(
            sku=product.sku,
            name=product.name,
            category=product.category,
            unit_price=product.price,
            quantity=quantity,
            discount_percent=line_percent(quantity, customer.tier),
            tax_rate=rate_for(region, product.category),
        )
