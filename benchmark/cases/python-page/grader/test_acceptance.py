import unittest

from pages import paginate


class Acceptance(unittest.TestCase):
    def test_first_and_partial_last_page(self):
        self.assertEqual(paginate([1, 2, 3], 1, 2), [1, 2])
        self.assertEqual(paginate([1, 2, 3], 2, 2), [3])

    def test_invalid_inputs(self):
        for page, size in ((0, 1), (1, 0), (-1, 2), (1, -2), (True, 2), (1.5, 2)):
            with self.subTest(page=page, size=size), self.assertRaises((ValueError, TypeError)):
                paginate([1, 2, 3], page, size)
