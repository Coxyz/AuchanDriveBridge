"""Modèles du domaine : dataclasses pures, sans I/O."""

from __future__ import annotations

import datetime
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


@dataclass
class Loyalty:
    balance: Money | None  # cagnotte Waaoh!
    balance_date: str | None  # « au 21/11/2026 »
    expires: str | None  # « Jusqu'au 31/01/28 »
    vouchers_to_activate: int | None
    vouchers_savings: Money | None
    challenges_balance: Money | None
    challenges_progress: str | None  # ex. « 0 / 10 »
    challenges_until: str | None


@dataclass(frozen=True)
class Product:
    """Vignette produit d'une page de recherche ou d'un rayon."""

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
    image: str | None = None  # image d'origine sur le CDN public


@dataclass(frozen=True)
class ProductFeature:
    """Ligne d'une caractéristique de la fiche produit ; `label` None pour une valeur seule (« Ingrédients »)."""

    label: str | None
    value: str


@dataclass(frozen=True)
class ProductSection:
    """Bloc de caractéristiques de la fiche (« Informations pratiques », « Origine »…)."""

    title: str
    features: tuple[ProductFeature, ...]


@dataclass(frozen=True)
class NutritionRow:
    name: str  # « Matières grasses »
    value: str  # « 1 g »


@dataclass(frozen=True)
class Nutrition:
    """Tableau des valeurs nutritionnelles : `base` = quantité de référence (« 100 g »), None si illisible."""

    base: str | None
    rows: tuple[NutritionRow, ...]


@dataclass(frozen=True)
class ProductDetail:
    """Fiche produit (page `/…/pr-<référence>`) : catalogue public seulement, rien du compte."""

    product_id: str | None
    reference: str | None
    name: str | None
    brand: str | None
    packaging: str | None
    price: Money | None
    unit_price: str | None  # prix au kilo ou au litre, tel qu'affiché (« 11,48€ / kg »)
    images: tuple[str, ...]  # images d'origine sur le CDN public, dans l'ordre de la galerie
    nutriscore: str | None  # « A » à « E »
    rating: float | None  # note moyenne sur 5
    reviews: int | None  # nombre d'avis
    description: str | None
    sections: tuple[ProductSection, ...]
    nutrition: Nutrition | None
    ean: str | None
    url: str  # adresse absolue de la page, sans chaîne de requête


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
    image: str | None = None  # image d'origine sur le CDN public (1re de `product.images`)
    packaging: str | None = None  # conditionnement (« 6x1l »), absent du JSON du panier


@dataclass
class Cart:
    cart_id: str
    version: int | None
    lines: list[CartLine]
    total: Money | None
    revised: list[Any] = field(default_factory=list)

    def line_for(self, product_id: str) -> CartLine | None:
        return next((line for line in self.lines if line.product_id == product_id), None)


@dataclass
class UpdateResult:
    requested: int
    cart: Cart
    line: CartLine | None


@dataclass(frozen=True)
class NextSlot:
    """Prochain créneau proposé (lu dans le fragment « Dès … »)."""

    text: str
    starts_at: str | None


@dataclass(frozen=True)
class ShoppingList:
    """Liste de courses du compte (« Favoris », …)."""

    list_id: str
    name: str


@dataclass(frozen=True)
class OrderSummary:
    """Commande de l'historique : identifiant (`AROM-<n>`), état affiché (« Retirée », « Annulée »…) et date de la
    commande (référence « Commande n° … du 1 janvier 2026 ») ; None si elle est illisible."""

    order_id: str
    state: str | None
    date: datetime.date | None = None


@dataclass
class OrderHistory:
    """Commandes récentes ; `unknown` : page non reconnue (la liste vide ne veut alors rien dire)."""

    orders: list[OrderSummary]
    unknown: bool = False
