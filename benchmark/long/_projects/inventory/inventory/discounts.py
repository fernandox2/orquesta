"""Line discounts and order coupons.

A line gets the better of its volume discount and the customer's tier
discount; they do not add up. A coupon then applies to the whole order.
"""

from datetime import date

from .errors import CouponError, ValidationError
from .models import Coupon

VOLUME_BREAKS = ((50, 10), (10, 5))
TIER_PERCENT = {"standard": 0, "silver": 3, "gold": 5}
MAX_COUPON_PERCENT = 90


def volume_percent(quantity):
    """Discount earned by ordering many units of one product."""
    for minimum, percent in VOLUME_BREAKS:
        if quantity >= minimum:
            return percent
    return 0


def line_percent(quantity, tier):
    """Discount that applies to one order line."""
    return max(volume_percent(quantity), TIER_PERCENT.get(tier, 0))


class CouponBook:
    """The coupons the shop has issued."""

    def __init__(self, store):
        self.store = store

    def add(self, code, percent, min_subtotal=0, expires_on=None):
        """Issue a coupon. Codes are not case sensitive."""
        code = code.strip().upper()
        if not code:
            raise ValidationError("a coupon code is required")
        if type(percent) is not int or not 1 <= percent <= MAX_COUPON_PERCENT:
            raise ValidationError(f"a coupon takes from 1 to {MAX_COUPON_PERCENT} per cent off")
        if min_subtotal < 0:
            raise ValidationError("the minimum subtotal cannot be negative")
        if expires_on is not None:
            try:
                date.fromisoformat(expires_on)
            except ValueError:
                raise ValidationError(f"not a date: {expires_on}")
        if self.store.get("coupons", code) is not None:
            raise ValidationError(f"coupon {code} already exists")
        coupon = Coupon(code, percent, min_subtotal, expires_on)
        self.store.put("coupons", code, coupon.to_dict())
        return coupon

    def get(self, code):
        """Return the coupon or raise CouponError."""
        data = self.store.get("coupons", code.strip().upper())
        if data is None:
            raise CouponError(f"unknown coupon: {code}")
        return Coupon.from_dict(data)

    def validate(self, code, subtotal, today):
        """Return the coupon if it applies to an order of ``subtotal``."""
        coupon = self.get(code)
        if coupon.expires_on is not None and today > date.fromisoformat(coupon.expires_on):
            raise CouponError(f"coupon {coupon.code} expired on {coupon.expires_on}")
        if subtotal < coupon.min_subtotal:
            raise CouponError(f"coupon {coupon.code} needs a larger order")
        return coupon
