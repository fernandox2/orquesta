from inventory.app import build_app
from inventory.settings import Settings
from tests.support import TODAY, AppCase

SHOPS = (("EUR", "ES"), ("JPY", "JP"), ("KWD", "BH"))
BASKET = [("P1", 1), ("P2", 1), ("P3", 1)]


class ReconciliationTests(AppCase):
    def coupon_order(self):
        for sku, category in (("P1", "standard"), ("P2", "food"), ("P3", "standard")):
            self.app.catalog.add_product(sku, sku, 333, category, stock=10)
        self.app.coupons.add("TEN", 10)
        return self.place(*BASKET, coupon_code="TEN")

    def test_report_rounds_a_line_discount_like_the_order(self):
        for currency, region in SHOPS:
            with self.subTest(currency=currency):
                app = build_app(f"{self.data_dir}/{currency}", Settings(currency=currency, tax_region=region))
                app.catalog.add_product("PIN", "Pin", 25, stock=10)
                customer = app.customers.add("Ada", "ada@example.invalid")
                order = app.orders.place(customer.id, [("PIN", 10)], today=TODAY)
                self.assertEqual((order.subtotal, order.discount_total), (250, 13))
                summary = app.reports.sales_summary()
                net = order.subtotal - order.discount_total
                self.assertEqual(
                    (summary.gross, summary.discount, summary.net, summary.tax, summary.total),
                    (order.subtotal, order.discount_total, net, order.tax_total, order.total),
                )
                self.assertEqual(summary.by_product, {"PIN": {"quantity": 10, "net": net}})
                self.assertEqual(summary.by_category, {"standard": net})

    def test_report_shares_a_coupon_like_the_order(self):
        order = self.coupon_order()
        summary = self.app.reports.sales_summary()
        self.assertEqual((summary.orders, summary.units), (1, 3))
        self.assertEqual((summary.gross, summary.shipping), (order.subtotal, order.shipping))

    def test_a_coupon_is_still_charged_once_per_order(self):
        order = self.coupon_order()
        self.assertEqual((order.subtotal, order.tax_total), (999, 156))
        self.assertEqual((order.discount_total, order.total), (100, 1505))
