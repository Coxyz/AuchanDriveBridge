"""Modèles du domaine : dataclasses pures, sans I/O."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Money:
    amount: int  # en centimes
    currency: str = "EUR"

    @classmethod
    def parse(cls, d: Any) -> Money | None:
        if isinstance(d, dict) and isinstance(d.get("amount"), int):
            return cls(d["amount"], d.get("currency") or "EUR")
        return None

    def __str__(self) -> str:
        euros = f"{self.amount / 100:.2f}".replace(".", ",")
        return f"{euros} €" if self.currency == "EUR" else f"{euros} {self.currency}"


@dataclass(frozen=True)
class StoreContext:
    seller_id: str
    store_reference: str | None
    name: str | None
    channels: list[str]
    address: str


@dataclass(frozen=True)
class Product:
    product_id: str
    offer_id: str | None
    seller_id: str | None
    name: str
    brand: str | None
    packaging: str | None
    price: Money | None
    unit_price: str | None
    available: bool
    stock: int | None
    reference: str | None  # ex. C1815434 (dans l'URL /…/pr-C1815434)
    url: str | None
    image: str | None = None  # image d'origine sur le CDN (voir parsing.image_url pour la taille)


@dataclass
class ProductDetails:
    """Tout ce que la fiche produit expose (page /{slug}/pr-{ref})."""

    product_id: str
    reference: str | None
    sku: str | None
    ean: str | None
    url: str
    name: str
    brand: str | None
    packaging: str | None
    price: Money | None
    unit_price: str | None
    available: bool
    stock: int | None
    offer_id: str | None
    seller_id: str | None
    rating: float | None
    review_count: int | None
    breadcrumb: list[str]
    images: list[str]  # URLs d'origine (JPEG pleine résolution)
    description: str | None
    sections: dict[str, dict[str, str]]  # {"Caractéristiques": {"Ingrédients": "…", "Origine": "…"}}
    nutrition: list[dict[str, str]]  # [{"nutriment": "Glucides", "pour_100": "4,8 g", "ajr": ""}]


@dataclass
class FavoriteShelf:
    """Un rayon de la page « Mes produits préférés »."""

    name: str
    node_id: str | None  # ex. n12
    products: list[Product]


@dataclass
class Loyalty:
    balance: Money | None  # cagnotte Waaoh!
    balance_date: str | None  # « au 21/11/2026 »
    expires: str | None  # « Jusqu'au 31/01/28 »
    card_number_masked: str | None
    vouchers_to_activate: int | None
    vouchers_savings: Money | None
    challenges_balance: Money | None
    challenges_progress: str | None  # ex. « 0 / 10 »
    challenges_until: str | None


@dataclass(frozen=True)
class CartLine:
    line_id: str
    product_id: str
    offer_id: str
    name: str | None
    brand: str | None
    ean: str | None
    desired: int
    actual: int
    max_qty: int | None
    unit_price: Money | None
    total: Money | None


@dataclass
class Cart:
    cart_id: str
    version: int | None
    lines: list[CartLine]
    total: Money | None
    revised: list[Any] = field(default_factory=list)

    def line_for(self, product_id: str) -> CartLine | None:
        return next((line for line in self.lines if line.product_id == product_id), None)

    def quantity_of(self, product_id: str | None) -> int:
        """Quantité atteinte d'un produit : max(desired, actual) de sa ligne ; 0 si absente."""
        line = self.line_for(product_id) if product_id else None
        return max(line.desired, line.actual) if line is not None else 0


@dataclass
class UpdateResult:
    requested: int
    cart: Cart
    line: CartLine | None

    @property
    def actual(self) -> int:
        return self.line.actual if self.line else 0

    @property
    def ok(self) -> bool:
        return self.actual == self.requested


@dataclass(frozen=True)
class NextSlot:
    """Prochain créneau proposé (lu dans le fragment « Dès … »)."""

    text: str
    starts_at: str | None
