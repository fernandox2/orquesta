import unittest

from billing import late_fee


class Acceptance(unittest.TestCase):
    def test_rate_is_one_and_a_half_percent(self):
        for amount, expected in ((10000, 150), (20000, 300), (4000, 60), (0, 0)):
            self.assertEqual(late_fee(amount), expected)
