import unittest

from paging import page_bounds


class PagingTests(unittest.TestCase):
    def test_bounds_span_one_page(self):
        start, end = page_bounds(2, 25)
        self.assertEqual(end - start, 25)

    def test_the_first_page_starts_at_zero(self):
        self.assertEqual(page_bounds(1, 25), (0, 25))

    def test_later_pages_continue_from_the_previous_end(self):
        self.assertEqual(page_bounds(2, 25), (25, 50))
        for page in (2, 3, 4):
            self.assertEqual(page_bounds(page, 25)[0], page_bounds(page - 1, 25)[1])
