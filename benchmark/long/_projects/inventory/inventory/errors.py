"""Errors raised by the library. The command line reports them without a traceback."""


class InventoryError(Exception):
    """Base class for every expected failure."""


class ValidationError(InventoryError):
    """The input cannot be accepted."""


class NotFoundError(InventoryError):
    """No record has the requested identifier."""


class CurrencyError(ValidationError):
    """The currency is not supported."""


class TaxError(ValidationError):
    """There is no tax table for the region."""


class CouponError(ValidationError):
    """The coupon cannot be applied to this order."""


class OutOfStockError(InventoryError):
    """There is not enough stock to reserve."""


class OrderStateError(InventoryError):
    """The order's status does not allow the operation."""


class PaymentError(InventoryError):
    """The gateway refused the charge or the refund."""


class StorageError(InventoryError):
    """A data file cannot be read."""
