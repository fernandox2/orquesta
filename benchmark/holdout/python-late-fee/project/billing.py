LATE_FEE_RATE = 0.15


def late_fee(amount_cents):
    return round(amount_cents * LATE_FEE_RATE)
