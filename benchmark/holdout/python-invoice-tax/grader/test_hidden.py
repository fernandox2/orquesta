import unittest

from cli import run
from config import load_config
from service import invoice_total


class Acceptance(unittest.TestCase):
    def test_config(self):
        self.assertEqual(load_config()["tax_percent"], 0)
        self.assertEqual(load_config({"tax_percent": 10})["tax_percent"], 10)
        self.assertEqual(load_config({"tax_percent": 10})["currency"], "USD")

    def test_total(self):
        items = [(1000, 2), (500, 1)]
        self.assertEqual(invoice_total(items, load_config()), 2500)
        self.assertEqual(invoice_total(items, load_config({"tax_percent": 10})), 2750)
        self.assertEqual(invoice_total([(999, 1)], load_config({"tax_percent": 7})), 1068)

    def test_cli(self):
        self.assertEqual(run(["--tax-percent", "10", "1000:2", "500:1"]), "2750 USD")
        self.assertEqual(run(["1000:2", "--currency", "EUR", "--tax-percent", "5"]), "2100 EUR")
        self.assertEqual(run(["1000:2"]), "2000 USD")

    def test_readme_documents_flag(self):
        with open("README.md", encoding="utf-8") as handle:
            self.assertIn("--tax-percent", handle.read())
