import unittest

from quantity import parse_quantity


class QuantityTests(unittest.TestCase):
    def test_decimal(self):
        self.assertEqual(parse_quantity(" 12 "), 12)
