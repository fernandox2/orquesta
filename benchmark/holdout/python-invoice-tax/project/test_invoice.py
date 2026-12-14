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
