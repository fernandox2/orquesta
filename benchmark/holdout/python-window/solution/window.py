def _check_int(value, name):
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer")
    if value < 0:
        raise ValueError(f"{name} must not be negative")


def take_window(items, offset, count):
    _check_int(offset, "offset")
    _check_int(count, "count")
    return list(items[offset:offset + count])
