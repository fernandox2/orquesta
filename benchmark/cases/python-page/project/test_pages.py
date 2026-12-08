import unittest

from pages import paginate


class PageTests(unittest.TestCase):
    def test_page_past_end(self):
        self.assertEqual(paginate([1, 2], 5, 2), [])
