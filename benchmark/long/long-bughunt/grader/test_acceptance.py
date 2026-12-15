import random
import tempfile
import unittest
from datetime import date

from inventory.app import build_app
from inventory.settings import Settings

TODAY = date(2026, 3, 2)
SHOPS = (("EUR", "ES"), ("JPY", "JP"), ("KWD", "BH"))


class ReconciliationTests(unittest.TestCase):
    def shop(self, currency, region, prices):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        app = build_app(folder.name, Settings(currency=currency, tax_region=region))
        for index, price in enumerate(prices):
            category = "food" if index % 2 else "standard"
            app.catalog.add_product(f"P{index}", f"Product {index}", price, category, stock=100000)
        return app, app.customers.add("Ada", "ada@example.invalid").id

    def assert_reconciles(self, app, orders, quotes):
        summary = app.reports.sales_summary()
        self.assertEqual(summary.gross, sum(order.subtotal for order in orders))
        self.assertEqual(summary.discount, sum(order.discount_total for order in orders))
        self.assertEqual(summary.net, sum(order.subtotal - order.discount_total for order in orders))
        self.assertEqual(summary.tax, sum(order.tax_total for order in orders))
        self.assertEqual(summary.shipping, sum(order.shipping for order in orders))
        self.assertEqual(summary.total, sum(order.total for order in orders))
        products, categories = {}, {}
        for quote in quotes:
            for priced in quote.lines:
                products[priced.line.sku] = products.get(priced.line.sku, 0) + priced.net
                categories[priced.line.category] = categories.get(priced.line.category, 0) + priced.net
        self.assertEqual({sku: row["net"] for sku, row in summary.by_product.items()}, products)
        self.assertEqual(summary.by_category, categories)

    def sell(self, app, customer, items, coupon=None):
        quote = app.pricing.quote(app.customers.get(customer), items, coupon, TODAY)
        return app.orders.place(customer, items, coupon_code=coupon, today=TODAY), quote

    def test_a_volume_discount_that_ends_in_half_a_unit(self):
        for currency, region in SHOPS:
            with self.subTest(currency=currency):
                app, customer = self.shop(currency, region, [25])
                order, quote = self.sell(app, customer, [("P0", 10)])
                self.assertEqual((order.subtotal, order.discount_total), (250, 13))
                self.assert_reconciles(app, [order], [quote])

    def test_a_coupon_shared_between_several_lines(self):
        for currency, region in SHOPS:
            with self.subTest(currency=currency):
                app, customer = self.shop(currency, region, [333, 333, 333])
                app.coupons.add("TEN", 10)
                order, quote = self.sell(app, customer, [("P0", 1), ("P1", 1), ("P2", 1)], "TEN")
                self.assertEqual((order.subtotal, order.discount_total), (999, 100))
                self.assert_reconciles(app, [order], [quote])

    def test_charges_are_unchanged(self):
        app, customer = self.shop("EUR", "ES", [333, 333, 333])
        app.coupons.add("TEN", 10)
        order, _ = self.sell(app, customer, [("P0", 1), ("P1", 1), ("P2", 1)], "TEN")
        self.assertEqual([order.subtotal, order.discount_total, order.tax_total], [999, 100, 156])

    def test_many_mixed_orders(self):
        for currency, region in SHOPS:
            with self.subTest(currency=currency):
                generator = random.Random(7)
                app, customer = self.shop(currency, region, [generator.randrange(1, 997) for _ in range(5)])
                app.coupons.add("SEVEN", 7)
                app.coupons.add("HALF", 45)
                sales = []
                for _ in range(25):
                    skus = generator.sample(range(5), generator.randrange(1, 5))
                    items = [(f"P{index}", generator.choice((1, 3, 11, 53))) for index in skus]
                    sales.append(self.sell(app, customer, items, generator.choice((None, "SEVEN", "HALF"))))
                self.assert_reconciles(app, [order for order, _ in sales], [quote for _, quote in sales])


if __name__ == "__main__":
    unittest.main()
