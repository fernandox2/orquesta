import unittest

from window import take_window


class Acceptance(unittest.TestCase):
    def test_offset_and_boundaries(self):
        items = (10, 20, 30, 40)
        self.assertEqual(take_window(items, 2, 9), [30, 40])
        self.assertEqual(take_window(items, 1, 2), [20, 30])
        for offset, count in ((4, 3), (5, 3), (2, 0)):
            self.assertEqual(take_window(items, offset, count), [])

    def test_input_errors(self):
        for args in ((False, 2), (1, True), (1.0, 2), (1, "2")):
            with self.subTest(args=args), self.assertRaises(TypeError):
                take_window([], *args)
        for args in ((-1, 2), (0, -1)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                take_window([1], *args)
