from inventory.errors import NotFoundError, OutOfStockError, ValidationError
from tests.support import AppCase


class CatalogTests(AppCase):
    def test_reservation_is_all_or_nothing(self):
        with self.assertRaises(OutOfStockError):
            self.app.catalog.reserve({"MUG": 1, "BOOK": 5})
        self.assertEqual(self.app.catalog.available("MUG"), 100)

    def test_stock_cannot_drop_below_the_reservation(self):
        self.app.catalog.reserve({"BOOK": 3})
        with self.assertRaises(ValidationError):
            self.app.catalog.adjust("BOOK", -2, "count")

    def test_movements_record_receipts(self):
        self.app.catalog.receive("BOOK", 6)
        self.assertEqual([item.delta for item in self.app.catalog.movements("BOOK")], [4, 6])

    def test_duplicates_and_unknown_products_are_refused(self):
        with self.assertRaises(ValidationError):
            self.app.catalog.add_product("MUG", "Other", 1)
        with self.assertRaises(NotFoundError):
            self.app.catalog.get("NOPE")

    def test_search_ignores_case_and_inactive_products(self):
        self.assertEqual([item.sku for item in self.app.catalog.search("guide")], ["BOOK"])
        self.app.catalog.deactivate("BOOK")
        self.assertEqual(self.app.catalog.search("guide"), [])
