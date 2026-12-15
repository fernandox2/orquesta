from inventory.reports import format_summary, sales_csv
from tests.support import AppCase


class ReportTests(AppCase):
    def test_summary_of_sales(self):
        self.place(("MUG", 10))
        self.place(("BOOK", 1))
        cancelled = self.place(("MUG", 1))
        self.app.orders.cancel(cancelled.id)
        summary = self.app.reports.sales_summary()
        self.assertEqual((summary.orders, summary.units, summary.net, summary.tax), (2, 11, 11500, 2075))
        self.assertEqual(summary.by_category, {"standard": 9500, "books": 2000})
        self.assertIn("net: EUR 115.00", format_summary(summary))
        self.assertIn("MUG,10,95.00", sales_csv(summary))

    def test_stock_report_lists_low_stock(self):
        report = self.app.reports.stock_report()
        self.assertEqual(report["low_stock"], ["BOOK"])
        self.assertEqual([row["sku"] for row in report["products"]], ["BOOK", "MUG"])
