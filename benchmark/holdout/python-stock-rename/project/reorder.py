from inventory import get_stock

REORDER_POINT = 5


def needs_reorder(sku):
    return get_stock(sku) < REORDER_POINT
