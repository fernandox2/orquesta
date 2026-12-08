import unittest

from entry import destination


class EntryTests(unittest.TestCase):
    def test_already_normalized(self):
        self.assertEqual(destination("release-1"), "/notes/release-1")
