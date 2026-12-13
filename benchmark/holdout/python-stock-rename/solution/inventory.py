STOCK = {"A100": 12, "B200": 3, "C300": 0}


def stock_level(sku):
    return STOCK.get(sku, 0)
