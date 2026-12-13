DEFAULTS = {"currency": "USD"}


def load_config(overrides=None):
    config = dict(DEFAULTS)
    config.update(overrides or {})
    return config
