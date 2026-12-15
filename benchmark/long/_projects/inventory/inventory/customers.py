"""Customer records."""

from .discounts import TIER_PERCENT
from .errors import NotFoundError, ValidationError
from .models import Customer


class Customers:
    """Create and look up customers."""

    def __init__(self, store):
        self.store = store

    def add(self, name, email, tier="standard", country="ES"):
        """Register a customer with a unique email address."""
        if not name:
            raise ValidationError("a customer name is required")
        if "@" not in email:
            raise ValidationError(f"not an email address: {email}")
        _check_tier(tier)
        if any(item.email.casefold() == email.casefold() for item in self.list()):
            raise ValidationError(f"{email} is already registered")
        customer = Customer(self.store.next_id("C"), name, email, tier, country.upper())
        self._save(customer)
        return customer

    def get(self, customer_id):
        """Return the customer or raise NotFoundError."""
        data = self.store.get("customers", customer_id)
        if data is None:
            raise NotFoundError(f"unknown customer: {customer_id}")
        return Customer.from_dict(data)

    def list(self):
        """All customers ordered by identifier."""
        return [Customer.from_dict(data) for data in self.store.all("customers")]

    def set_tier(self, customer_id, tier):
        """Move a customer to another discount tier."""
        _check_tier(tier)
        customer = self.get(customer_id)
        customer.tier = tier
        self._save(customer)
        return customer

    def _save(self, customer):
        self.store.put("customers", customer.id, customer.to_dict())


def _check_tier(tier):
    if tier not in TIER_PERCENT:
        raise ValidationError(f"unknown tier: {tier}")
