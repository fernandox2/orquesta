import unittest

from duration import minutes_remaining
from label import remaining_label


class Acceptance(unittest.TestCase):
    def test_duration(self):
        for seconds, expected in ((-121, 0), (0, 0), (1, 1), (59, 1), (60, 1), (61, 2), (121, 3)):
            self.assertEqual(minutes_remaining(seconds), expected)

    def test_labels(self):
        for seconds, expected in ((0, "expired"), (-1, "expired"), (60, "1 minute left"),
                                  (1, "1 minute left"), (61, "2 minutes left")):
            self.assertEqual(remaining_label(seconds), expected)
