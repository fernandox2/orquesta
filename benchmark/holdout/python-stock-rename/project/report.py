from inventory import get_stock


def stock_report(skus):
    return "\n".join(f"{sku}: {get_stock(sku)}" for sku in skus)
