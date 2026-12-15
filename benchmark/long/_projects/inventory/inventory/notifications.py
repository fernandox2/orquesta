"""Messages to customers, queued in an outbox for the mail job."""

from .errors import ValidationError
from .settings import get_settings

TEMPLATES = {
    "order_placed": (
        "Order {order_id} received",
        "Hi {name}, we received your order {order_id} for {total}.",
    ),
    "order_paid": (
        "Payment for order {order_id}",
        "Hi {name}, we charged {total} for order {order_id}.",
    ),
    "order_shipped": (
        "Order {order_id} is on its way",
        "Hi {name}, order {order_id} shipped. Tracking number: {tracking}.",
    ),
    "order_cancelled": (
        "Order {order_id} cancelled",
        "Hi {name}, order {order_id} was cancelled.",
    ),
}


class Notifier:
    """Render templates and queue the messages."""

    def __init__(self, store):
        self.store = store

    def send(self, customer, template, **context):
        """Queue one message for a customer."""
        if template not in TEMPLATES:
            raise ValidationError(f"unknown template: {template}")
        settings = get_settings()
        subject, body = TEMPLATES[template]
        context["name"] = customer.name
        message = {
            "id": self.store.next_id("N"),
            "sender": settings.sender_email,
            "recipient": customer.email,
            "subject": f"[{settings.store_name}] {subject.format(**context)}",
            "body": body.format(**context),
        }
        self.store.put("outbox", message["id"], message)
        return message

    def outbox(self):
        """Queued messages, oldest first."""
        return self.store.all("outbox")
