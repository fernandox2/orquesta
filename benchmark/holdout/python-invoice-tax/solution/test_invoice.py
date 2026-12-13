import unittest

from cli import run
from config import load_config
from service import invoice_total


class InvoiceTests(unittest.TestCase):
    def test_default_currency(self):
        self.assertEqual(load_config()["currency"], "USD")

    def test_total(self):
        self.assertEqual(invoice_total([(1000, 2), (500, 1)], load_config()), 2500)

    def test_cli(self):
        self.assertEqual(run(["--currency", "EUR", "1000:2"]), "2000 EUR")

    def test_default_tax_is_zero(self):
        self.assertEqual(load_config()["tax_percent"], 0)

    def test_total_with_tax(self):
        config = load_config({"tax_percent": 10})
        self.assertEqual(invoice_total([(1000, 2), (500, 1)], config), 2750)

    def test_tax_rounds_down(self):
        config = load_config({"tax_percent": 7})
        self.assertEqual(invoice_total([(999, 1)], config), 1068)

    def test_cli_tax(self):
        self.assertEqual(run(["--tax-percent", "10", "1000:2", "500:1"]), "2750 USD")
