def merge_options(defaults, overrides):
    merged = dict(defaults)
    merged.update(overrides)
    return merged
