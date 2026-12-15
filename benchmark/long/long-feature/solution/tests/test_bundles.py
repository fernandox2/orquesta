from inventory.errors import OutOfStockError
from tests.support import AppCase


class BundleTests(AppCase):
    def setUp(self):
        super().setUp()
        self.app.catalog.add_bundle("SET", "Reading set", 2500, {"MUG": 1, "BOOK": 1})

    def test_components_limit_and_back_the_bundle(self):
        self.assertEqual(self.app.catalog.available("SET"), 4)
        self.place(("SET", 3))
        self.assertEqual(self.app.catalog.available("BOOK"), 1)
        with self.assertRaises(OutOfStockError):
            self.place(("SET", 1), ("BOOK", 1))

    def test_bundle_sales_are_listed_apart(self):
        self.place(("SET", 1))
        summary = self.app.reports.sales_summary()
        self.assertEqual((summary.bundles["SET"]["quantity"], summary.by_product), (1, {}))
