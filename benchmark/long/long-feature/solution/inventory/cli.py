"""Command line interface."""

import argparse
import os
import sys

from .app import build_app
from .currency import format_money, to_minor
from .errors import InventoryError
from .reports import format_summary, sales_csv
from .settings import load_settings


def parse_item(text):
    """Parse ``SKU:QTY``."""
    sku, separator, quantity = text.partition(":")
    if not sku or not separator or not quantity.isdigit() or int(quantity) == 0:
        raise argparse.ArgumentTypeError(f"expected SKU:QTY, got {text}")
    return sku, int(quantity)


def _add_product(app, args, out):
    currency = app.settings.currency
    product = app.catalog.add_product(
        args.sku, args.name, to_minor(args.price, currency), args.category, args.weight, args.stock,
    )
    print(f"added {product.sku} {product.name} at {format_money(product.price, currency)}", file=out)


def _add_bundle(app, args, out):
    currency = app.settings.currency
    components = {}
    for sku, quantity in args.component:
        components[sku] = components.get(sku, 0) + quantity
    bundle = app.catalog.add_bundle(args.sku, args.name, to_minor(args.price, currency), components)
    print(f"added bundle {bundle.sku} {bundle.name} at {format_money(bundle.price, currency)}", file=out)


def _receive(app, args, out):
    product = app.catalog.receive(args.sku, args.quantity)
    print(f"{product.sku} stock={product.stock}", file=out)


def _add_customer(app, args, out):
    customer = app.customers.add(args.name, args.email, args.tier, args.country)
    print(f"added customer {customer.id}", file=out)


def _add_coupon(app, args, out):
    minimum = to_minor(args.minimum, app.settings.currency)
    coupon = app.coupons.add(args.code, args.percent, minimum, args.expires)
    print(f"added coupon {coupon.code} {coupon.percent}%", file=out)


def _order(app, args, out):
    order = app.orders.place(args.customer, args.item, args.coupon)
    print(f"order {order.id}: total {format_money(order.total, order.currency)}", file=out)


def _pay(app, args, out):
    order = app.orders.pay(args.order, args.token)
    print(f"order {order.id} paid", file=out)


def _ship(app, args, out):
    order = app.orders.ship(args.order, args.tracking)
    print(f"order {order.id} shipped", file=out)


def _cancel(app, args, out):
    order = app.orders.cancel(args.order)
    print(f"order {order.id} cancelled", file=out)


def _stock(app, args, out):
    report = app.reports.stock_report()
    for row in report["products"]:
        print(
            f"{row['sku']}  {row['name']}  stock={row['stock']} reserved={row['reserved']} "
            f"available={row['available']}",
            file=out,
        )
    if report["bundles"]:
        print("bundles:", file=out)
        for row in report["bundles"]:
            print(f"  {row['sku']}  {row['name']}  available={row['available']}", file=out)
    if report["low_stock"]:
        print("low stock: " + ", ".join(report["low_stock"]), file=out)


def _report(app, args, out):
    summary = app.reports.sales_summary()
    print(sales_csv(summary) if args.csv else format_summary(summary), file=out)


def build_parser():
    parser = argparse.ArgumentParser(prog="inventory", description="Manage a small shop.")
    parser.add_argument("--data-dir", default=os.environ.get("INVENTORY_DATA", ".inventory"))
    parser.add_argument("--currency")
    parser.add_argument("--tax-region")
    commands = parser.add_subparsers(dest="command")
    commands.required = True

    def command(name, handler, help_text):
        sub = commands.add_parser(name, help=help_text)
        sub.set_defaults(handler=handler)
        return sub

    sub = command("add-product", _add_product, "create a product")
    sub.add_argument("sku")
    sub.add_argument("name")
    sub.add_argument("price")
    sub.add_argument("--category", default="standard")
    sub.add_argument("--weight", type=int, default=0, help="grams")
    sub.add_argument("--stock", type=int, default=0)

    sub = command("add-bundle", _add_bundle, "create a bundle of products")
    sub.add_argument("sku")
    sub.add_argument("name")
    sub.add_argument("price")
    sub.add_argument("--component", action="append", type=parse_item, required=True, help="SKU:QTY")

    sub = command("receive", _receive, "add stock that arrived")
    sub.add_argument("sku")
    sub.add_argument("quantity", type=int)

    sub = command("add-customer", _add_customer, "register a customer")
    sub.add_argument("name")
    sub.add_argument("email")
    sub.add_argument("--tier", default="standard")
    sub.add_argument("--country", default="ES")

    sub = command("add-coupon", _add_coupon, "issue a coupon")
    sub.add_argument("code")
    sub.add_argument("percent", type=int)
    sub.add_argument("--minimum", default="0")
    sub.add_argument("--expires", help="YYYY-MM-DD")

    sub = command("order", _order, "place an order")
    sub.add_argument("customer")
    sub.add_argument("--item", action="append", type=parse_item, required=True, help="SKU:QTY")
    sub.add_argument("--coupon")

    sub = command("pay", _pay, "charge an order")
    sub.add_argument("order")
    sub.add_argument("token")

    sub = command("ship", _ship, "ship a paid order")
    sub.add_argument("order")
    sub.add_argument("tracking")

    sub = command("cancel", _cancel, "cancel an order")
    sub.add_argument("order")

    command("stock", _stock, "show stock levels")

    sub = command("report", _report, "show sales")
    sub.add_argument("--csv", action="store_true")
    return parser


def main(argv=None, out=None, err=None):
    args = build_parser().parse_args(argv)
    out = out or sys.stdout
    try:
        chosen = (("currency", args.currency), ("tax_region", args.tax_region))
        overrides = {name: value for name, value in chosen if value}
        app = build_app(args.data_dir, load_settings(args.data_dir, **overrides))
        args.handler(app, args, out)
    except InventoryError as error:
        print(f"error: {error}", file=err or sys.stderr)
        return 1
    return 0
