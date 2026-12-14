import unittest

from inventory import get_stock
from reorder import needs_reorder
from report import stock_report


class InventoryTests(unittest.TestCase):
    def test_known_and_unknown(self):
        self.assertEqual(get_stock("A100"), 12)
        self.assertEqual(get_stock("ZZZ"), 0)

    def test_reorder(self):
        self.assertTrue(needs_reorder("B200"))
        self.assertFalse(needs_reorder("A100"))

    def test_report(self):
        self.assertEqual(stock_report(["A100", "C300"]), "A100: 12\nC300: 0")
