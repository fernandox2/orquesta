"""Value added tax by region and product category."""

from .currency import percentage
from .errors import TaxError

RATES = {
    "BH": {"standard": 10, "food": 0},
    "DE": {"standard": 19, "books": 7, "food": 7},
    "ES": {"standard": 21, "books": 4, "food": 10},
    "GB": {"standard": 20, "books": 0, "food": 0},
    "JP": {"standard": 10, "food": 8},
    "KW": {"standard": 0},
}


def rate_for(region, category):
    """Rate in per cent. Unlisted categories pay the standard rate."""
    try:
        table = RATES[region]
    except KeyError:
        raise TaxError(f"no tax table for region {region}")
    return table.get(category, table["standard"])


def tax_on(amount, rate):
    """Tax on a net amount of minor units."""
    return percentage(amount, rate)
