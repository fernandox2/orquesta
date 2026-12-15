"""Records kept in the store. Amounts are integers in minor units."""

from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional

ORDER_PLACED = "placed"
ORDER_PAID = "paid"
ORDER_SHIPPED = "shipped"
ORDER_CANCELLED = "cancelled"
ORDER_STATUSES = (ORDER_PLACED, ORDER_PAID, ORDER_SHIPPED, ORDER_CANCELLED)


class Record:
    """Conversion to and from the dictionaries kept on disk."""

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        return cls(**data)


@dataclass
class Product(Record):
    """Something the shop sells: stocked, or a bundle of stocked products."""

    sku: str
    name: str
    price: int
    category: str = "standard"
    weight_grams: int = 0
    stock: int = 0
    reserved: int = 0
    active: bool = True
    components: Dict[str, int] = field(default_factory=dict)

    @property
    def is_bundle(self):
        return bool(self.components)

    @property
    def available(self):
        """Units that can still be ordered. Bundles keep none of their own."""
        return self.stock - self.reserved


@dataclass
class Customer(Record):
    """A person or company that places orders."""

    id: str
    name: str
    email: str
    tier: str = "standard"
    country: str = "ES"


@dataclass
class StockMovement(Record):
    """An entry in the stock audit trail."""

    id: str
    sku: str
    delta: int
    reason: str


@dataclass
class OrderLine(Record):
    """One product of an order, with the price and rates used at the time."""

    sku: str
    name: str
    category: str
    unit_price: int
    quantity: int
    discount_percent: int = 0
    tax_rate: int = 0

    @property
    def gross(self):
        """Price before any discount."""
        return self.unit_price * self.quantity


@dataclass
class Order(Record):
    """A customer's order and what was charged for it."""

    id: str
    customer_id: str
    currency: str
    tax_region: str
    placed_on: str
    lines: List[OrderLine] = field(default_factory=list)
    status: str = ORDER_PLACED
    coupon_code: Optional[str] = None
    coupon_percent: int = 0
    subtotal: int = 0
    discount_total: int = 0
    tax_total: int = 0
    shipping: int = 0
    total: int = 0
    payment_id: Optional[str] = None
    tracking: Optional[str] = None
    refunded: int = 0

    @classmethod
    def from_dict(cls, data):
        values = dict(data)
        values["lines"] = [OrderLine.from_dict(line) for line in values.get("lines", [])]
        return cls(**values)

    def demand(self):
        """Quantity of each SKU in the order."""
        return {line.sku: line.quantity for line in self.lines}


@dataclass
class Payment(Record):
    """A captured charge."""

    id: str
    order_id: str
    amount: int
    currency: str
    reference: str
    refunded: int = 0
    status: str = "captured"


@dataclass
class Coupon(Record):
    """A percentage off a whole order."""

    code: str
    percent: int
    min_subtotal: int = 0
    expires_on: Optional[str] = None
