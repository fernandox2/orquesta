DEFAULTS = {"currency": "USD", "tax_percent": 0}


def load_config(overrides=None):
    config = dict(DEFAULTS)
    config.update(overrides or {})
    return config
