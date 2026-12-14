import unittest

from options import merge_options


class OptionTests(unittest.TestCase):
    def test_override(self):
        self.assertEqual(merge_options({"size": 2}, {"size": 3}), {"size": 3})

    def test_falsy_overrides_win(self):
        self.assertEqual(merge_options({"a": 1, "b": True}, {"a": None, "b": False}), {"a": None, "b": False})

    def test_key_order(self):
        result = merge_options({"x": 1, "y": 2}, {"z": 3, "y": 4, "w": 5})
        self.assertEqual(list(result), ["x", "y", "z", "w"])

    def test_inputs_unchanged(self):
        defaults = {"a": 1}
        overrides = {"b": 2}
        result = merge_options(defaults, overrides)
        result["c"] = 3
        self.assertEqual(defaults, {"a": 1})
        self.assertEqual(overrides, {"b": 2})
