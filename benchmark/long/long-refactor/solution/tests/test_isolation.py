import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

import inventory.settings
from inventory.app import build_app
from inventory.errors import ValidationError
from inventory.settings import Settings

TODAY = date(2026, 3, 2)
MADRID = Settings(store_name="Madrid", sender_email="es@example.invalid", free_shipping_threshold=1000,
                  low_stock_threshold=2)
TOKYO = Settings(store_name="Tokyo", currency="JPY", tax_region="JP", sender_email="jp@example.invalid",
                 free_shipping_threshold=0, low_stock_threshold=20, max_order_lines=1)


class IsolationTests(unittest.TestCase):
    def folder(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return folder.name

    def shop(self, settings):
        app = build_app(self.folder(), settings)
        app.catalog.add_product("P", "Thing", 2000, stock=8)
        app.catalog.add_product("Q", "Other", 100, stock=30)
        return app, app.customers.add("Ada", "ada@example.invalid")

    def test_the_global_configuration_is_gone(self):
        for name in ("get_settings", "configure", "reset_settings", "_current"):
            self.assertFalse(hasattr(inventory.settings, name), name)

    def test_building_a_second_app_leaves_the_first_unchanged(self):
        madrid, ada = self.shop(MADRID)
        self.shop(TOKYO)
        self.assertIs(madrid.settings, MADRID)
        order = madrid.orders.place(ada.id, [("P", 1), ("Q", 1)], today=TODAY)
        self.assertEqual((order.currency, order.tax_region, order.tax_total, order.shipping),
                         ("EUR", "ES", 441, 0))
        self.assertEqual(madrid.pricing.quote(ada, [("P", 1)], today=TODAY).tax_total, 420)
        self.assertEqual((madrid.reports.sales_summary().currency, madrid.reports.sales_summary().net),
                         ("EUR", 2100))
        self.assertEqual(madrid.reports.stock_report()["low_stock"], [])

    def test_the_second_app_uses_its_own_settings(self):
        self.shop(MADRID)
        tokyo, bo = self.shop(TOKYO)
        order = tokyo.orders.place(bo.id, [("P", 1)], country="JP", today=TODAY)
        self.assertEqual((order.currency, order.tax_region, order.tax_total, order.shipping),
                         ("JPY", "JP", 200, 720))
        self.assertEqual((tokyo.reports.sales_summary().currency, tokyo.reports.sales_summary().net),
                         ("JPY", 2000))
        self.assertEqual(tokyo.reports.stock_report()["low_stock"], ["P"])

    def test_order_line_limits_belong_to_each_app(self):
        tokyo, bo = self.shop(TOKYO)
        madrid, ada = self.shop(MADRID)
        madrid.orders.place(ada.id, [("P", 1), ("Q", 1)], today=TODAY)
        with self.assertRaises(ValidationError):
            tokyo.orders.place(bo.id, [("P", 1), ("Q", 1)], today=TODAY)

    def test_notifications_belong_to_each_app(self):
        madrid, ada = self.shop(MADRID)
        tokyo, bo = self.shop(TOKYO)
        madrid.orders.place(ada.id, [("P", 1)], today=TODAY)
        tokyo.orders.place(bo.id, [("P", 1)], country="JP", today=TODAY)
        for app, sender, subject, currency in (
            (madrid, "es@example.invalid", "[Madrid] ", "EUR"),
            (tokyo, "jp@example.invalid", "[Tokyo] ", "JPY"),
        ):
            message, = app.notifier.outbox()
            self.assertEqual(message["sender"], sender)
            self.assertTrue(message["subject"].startswith(subject), message["subject"])
            self.assertIn(currency, message["body"])

    def test_without_settings_an_app_loads_those_of_its_data_directory(self):
        data_dir = self.folder()
        Path(data_dir, "settings.json").write_text(json.dumps({"store_name": "Filed"}), encoding="utf-8")
        self.assertEqual(build_app(data_dir).settings.store_name, "Filed")
