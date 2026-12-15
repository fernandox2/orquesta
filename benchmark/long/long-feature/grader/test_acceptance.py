import io
import tempfile
import unittest
from datetime import date

from inventory.app import build_app
from inventory.cli import main
from inventory.errors import OutOfStockError, ValidationError
from inventory.settings import Settings

TODAY = date(2026, 3, 2)
SETTINGS = Settings(free_shipping_threshold=0)


class BundleTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data_dir = folder.name
        self.app = build_app(self.data_dir, SETTINGS)
        self.app.catalog.add_product("A", "Cup", 500, weight_grams=200, stock=10)
        self.app.catalog.add_product("B", "Pot", 900, weight_grams=1500, stock=3)
        self.app.catalog.add_bundle("KIT", "Tea kit", 1500, {"A": 2, "B": 1})
        self.customer = self.app.customers.add("Ada", "ada@example.invalid")

    def place(self, *items):
        return self.app.orders.place(self.customer.id, list(items), today=TODAY)

    def stock(self):
        return [(self.app.catalog.get(sku).stock, self.app.catalog.available(sku)) for sku in ("A", "B")]

    def test_availability_is_limited_by_the_scarcest_component(self):
        self.assertEqual(self.app.catalog.available("KIT"), 3)
        self.app.catalog.adjust("A", -5, "breakage")
        self.assertEqual(self.app.catalog.available("KIT"), 2)

    def test_orders_reserve_release_and_consume_components(self):
        cancelled = self.place(("KIT", 2))
        self.assertEqual(self.stock(), [(10, 6), (3, 1)])
        self.assertEqual(self.app.catalog.available("KIT"), 1)
        self.app.orders.cancel(cancelled.id)
        self.assertEqual(self.stock(), [(10, 10), (3, 3)])
        shipped = self.place(("KIT", 1), ("A", 1))
        self.app.orders.pay(shipped.id, "tok")
        self.app.orders.ship(shipped.id, "T1")
        self.assertEqual(self.stock(), [(7, 7), (2, 2)])

    def test_combined_demand_is_checked_before_reserving(self):
        self.place(("KIT", 2))
        with self.assertRaises(OutOfStockError):
            self.place(("KIT", 1), ("A", 5))
        with self.assertRaises(OutOfStockError):
            self.place(("A", 5), ("KIT", 1))
        self.assertEqual(self.stock(), [(10, 6), (3, 1)])

    def test_invalid_bundles_are_refused(self):
        invalid = [
            ("X", {}), ("X", {"A": 0}), ("X", {"A": 1.5}), ("X", {"NOPE": 1}), ("X", {"KIT": 1}),
            ("A", {"B": 1}), ("KIT", {"A": 1}),
        ]
        for sku, components in invalid:
            with self.subTest(sku=sku, components=components), self.assertRaises(ValidationError):
                self.app.catalog.add_bundle(sku, "Bad", 100, components)
        with self.assertRaises(ValidationError):
            self.app.catalog.receive("KIT", 1)
        with self.assertRaises(ValidationError):
            self.app.catalog.adjust("KIT", 1, "count")

    def test_a_bundle_weighs_its_components(self):
        bundle = self.place(("KIT", 1))
        loose = self.place(("A", 2), ("B", 1))
        self.assertEqual(bundle.shipping, loose.shipping)

    def test_bundles_survive_reopening_the_store(self):
        app = build_app(self.data_dir, SETTINGS)
        self.assertEqual(app.catalog.available("KIT"), 3)

    def test_reports_list_bundles_separately(self):
        self.place(("KIT", 1), ("A", 1))
        summary = self.app.reports.sales_summary()
        self.assertEqual(summary.bundles, {"KIT": {"quantity": 1, "net": 1500}})
        self.assertEqual(summary.by_product, {"A": {"quantity": 1, "net": 500}})
        self.assertEqual((summary.net, summary.by_category["bundles"]), (2000, 1500))
        report = self.app.reports.stock_report()
        self.assertEqual([(row["sku"], row["name"], row["available"]) for row in report["bundles"]],
                         [("KIT", "Tea kit", 2)])
        self.assertEqual([row["sku"] for row in report["products"]], ["A", "B"])
        self.assertNotIn("KIT", report["low_stock"])

    def test_the_command_line_creates_and_lists_bundles(self):
        def run(*argv):
            out, err = io.StringIO(), io.StringIO()
            code = main(["--data-dir", self.data_dir, "--currency", "EUR", *argv], out, err)
            self.assertEqual(code, 0, err.getvalue())
            return out.getvalue()

        run("add-bundle", "DUO", "Two cups", "9.00", "--component", "A:2")
        self.assertEqual(self.app.catalog.get("DUO").price, 900)
        self.assertEqual(self.app.catalog.available("DUO"), 5)
        stock = run("stock")
        self.assertIn("DUO", stock.split("bundles:")[1])
        run("order", self.customer.id, "--item", "DUO:1")
        report = run("report")
        self.assertIn("DUO", report.split("bundles:")[1])
        self.assertIn("DUO,1,9.00", run("report", "--csv"))


if __name__ == "__main__":
    unittest.main()
