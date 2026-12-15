"""Charges and refunds through a payment gateway."""

from .errors import NotFoundError, PaymentError
from .models import Payment


class FakeGateway:
    """Stand-in for the card processor, used until the real contract is signed.

    Tokens that start with ``decline`` are refused.
    """

    def __init__(self):
        self.calls = []

    def charge(self, amount, currency, token):
        self.calls.append(("charge", amount, currency))
        if not token or token.startswith("decline"):
            raise PaymentError("the card was declined")
        return f"ch_{len(self.calls):06d}"

    def refund(self, reference, amount):
        self.calls.append(("refund", reference, amount))


class PaymentService:
    """Keep a record of what was charged and returned."""

    def __init__(self, store, gateway):
        self.store = store
        self.gateway = gateway

    def charge(self, order_id, amount, currency, token):
        """Capture a payment for an order."""
        if amount <= 0:
            raise PaymentError("there is nothing to charge")
        reference = self.gateway.charge(amount, currency, token)
        payment = Payment(self.store.next_id("P"), order_id, amount, currency, reference)
        self._save(payment)
        return payment

    def get(self, payment_id):
        """Return the payment or raise NotFoundError."""
        data = self.store.get("payments", payment_id)
        if data is None:
            raise NotFoundError(f"unknown payment: {payment_id}")
        return Payment.from_dict(data)

    def refund(self, payment_id, amount):
        """Return part or all of a payment."""
        payment = self.get(payment_id)
        if amount <= 0 or amount > payment.amount - payment.refunded:
            raise PaymentError("the refund is larger than what is left of the payment")
        self.gateway.refund(payment.reference, amount)
        payment.refunded += amount
        payment.status = "refunded" if payment.refunded == payment.amount else "partially_refunded"
        self._save(payment)
        return payment

    def _save(self, payment):
        self.store.put("payments", payment.id, payment.to_dict())
