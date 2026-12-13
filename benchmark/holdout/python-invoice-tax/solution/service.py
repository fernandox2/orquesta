def subtotal(items):
    return sum(price * quantity for price, quantity in items)


def invoice_total(items, config):
    amount = subtotal(items)
    return amount + amount * config["tax_percent"] // 100
