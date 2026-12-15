"""Store configuration.

Values come from ``settings.json`` in the data directory, then from
``INVENTORY_*`` environment variables, then from explicit overrides. The
active configuration is shared by the whole process.
"""

import json
import os
from dataclasses import dataclass, fields, replace
from pathlib import Path

from .currency import minor_units
from .errors import ValidationError

ENV_PREFIX = "INVENTORY_"


@dataclass(frozen=True)
class Settings:
    """Configuration of one store."""

    store_name: str = "Harbor Supply"
    currency: str = "EUR"
    tax_region: str = "ES"
    free_shipping_threshold: int = 10000
    low_stock_threshold: int = 5
    max_order_lines: int = 50
    sender_email: str = "orders@example.invalid"


def _coerce(name, value, default):
    if isinstance(default, int):
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise ValidationError(f"{name} must be a whole number")
        if number < 0:
            raise ValidationError(f"{name} cannot be negative")
        return number
    return str(value)


def _file_values(data_dir):
    if data_dir is None:
        return {}
    path = Path(data_dir) / "settings.json"
    if not path.exists():
        return {}
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise ValidationError(f"{path} is not valid JSON")
    if not isinstance(values, dict):
        raise ValidationError(f"{path} must contain an object")
    return values


def load_settings(data_dir=None, environ=None, **overrides):
    """Build a Settings object from the file, the environment and overrides."""
    environ = os.environ if environ is None else environ
    defaults = {item.name: item.default for item in fields(Settings)}
    values = _file_values(data_dir)
    for name in defaults:
        key = ENV_PREFIX + name.upper()
        if key in environ:
            values[name] = environ[key]
    values.update(overrides)
    unknown = sorted(set(values) - set(defaults))
    if unknown:
        raise ValidationError("unknown settings: " + ", ".join(unknown))
    settings = Settings(**{name: _coerce(name, value, defaults[name]) for name, value in values.items()})
    minor_units(settings.currency)
    return settings


_current = None


def get_settings():
    """Return the active configuration, loading it on first use."""
    global _current
    if _current is None:
        _current = load_settings()
    return _current


def configure(settings=None, **overrides):
    """Replace the active configuration."""
    global _current
    base = settings if settings is not None else get_settings()
    _current = replace(base, **overrides) if overrides else base
    return _current


def reset_settings():
    """Forget the active configuration so it is loaded again."""
    global _current
    _current = None
