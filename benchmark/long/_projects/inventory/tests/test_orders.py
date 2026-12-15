from inventory.errors import OrderStateError, PaymentError
from tests.support import AppCase


class OrderTests(AppCase):
    def test_placing_reserves_stock_and_adds_shipping(self):
        self.app.coupons.add("spring", 10)
        order = self.place(("MUG", 1), ("MUG", 1), coupon_code="spring")
        self.assertEqual((order.shipping, order.total), (450, 2628))
        self.assertEqual(self.app.catalog.available("MUG"), 98)
        self.assertEqual(len(self.app.notifier.outbox()), 1)

    def test_paying_and_shipping_consumes_stock(self):
        order = self.place(("BOOK", 2))
        self.app.orders.pay(order.id, "tok")
        self.app.orders.ship(order.id, "TRACK1")
        product = self.app.catalog.get("BOOK")
        self.assertEqual((product.stock, product.reserved), (2, 0))

    def test_cancelling_a_paid_order_refunds_it(self):
        order = self.place(("BOOK", 2))
        self.app.orders.pay(order.id, "tok")
        cancelled = self.app.orders.cancel(order.id)
        self.assertEqual(cancelled.refunded, order.total)
        self.assertEqual(self.app.catalog.available("BOOK"), 4)

    def test_a_declined_card_leaves_the_order_placed(self):
        order = self.place(("MUG", 1))
        with self.assertRaises(PaymentError):
            self.app.orders.pay(order.id, "decline")
        self.assertEqual(self.app.orders.get(order.id).status, "placed")

    def test_an_unpaid_order_cannot_ship(self):
        order = self.place(("MUG", 1))
        with self.assertRaises(OrderStateError):
            self.app.orders.ship(order.id, "TRACK1")
