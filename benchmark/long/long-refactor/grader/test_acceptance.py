import io
import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import inventory.settings
from inventory.app import build_app
from inventory.cli import main
from inventory.settings import Settings

TODAY = date(2026, 3, 2)
CLEAN = {key: value for key, value in os.environ.items() if not key.startswith("INVENTORY_")}


class ExplicitSettingsTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ, CLEAN, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

    def folder(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return folder.name

    def shop(self, settings, price):
        app = build_app(self.folder(), settings)
        app.catalog.add_product("P", "Thing", price, stock=8)
        return app, app.customers.add("Ada", "ada@example.invalid").id

    def test_the_singleton_is_gone(self):
        for name in ("get_settings", "configure", "reset_settings"):
            self.assertFalse(hasattr(inventory.settings, name), name)
        self.assertEqual(
            [name for name, value in vars(inventory.settings).items() if isinstance(value, Settings)], [])

    def test_two_apps_with_different_settings_do_not_interfere(self):
        euro, ada = self.shop(Settings(store_name="Madrid", sender_email="es@example.invalid",
                                       free_shipping_threshold=1000, low_stock_threshold=2), 2000)
        yen, bo = self.shop(Settings(store_name="Tokyo", currency="JPY", tax_region="JP",
                                     sender_email="jp@example.invalid", free_shipping_threshold=0,
                                     low_stock_threshold=20, max_order_lines=1), 2000)
        order = euro.orders.place(ada, [("P", 1)], today=TODAY)
        self.assertEqual((order.currency, order.tax_region, order.tax_total, order.shipping),
                         ("EUR", "ES", 420, 0))
        other = yen.orders.place(bo, [("P", 1)], country="JP", today=TODAY)
        self.assertEqual((other.currency, other.tax_region, other.tax_total, other.shipping),
                         ("JPY", "JP", 200, 720))
        self.assertEqual(euro.pricing.quote(euro.customers.get(ada), [("P", 1)], today=TODAY).tax_total, 420)
        self.assertEqual((euro.reports.sales_summary().currency, euro.reports.sales_summary().net), ("EUR", 2000))
        self.assertEqual((yen.reports.sales_summary().currency, yen.reports.sales_summary().net), ("JPY", 2000))
        self.assertEqual(euro.reports.stock_report()["low_stock"], [])
        self.assertEqual(yen.reports.stock_report()["low_stock"], ["P"])
        euro.orders.pay(order.id, "tok")
        message = euro.notifier.outbox()[-1]
        self.assertEqual(message["sender"], "es@example.invalid")
        self.assertTrue(message["subject"].startswith("[Madrid] "))
        self.assertIn("EUR 24.20", message["body"])
        self.assertEqual(yen.notifier.outbox()[-1]["sender"], "jp@example.invalid")
        self.assertEqual(euro.settings.store_name, "Madrid")

    def test_order_line_limits_belong_to_each_app(self):
        narrow = build_app(self.folder(), Settings(max_order_lines=1))
        wide = build_app(self.folder(), Settings())
        for app in (narrow, wide):
            app.catalog.add_product("P", "Thing", 100, stock=5)
            app.catalog.add_product("Q", "Other", 100, stock=5)
            app.customers.add("Ada", "ada@example.invalid")
        wide.orders.place("C0001", [("P", 1), ("Q", 1)], today=TODAY)
        with self.assertRaises(inventory.errors.ValidationError):
            narrow.orders.place("C0001", [("P", 1), ("Q", 1)], today=TODAY)

    def test_settings_default_to_the_data_directory_and_environment(self):
        data_dir = self.folder()
        Path(data_dir, "settings.json").write_text(json.dumps({"currency": "USD"}), encoding="utf-8")
        with patch.dict(os.environ, {"INVENTORY_STORE_NAME": "Env shop"}):
            app = build_app(data_dir)
        self.assertEqual((app.settings.currency, app.settings.store_name), ("USD", "Env shop"))

    def test_the_command_line_behaves_as_before(self):
        data_dir = self.folder()

        def run(*argv, **environment):
            out, err = io.StringIO(), io.StringIO()
            with patch.dict(os.environ, environment):
                code = main(["--data-dir", data_dir, *argv], out, err)
            self.assertEqual(code, 0, err.getvalue())
            return out.getvalue()

        self.assertEqual(run("--currency", "JPY", "add-product", "P", "Pin", "900", "--stock", "9"),
                         "added P Pin at JPY 900\n")
        self.assertEqual(run("add-product", "Q", "Quill", "2.50", "--stock", "9"), "added Q Quill at EUR 2.50\n")
        run("add-customer", "Ada", "ada@example.invalid")
        self.assertEqual(run("order", "C0001", "--item", "Q:2"), "order O0001: total EUR 10.55\n")
        self.assertIn("net: EUR 5.00", run("report"))
        self.assertIn("orders: 0", run("report", INVENTORY_CURRENCY="USD"))
        self.assertIn("low stock: P, Q", run("stock", INVENTORY_LOW_STOCK_THRESHOLD="9"))


if __name__ == "__main__":
    unittest.main()
