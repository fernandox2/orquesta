import unittest
from types import MappingProxyType

from options import merge_options


class Acceptance(unittest.TestCase):
    def test_mappings_and_order(self):
        nested = []
        defaults = {"visible": True, "cache": nested, "label": "local"}
        overrides = {"label": None, "width": 3, "visible": False, "height": 4}
        result = merge_options(MappingProxyType(defaults), MappingProxyType(overrides))
        self.assertEqual(list(result), ["visible", "cache", "label", "width", "height"])
        self.assertEqual(result, {"visible": False, "cache": [], "label": None, "width": 3, "height": 4})
        self.assertIs(result["cache"], nested)
        result["cache"] = 0
        self.assertIs(defaults["cache"], nested)
        self.assertIs(defaults["visible"], True)
        self.assertEqual(overrides["width"], 3)

    def test_empty_overrides(self):
        start = {"retries": 2}
        result = merge_options(start, {})
        self.assertEqual(result, start)
        self.assertIsNot(result, start)
