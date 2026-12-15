"""Money as integers in the minor units of a currency."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .errors import CurrencyError, ValidationError

MINOR_UNITS = {
    "BHD": 3,
    "CLP": 0,
    "EUR": 2,
    "GBP": 2,
    "JPY": 0,
    "KWD": 3,
    "USD": 2,
}


def minor_units(code):
    """Return how many decimal digits the currency uses."""
    try:
        return MINOR_UNITS[code]
    except KeyError:
        raise CurrencyError(f"unsupported currency: {code}")


def round_minor(value):
    """Round a Decimal amount of minor units, halves away from zero."""
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def to_minor(amount, code):
    """Parse a major-unit amount such as ``"12.50"``."""
    digits = minor_units(code)
    try:
        value = Decimal(str(amount))
    except InvalidOperation:
        raise ValidationError(f"not an amount: {amount}")
    if not value.is_finite() or value < 0:
        raise ValidationError(f"not an amount: {amount}")
    scaled = value.scaleb(digits)
    if scaled != scaled.to_integral_value():
        raise ValidationError(f"{code} amounts take at most {digits} decimals: {amount}")
    return int(scaled)


def from_minor(amount, code):
    """Return the amount in major units as a Decimal."""
    return Decimal(amount).scaleb(-minor_units(code))


def format_amount(amount, code):
    """Format without the currency code, with the currency's decimals."""
    return f"{from_minor(amount, code):.{minor_units(code)}f}"


def format_money(amount, code):
    """Format for people, such as ``EUR 12.50``."""
    return f"{code} {format_amount(amount, code)}"


def percentage(amount, percent):
    """Return ``percent`` per cent of an amount of minor units."""
    return round_minor(Decimal(amount) * Decimal(percent) / Decimal(100))


def allocate(amount, weights):
    """Split an amount in proportion to the weights without losing a unit.

    Leftover units go to the largest remainders, earlier entries first.
    """
    total = sum(weights)
    if total == 0:
        if amount:
            raise ValidationError("cannot allocate an amount over zero weights")
        return [0 for _ in weights]
    shares = [amount * weight // total for weight in weights]
    order = sorted(range(len(weights)), key=lambda index: (-(amount * weights[index] % total), index))
    for index in order[: amount - sum(shares)]:
        shares[index] += 1
    return shares
