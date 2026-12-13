def subtotal(items):
    return sum(price * quantity for price, quantity in items)


def invoice_total(items, config):
    return subtotal(items)
