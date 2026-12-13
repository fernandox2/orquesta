import unittest

from entry import destination
from slug import slugify


class EntryTests(unittest.TestCase):
    def test_already_normalized(self):
        self.assertEqual(destination("release-1"), "/notes/release-1")

    def test_slugify(self):
        self.assertEqual(slugify("  Hello,   World!  "), "hello-world")
        self.assertEqual(slugify("???"), "untitled")

    def test_destination_uses_slug(self):
        self.assertEqual(destination("Release #2."), "/notes/release-2")
