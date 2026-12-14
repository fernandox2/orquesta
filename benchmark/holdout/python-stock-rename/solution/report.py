from inventory import stock_level


def stock_report(skus):
    return "\n".join(f"{sku}: {stock_level(sku)}" for sku in skus)
