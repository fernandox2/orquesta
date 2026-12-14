import unittest

from quantity import parse_quantity


class QuantityTests(unittest.TestCase):
    def test_decimal(self):
        self.assertEqual(parse_quantity(" 12 "), 12)

    def test_leading_zeros(self):
        self.assertEqual(parse_quantity("007"), 7)

    def test_rejects_non_positive(self):
        for value in (0, -3, "0", "000"):
            with self.assertRaises(ValueError):
                parse_quantity(value)

    def test_rejects_other_types_and_formats(self):
        for value in (True, 2.0, None, "+3", "1_0", "", "３"):
            with self.assertRaises(ValueError):
                parse_quantity(value)
