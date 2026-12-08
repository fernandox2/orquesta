import unittest

from quantity import parse_quantity


class Acceptance(unittest.TestCase):
    def test_valid_quantities(self):
        for value, expected in ((3, 3), ("001", 1), ("\t42\n", 42)):
            self.assertEqual(parse_quantity(value), expected)

    def test_invalid_quantities(self):
        for value in (True, False, 3.5, 3.0, 0, -7, None, b"3", "+3", "1_0", "１２", "00", ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_quantity(value)
