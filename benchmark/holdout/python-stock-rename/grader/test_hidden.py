import unittest

import inventory
from inventory import stock_level
from reorder import needs_reorder
from report import stock_report


class Acceptance(unittest.TestCase):
    def test_new_name(self):
        self.assertEqual(stock_level("A100"), 12)
        self.assertEqual(stock_level("ZZZ"), 0)

    def test_old_name_is_gone(self):
        self.assertFalse(hasattr(inventory, "get_stock"))

    def test_callers(self):
        self.assertTrue(needs_reorder("B200"))
        self.assertTrue(needs_reorder("C300"))
        self.assertFalse(needs_reorder("A100"))
        self.assertEqual(stock_report(["A100", "C300"]), "A100: 12\nC300: 0")

    def test_readme(self):
        with open("README.md", encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("stock_level", text)
        self.assertNotIn("get_stock", text)
