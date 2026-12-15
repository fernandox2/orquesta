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
        discounts = [percentage(line.gross, line.discount_percent) for line in lines]
        after_line = [line.gross - discount for line, discount in zip(lines, discounts)]
        quote = Quote(settings.currency, settings.tax_region)
        shares = [0 for _ in lines]
        if coupon_code:
            coupon = self.coupons.validate(coupon_code, sum(after_line), today)
            quote.coupon_code = coupon.code
            quote.coupon_percent = coupon.percent
            # The coupon is rounded once on the order and then shared out between the lines.
            shares = allocate(percentage(sum(after_line), coupon.percent), after_line)
        for line, discount, amount, share in zip(lines, discounts, after_line, shares):
            net = amount - share
            quote.lines.append(PricedLine(line, discount + share, net, tax_on(net, line.tax_rate)))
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
