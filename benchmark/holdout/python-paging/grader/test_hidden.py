import unittest

from paging import page_bounds


class Acceptance(unittest.TestCase):
    def test_pages_are_one_based(self):
        self.assertEqual(page_bounds(1, 10), (0, 10))
        self.assertEqual(page_bounds(2, 10), (10, 20))
        self.assertEqual(page_bounds(3, 25), (50, 75))
