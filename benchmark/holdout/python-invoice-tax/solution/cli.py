import argparse
import sys

from config import load_config
from service import invoice_total


def parse_item(text):
    price, quantity = text.split(":")
    return int(price), int(quantity)


def run(argv):
    parser = argparse.ArgumentParser(prog="invoice")
    parser.add_argument("items", nargs="+")
    parser.add_argument("--currency")
    parser.add_argument("--tax-percent", type=int)
    args = parser.parse_args(argv)
    overrides = {}
    if args.currency:
        overrides["currency"] = args.currency
    if args.tax_percent is not None:
        overrides["tax_percent"] = args.tax_percent
    config = load_config(overrides)
    total = invoice_total([parse_item(text) for text in args.items], config)
    return f"{total} {config['currency']}"


def main():
    print(run(sys.argv[1:]))


if __name__ == "__main__":
    main()
