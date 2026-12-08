import unittest

from options import merge_options


class OptionTests(unittest.TestCase):
    def test_override(self):
        self.assertEqual(merge_options({"size": 2}, {"size": 3}), {"size": 3})
