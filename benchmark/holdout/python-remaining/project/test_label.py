import unittest

from label import remaining_label


class LabelTests(unittest.TestCase):
    def test_two_minutes(self):
        self.assertEqual(remaining_label(120), "2 minutes left")
