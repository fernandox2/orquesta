"""Products, bundles and their stock."""

from .errors import NotFoundError, OutOfStockError, ValidationError
from .models import Product, StockMovement


def _positive(quantity):
    if type(quantity) is not int or quantity <= 0:
        raise ValidationError("quantity must be a positive whole number")


def _not_negative(value, name):
    if type(value) is not int or value < 0:
        raise ValidationError(f"{name} must be zero or a positive whole number")


class Catalog:
    """Products, stock levels and reservations."""

    def __init__(self, store):
        self.store = store

    def add_product(self, sku, name, price, category="standard", weight_grams=0, stock=0):
        """Create a product. The SKU cannot be reused."""
        if not sku or not sku.strip() or ":" in sku:
            raise ValidationError("a SKU is required and cannot contain ':'")
        if not name:
            raise ValidationError("a product name is required")
        _not_negative(price, "price")
        _not_negative(weight_grams, "weight")
        _not_negative(stock, "stock")
        if self.store.get("products", sku) is not None:
            raise ValidationError(f"product {sku} already exists")
        product = Product(sku, name, price, category, weight_grams, stock)
        self._save(product)
        if stock:
            self._record(sku, stock, "initial stock")
        return product

    def add_bundle(self, sku, name, price, components, category="bundles"):
        """Create a bundle from ``components``, a dict of SKU to quantity."""
        if not components:
            raise ValidationError("a bundle needs at least one component")
        weight = 0
        for component_sku, quantity in components.items():
            _positive(quantity)
            data = self.store.get("products", component_sku)
            if data is None:
                raise ValidationError(f"unknown component: {component_sku}")
            component = Product.from_dict(data)
            if component.is_bundle:
                raise ValidationError(f"{component_sku} is a bundle and cannot be a component")
            weight += component.weight_grams * quantity
        product = self.add_product(sku, name, price, category, weight)
        product.components = dict(components)
        self._save(product)
        return product

    def get(self, sku):
        """Return the product or raise NotFoundError."""
        data = self.store.get("products", sku)
        if data is None:
            raise NotFoundError(f"unknown product: {sku}")
        return Product.from_dict(data)

    def find(self, category=None, include_inactive=False):
        """List products and bundles ordered by SKU."""
        products = [Product.from_dict(data) for data in self.store.all("products")]
        return [
            product for product in products
            if (include_inactive or product.active) and (category is None or product.category == category)
        ]

    def search(self, text):
        """List active products whose SKU or name contains the text."""
        needle = text.casefold()
        return [
            product for product in self.find()
            if needle in product.sku.casefold() or needle in product.name.casefold()
        ]

    def set_price(self, sku, price):
        """Change the price for future orders."""
        _not_negative(price, "price")
        product = self.get(sku)
        product.price = price
        self._save(product)
        return product

    def deactivate(self, sku):
        """Stop selling a product without losing its history."""
        product = self.get(sku)
        product.active = False
        self._save(product)

    def receive(self, sku, quantity, reason="receipt"):
        """Add stock that arrived."""
        _positive(quantity)
        return self.adjust(sku, quantity, reason)

    def adjust(self, sku, delta, reason):
        """Correct the stock level, never below what is reserved."""
        product = self.get(sku)
        if product.is_bundle:
            raise ValidationError(f"{sku} is a bundle; adjust its components")
        if product.stock + delta < product.reserved:
            raise ValidationError(f"{sku} has {product.reserved} units reserved")
        product.stock += delta
        self._save(product)
        self._record(sku, delta, reason)
        return product

    def movements(self, sku=None):
        """Return the stock audit trail, oldest first."""
        movements = [StockMovement.from_dict(data) for data in self.store.all("movements")]
        return [item for item in movements if sku is None or item.sku == sku]

    def available(self, sku):
        """Units of a product or bundle that can still be ordered."""
        product = self.get(sku)
        if not product.is_bundle:
            return product.available
        return min(self.get(part).available // each for part, each in product.components.items())

    def reserve(self, demand):
        """Reserve stock for every SKU in ``demand``, or for none of them."""
        products = []
        for sku, quantity in self._stocked(demand).items():
            product = self.get(sku)
            if product.available < quantity:
                raise OutOfStockError(f"{sku}: {quantity} requested, {product.available} available")
            products.append((product, quantity))
        for product, quantity in products:
            product.reserved += quantity
            self._save(product)

    def release(self, demand):
        """Give back reserved stock."""
        for sku, quantity in self._stocked(demand).items():
            product = self.get(sku)
            product.reserved = max(product.reserved - quantity, 0)
            self._save(product)

    def commit(self, demand):
        """Take reserved stock out of the warehouse."""
        for sku, quantity in self._stocked(demand).items():
            product = self.get(sku)
            product.reserved = max(product.reserved - quantity, 0)
            product.stock -= quantity
            self._save(product)
            self._record(sku, -quantity, "shipment")

    def low_stock(self, threshold):
        """Active stocked products with at most ``threshold`` units available."""
        return [
            product for product in self.find()
            if not product.is_bundle and product.available <= threshold
        ]

    def _stocked(self, demand):
        """Replace bundles with their components and add up the quantities."""
        totals = {}
        for sku, quantity in demand.items():
            _positive(quantity)
            for part, each in (self.get(sku).components or {sku: 1}).items():
                totals[part] = totals.get(part, 0) + quantity * each
        return totals

    def _save(self, product):
        self.store.put("products", product.sku, product.to_dict())

    def _record(self, sku, delta, reason):
        movement = StockMovement(self.store.next_id("M"), sku, delta, reason)
        self.store.put("movements", movement.id, movement.to_dict())
