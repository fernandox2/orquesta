def parse_quantity(value):
    if isinstance(value, bool):
        raise ValueError("quantity must not be a bool")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str):
        text = value.strip()
        if not (text.isascii() and text.isdigit()):
            raise ValueError("quantity must be ASCII digits")
        number = int(text)
    else:
        raise ValueError("unsupported quantity type")
    if number <= 0:
        raise ValueError("quantity must be positive")
    return number
