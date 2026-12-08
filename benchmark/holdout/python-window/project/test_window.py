import unittest

from window import take_window


class WindowTests(unittest.TestCase):
    def test_start(self):
        self.assertEqual(take_window([1, 2, 3], 0, 2), [1, 2])
