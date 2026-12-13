STOCK = {"A100": 12, "B200": 3, "C300": 0}


def get_stock(sku):
    return STOCK.get(sku, 0)
