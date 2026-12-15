import tempfile
import unittest
from datetime import date

from inventory.app import build_app
from inventory.settings import Settings

TODAY = date(2026, 3, 2)


class AppCase(unittest.TestCase):
    """A store in a temporary directory with two products and a customer."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data_dir = folder.name
        self.app = build_app(self.data_dir, Settings())
        self.app.catalog.add_product("MUG", "Mug", 1000, weight_grams=400, stock=100)
        self.app.catalog.add_product("BOOK", "Field guide", 2000, category="books", stock=4)
        self.customer = self.app.customers.add("Ada", "ada@example.invalid")

    def place(self, *items, **options):
        options.setdefault("today", TODAY)
        return self.app.orders.place(self.customer.id, list(items), **options)
