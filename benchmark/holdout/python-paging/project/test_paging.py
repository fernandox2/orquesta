import unittest

from paging import page_bounds


class PagingTests(unittest.TestCase):
    def test_bounds_span_one_page(self):
        start, end = page_bounds(2, 25)
        self.assertEqual(end - start, 25)
