import unittest

from inventory.currency import allocate, format_money, percentage, to_minor
from inventory.errors import CurrencyError, ValidationError


class CurrencyTests(unittest.TestCase):
    def test_amounts_follow_the_minor_units_of_the_currency(self):
        self.assertEqual(to_minor("12.50", "EUR"), 1250)
        self.assertEqual(to_minor("1250", "JPY"), 1250)
        self.assertEqual(to_minor("1.250", "KWD"), 1250)
        self.assertEqual(format_money(1250, "EUR"), "EUR 12.50")
        self.assertEqual(format_money(1250, "JPY"), "JPY 1250")
        self.assertEqual(format_money(1250, "KWD"), "KWD 1.250")

    def test_extra_decimals_and_unknown_currencies_are_refused(self):
        with self.assertRaises(ValidationError):
            to_minor("1.5", "JPY")
        with self.assertRaises(CurrencyError):
            to_minor("1", "XXX")

    def test_percentages_round_halves_up(self):
        self.assertEqual(percentage(250, 5), 13)

    def test_allocation_keeps_every_unit(self):
        self.assertEqual(allocate(100, [333, 333, 333]), [34, 33, 33])
        self.assertEqual(allocate(0, [0, 0]), [0, 0])


if __name__ == "__main__":
    unittest.main()
