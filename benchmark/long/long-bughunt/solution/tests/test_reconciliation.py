from tests.support import AppCase


class ReconciliationTests(AppCase):
    def test_report_rounds_like_the_order(self):
        self.app.catalog.add_product("PIN", "Pin", 25, stock=10)
        order = self.place(("PIN", 10))
        summary = self.app.reports.sales_summary()
        self.assertEqual((summary.net, summary.total), (order.subtotal - order.discount_total, order.total))
