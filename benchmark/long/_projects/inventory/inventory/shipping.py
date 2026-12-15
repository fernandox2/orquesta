"""Shipping zones and rates."""

from decimal import Decimal

from .currency import minor_units, round_minor
from .errors import ValidationError

EUROPE = frozenset({"AT", "BE", "DE", "ES", "FR", "GB", "IE", "IT", "NL", "PT"})

# Base rate for the first kilogram and rate for each further one, in euros.
RATES = {
    "domestic": (Decimal("4.50"), Decimal("0.80")),
    "europe": (Decimal("9.00"), Decimal("1.50")),
    "international": (Decimal("18.00"), Decimal("4.00")),
}

# How many units of each currency the carrier charges for one euro of its tariff.
SCALE = {"BHD": Decimal("0.4"), "CLP": Decimal("1000"), "JPY": Decimal("160"), "KWD": Decimal("0.3")}


def zone_for(country, home):
    """Zone of a destination seen from the shop's country."""
    country = country.upper()
    if country == home:
        return "domestic"
    if country in EUROPE and home in EUROPE:
        return "europe"
    return "international"


def billable_kilos(weight_grams):
    """Weight is charged by the started kilogram, at least one."""
    if weight_grams < 0:
        raise ValidationError("weight cannot be negative")
    return max(1, -(-weight_grams // 1000))


def shipping_cost(weight_grams, zone, currency, merchandise_total, free_threshold):
    """Cost of a parcel. Large domestic orders ship free; 0 disables that."""
    if zone not in RATES:
        raise ValidationError(f"unknown shipping zone: {zone}")
    if zone == "domestic" and free_threshold and merchandise_total >= free_threshold:
        return 0
    base, per_kilo = RATES[zone]
    euros = base + per_kilo * (billable_kilos(weight_grams) - 1)
    return round_minor(euros * SCALE.get(currency, Decimal("1")) * 10 ** minor_units(currency))
