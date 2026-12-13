from inventory import stock_level

REORDER_POINT = 5


def needs_reorder(sku):
    return stock_level(sku) < REORDER_POINT
