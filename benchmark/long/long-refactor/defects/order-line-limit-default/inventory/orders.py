"""The life of an order: placed, paid, shipped or cancelled."""

from datetime import date

from .currency import format_money
from .errors import NotFoundError, OrderStateError, ValidationError
from .models import ORDER_CANCELLED, ORDER_PAID, ORDER_PLACED, ORDER_SHIPPED, ORDER_STATUSES, Order
from .settings import Settings
from .shipping import shipping_cost, zone_for


def merge_items(items):
    """Add up repeated SKUs, keeping the order in which they first appear."""
    demand = {}
    for sku, quantity in items:
        if type(quantity) is not int or quantity <= 0:
            raise ValidationError("quantity must be a positive whole number")
        demand[sku] = demand.get(sku, 0) + quantity
    return demand


class OrderService:
    """Coordinate pricing, stock, payments and notifications."""

    def __init__(self, store, catalog, customers, pricing, payments, notifier, settings):
        self.store = store
        self.catalog = catalog
        self.customers = customers
        self.pricing = pricing
        self.payments = payments
        self.notifier = notifier
        self.settings = settings

    def place(self, customer_id, items, coupon_code=None, country=None, today=None):
        """Price the items, reserve their stock and record the order."""
        settings = self.settings
        customer = self.customers.get(customer_id)
        demand = merge_items(items)
        if not demand:
            raise ValidationError("an order needs at least one item")
        if len(demand) > Settings.max_order_lines:
            raise ValidationError(f"an order takes at most {Settings.max_order_lines} lines")
        today = today or date.today()
        quote = self.pricing.quote(customer, list(demand.items()), coupon_code, today)
        weight = sum(self.catalog.get(sku).weight_grams * quantity for sku, quantity in demand.items())
        zone = zone_for(country or customer.country, settings.tax_region)
        shipping = shipping_cost(
            weight, zone, settings.currency, quote.merchandise_total, settings.free_shipping_threshold,
        )
        self.catalog.reserve(demand)
        order = Order(
            id=self.store.next_id("O"),
            customer_id=customer.id,
            currency=quote.currency,
            tax_region=quote.tax_region,
            placed_on=today.isoformat(),
            lines=[priced.line for priced in quote.lines],
            coupon_code=quote.coupon_code,
            coupon_percent=quote.coupon_percent,
            subtotal=quote.subtotal,
            discount_total=quote.discount_total,
            tax_total=quote.tax_total,
            shipping=shipping,
            total=quote.merchandise_total + quote.tax_total + shipping,
        )
        self._save(order)
        self._notify(order, "order_placed")
        return order

    def get(self, order_id):
        """Return the order or raise NotFoundError."""
        data = self.store.get("orders", order_id)
        if data is None:
            raise NotFoundError(f"unknown order: {order_id}")
        return Order.from_dict(data)

    def list(self, status=None, customer_id=None):
        """Orders by identifier, optionally filtered."""
        if status is not None and status not in ORDER_STATUSES:
            raise ValidationError(f"unknown status: {status}")
        orders = [Order.from_dict(data) for data in self.store.all("orders")]
        return [
            order for order in orders
            if (status is None or order.status == status)
            and (customer_id is None or order.customer_id == customer_id)
        ]

    def pay(self, order_id, token):
        """Charge the order's total."""
        order = self._expect(order_id, (ORDER_PLACED,))
        payment = self.payments.charge(order.id, order.total, order.currency, token)
        order.status = ORDER_PAID
        order.payment_id = payment.id
        self._save(order)
        self._notify(order, "order_paid")
        return order

    def ship(self, order_id, tracking):
        """Send a paid order and take its stock out."""
        order = self._expect(order_id, (ORDER_PAID,))
        if not tracking:
            raise ValidationError("a tracking number is required")
        self.catalog.commit(order.demand())
        order.status = ORDER_SHIPPED
        order.tracking = tracking
        self._save(order)
        self._notify(order, "order_shipped", tracking=tracking)
        return order

    def cancel(self, order_id):
        """Cancel an order that has not shipped, refunding any payment."""
        order = self._expect(order_id, (ORDER_PLACED, ORDER_PAID))
        if order.status == ORDER_PAID and order.total > order.refunded:
            self.payments.refund(order.payment_id, order.total - order.refunded)
            order.refunded = order.total
        self.catalog.release(order.demand())
        order.status = ORDER_CANCELLED
        self._save(order)
        self._notify(order, "order_cancelled")
        return order

    def refund(self, order_id, amount):
        """Return money without changing the order's status."""
        order = self._expect(order_id, (ORDER_PAID, ORDER_SHIPPED))
        self.payments.refund(order.payment_id, amount)
        order.refunded += amount
        self._save(order)
        return order

    def _expect(self, order_id, statuses):
        order = self.get(order_id)
        if order.status not in statuses:
            raise OrderStateError(f"order {order.id} is {order.status}")
        return order

    def _notify(self, order, template, **context):
        customer = self.customers.get(order.customer_id)
        total = format_money(order.total, order.currency)
        self.notifier.send(customer, template, order_id=order.id, total=total, **context)

    def _save(self, order):
        self.store.put("orders", order.id, order.to_dict())
