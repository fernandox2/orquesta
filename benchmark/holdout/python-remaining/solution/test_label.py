import unittest

from duration import minutes_remaining
from label import remaining_label


class LabelTests(unittest.TestCase):
    def test_two_minutes(self):
        self.assertEqual(remaining_label(120), "2 minutes left")

    def test_expired(self):
        self.assertEqual(remaining_label(0), "expired")
        self.assertEqual(remaining_label(-30), "expired")

    def test_partial_minute_rounds_up(self):
        self.assertEqual(minutes_remaining(61), 2)
        self.assertEqual(remaining_label(1), "1 minute left")
