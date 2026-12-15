import io

from inventory.app import build_app
from inventory.cli import main
from inventory.errors import OutOfStockError, ValidationError
from inventory.reports import format_summary, sales_csv
from inventory.settings import Settings
from tests.support import AppCase


class BundleTests(AppCase):
    def setUp(self):
        super().setUp()
        self.bundle = self.app.catalog.add_bundle("SET", "Reading set", 2500, {"MUG": 1, "BOOK": 1})

    def levels(self):
        products = [self.app.catalog.get(sku) for sku in ("MUG", "BOOK")]
        return [(product.stock, product.reserved) for product in products]

    def test_add_bundle_returns_the_product(self):
        self.assertEqual(
            (self.bundle.sku, self.bundle.name, self.bundle.price, self.bundle.category),
            ("SET", "Reading set", 2500, "bundles"),
        )

    def test_a_bundle_weighs_its_components(self):
        self.app.catalog.add_product("PEN", "Pen", 100, weight_grams=50, stock=10)
        gift = self.app.catalog.add_bundle("GIFT", "Gift", 3000, {"MUG": 3, "PEN": 2})
        self.assertEqual(gift.weight_grams, 1300)

    def test_invalid_bundles_are_refused(self):
        invalid = [
            ("X", {}), ("X", {"MUG": 0}), ("X", {"MUG": -1}), ("X", {"MUG": 1.5}), ("X", {"NOPE": 1}),
            ("X", {"SET": 1}), ("MUG", {"BOOK": 1}), ("SET", {"MUG": 1}),
        ]
        for sku, components in invalid:
            with self.subTest(sku=sku, components=components), self.assertRaises(ValidationError):
                self.app.catalog.add_bundle(sku, "Bad", 100, components)
        self.assertEqual([product.sku for product in self.app.catalog.find()], ["BOOK", "MUG", "SET"])

    def test_a_bundle_has_no_stock_of_its_own(self):
        with self.assertRaises(ValidationError):
            self.app.catalog.receive("SET", 1)
        with self.assertRaises(ValidationError):
            self.app.catalog.adjust("SET", 1, "count")

    def test_components_limit_and_back_the_bundle(self):
        self.assertEqual(self.app.catalog.available("SET"), 4)
        self.place(("SET", 3))
        self.assertEqual(self.app.catalog.available("BOOK"), 1)
        with self.assertRaises(OutOfStockError):
            self.place(("SET", 1), ("BOOK", 1))

    def test_availability_counts_whole_bundles(self):
        self.app.catalog.add_bundle("TRIO", "Book trio", 5000, {"BOOK": 3})
        self.assertEqual(self.app.catalog.available("TRIO"), 1)
        self.place(("BOOK", 2))
        self.assertEqual(self.app.catalog.available("TRIO"), 0)

    def test_cancelling_releases_and_shipping_consumes_components(self):
        cancelled = self.place(("SET", 2))
        self.assertEqual(self.levels(), [(100, 2), (4, 2)])
        self.app.orders.cancel(cancelled.id)
        self.assertEqual(self.levels(), [(100, 0), (4, 0)])
        shipped = self.place(("SET", 1), ("MUG", 1))
        self.app.orders.pay(shipped.id, "tok")
        self.app.orders.ship(shipped.id, "T1")
        self.assertEqual(self.levels(), [(98, 0), (3, 0)])

    def test_a_mixed_order_that_does_not_fit_reserves_nothing(self):
        for items in ((("MUG", 1), ("SET", 4), ("BOOK", 1)), (("BOOK", 1), ("SET", 4))):
            with self.subTest(items=items), self.assertRaises(OutOfStockError):
                self.place(*items)
        self.assertEqual(self.levels(), [(100, 0), (4, 0)])
        self.assertEqual(self.app.orders.list(), [])

    def test_bundles_survive_reopening_the_data_directory(self):
        app = build_app(self.data_dir, Settings())
        self.assertEqual(app.catalog.get("SET").components, {"MUG": 1, "BOOK": 1})
        self.assertEqual(app.catalog.available("SET"), 4)

    def test_bundle_sales_are_listed_apart(self):
        self.place(("SET", 1), ("MUG", 1))
        summary = self.app.reports.sales_summary()
        self.assertEqual(summary.bundles, {"SET": {"quantity": 1, "net": 2500}})
        self.assertEqual(summary.by_product, {"MUG": {"quantity": 1, "net": 1000}})
        self.assertEqual((summary.units, summary.net), (2, 3500))
        self.assertEqual(summary.by_category, {"standard": 1000, "bundles": 2500})
        self.assertIn("SET x1", format_summary(summary).split("bundles:")[1])
        self.assertEqual(sales_csv(summary).splitlines(), ["sku,quantity,net", "MUG,1,10.00", "SET,1,25.00"])

    def test_bundle_sales_count_under_the_bundle_category(self):
        self.app.catalog.add_bundle("SHELF", "Shelf", 3000, {"BOOK": 1}, category="books")
        self.place(("SHELF", 1))
        self.assertEqual(self.app.reports.sales_summary().by_category, {"books": 3000})

    def test_the_stock_report_lists_bundles_apart(self):
        report = self.app.reports.stock_report()
        self.assertEqual([(row["sku"], row["name"], row["available"]) for row in report["bundles"]],
                         [("SET", "Reading set", 4)])
        self.assertEqual([row["sku"] for row in report["products"]], ["BOOK", "MUG"])
        self.assertEqual(report["low_stock"], ["BOOK"])

    def test_the_command_line_creates_and_lists_bundles(self):
        def run(*argv):
            out, err = io.StringIO(), io.StringIO()
            options = ["--data-dir", self.data_dir, "--currency", "EUR", "--tax-region", "ES"]
            self.assertEqual(main([*options, *argv], out, err), 0, err.getvalue())
            return out.getvalue()

        run("add-bundle", "DUO", "Two mugs", "9.00", "--component", "MUG:2", "--component", "BOOK:1")
        duo = self.app.catalog.get("DUO")
        self.assertEqual((duo.price, duo.components), (900, {"MUG": 2, "BOOK": 1}))
        self.assertIn("DUO  Two mugs  available=4", run("stock").split("bundles:")[1])
        run("order", self.customer.id, "--item", "DUO:1")
        self.assertIn("DUO x1", run("report").split("bundles:")[1])
        self.assertIn("DUO,1,9.00", run("report", "--csv"))
