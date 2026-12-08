import unittest

from entry import destination


class Acceptance(unittest.TestCase):
    def test_slug_contract(self):
        from slug import slugify

        self.assertEqual(slugify(" ---Release_12 / reviewed---  "), "release-12-reviewed")
        self.assertEqual(slugify("Café déjà"), "caf-d-j")
        self.assertEqual(slugify("🔥"), "untitled")
        self.assertEqual(slugify("K42"), "42")

    def test_destination(self):
        self.assertEqual(destination("Release #2."), "/notes/release-2")
        self.assertEqual(destination(" _"), "/notes/untitled")
