"""Wire the services of one store together."""

from dataclasses import dataclass

from .catalog import Catalog
from .customers import Customers
from .discounts import CouponBook
from .notifications import Notifier
from .orders import OrderService
from .payments import FakeGateway, PaymentService
from .pricing import PricingEngine
from .reports import ReportService
from .settings import Settings, load_settings
from .storage import JsonStore


@dataclass
class App:
    """Every service, sharing one data directory."""

    settings: Settings
    store: JsonStore
    catalog: Catalog
    customers: Customers
    coupons: CouponBook
    pricing: PricingEngine
    payments: PaymentService
    notifier: Notifier
    orders: OrderService
    reports: ReportService


def build_app(data_dir, settings=None, gateway=None):
    """Open a store. Without ``settings`` they are loaded for ``data_dir``."""
    settings = settings if settings is not None else load_settings(data_dir)
    store = JsonStore(data_dir)
    catalog = Catalog(store)
    customers = Customers(store)
    coupons = CouponBook(store)
    pricing = PricingEngine(catalog, coupons, settings)
    payments = PaymentService(store, gateway or FakeGateway())
    notifier = Notifier(store, Settings())
    orders = OrderService(store, catalog, customers, pricing, payments, notifier, settings)
    reports = ReportService(store, catalog, settings)
    return App(settings, store, catalog, customers, coupons, pricing, payments, notifier, orders, reports)
