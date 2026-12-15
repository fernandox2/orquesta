from datetime import date

from inventory.errors import CouponError
from tests.support import TODAY, AppCase


class PricingTests(AppCase):
    def test_volume_discount_and_tax(self):
        quote = self.app.pricing.quote(self.customer, [("MUG", 10)])
        self.assertEqual(
            (quote.subtotal, quote.discount_total, quote.merchandise_total, quote.tax_total),
            (10000, 500, 9500, 1995),
        )

    def test_coupon_applies_to_the_order(self):
        self.app.coupons.add("spring", 10)
        quote = self.app.pricing.quote(self.customer, [("MUG", 2)], "SPRING", TODAY)
        self.assertEqual((quote.discount_total, quote.merchandise_total, quote.tax_total), (200, 1800, 378))

    def test_an_expired_coupon_is_refused(self):
        self.app.coupons.add("old", 10, expires_on="2026-01-31")
        with self.assertRaises(CouponError):
            self.app.pricing.quote(self.customer, [("MUG", 1)], "OLD", date(2026, 2, 1))

    def test_books_pay_the_reduced_rate(self):
        quote = self.app.pricing.quote(self.customer, [("BOOK", 1)])
        self.assertEqual(quote.tax_total, 80)
