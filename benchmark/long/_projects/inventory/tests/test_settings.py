import json
import tempfile
import unittest
from pathlib import Path

from inventory.errors import ValidationError
from inventory.settings import load_settings


class SettingsTests(unittest.TestCase):
    def test_overrides_win_over_environment_and_file(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "settings.json").write_text(
                json.dumps({"currency": "USD", "low_stock_threshold": 2, "tax_region": "DE"}), encoding="utf-8",
            )
            settings = load_settings(folder, {"INVENTORY_CURRENCY": "GBP"}, tax_region="GB")
        self.assertEqual(
            (settings.currency, settings.tax_region, settings.low_stock_threshold), ("GBP", "GB", 2),
        )

    def test_bad_values_are_refused(self):
        with self.assertRaises(ValidationError):
            load_settings(environ={"INVENTORY_MAX_ORDER_LINES": "many"})
        with self.assertRaises(ValidationError):
            load_settings(environ={}, colour="blue")


if __name__ == "__main__":
    unittest.main()
