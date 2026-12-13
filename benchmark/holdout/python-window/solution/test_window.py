import unittest

from window import take_window


class WindowTests(unittest.TestCase):
    def test_start(self):
        self.assertEqual(take_window([1, 2, 3], 0, 2), [1, 2])

    def test_offset(self):
        self.assertEqual(take_window((1, 2, 3, 4), 1, 2), [2, 3])

    def test_boundaries(self):
        self.assertEqual(take_window([1, 2], 2, 1), [])
        self.assertEqual(take_window([1, 2], 0, 0), [])

    def test_errors(self):
        with self.assertRaises(TypeError):
            take_window([1], True, 1)
        with self.assertRaises(ValueError):
            take_window([1], -1, 1)
