import unittest

from billing import late_fee


class BillingTests(unittest.TestCase):
    def test_zero(self):
        self.assertEqual(late_fee(0), 0)

    def test_fee_is_a_whole_number_of_cents(self):
        self.assertIsInstance(late_fee(12345), int)
