"""Modèles et parsing des réponses JSON.

Règle : on échoue BRUYAMMENT (SchemaChanged) si un champ indispensable disparaît,
plutôt que de renvoyer un panier vide en silence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .errors import SchemaChanged


def req(d: Any, *path: str) -> Any:
    """Lit d[path[0]][path[1]]… ou lève SchemaChanged avec le chemin manquant."""
    cur = d
    for i, key in enumerate(path):
        if not isinstance(cur, dict) or key not in cur or cur[key] is None:
            raise SchemaChanged(f"champ manquant : {'.'.join(path[: i + 1])}")
        cur = cur[key]
    return cur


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


def parse_store(journey: dict) -> StoreContext | None:
    """Extrait le contexte « courses » (GROCERY) du journey : drive / retrait choisi."""
    for active in journey.get("activeContexts") or []:
        if active.get("type") != "GROCERY" or not active.get("context"):
            continue
        ctx = active["context"]
        seller = req(ctx, "seller")
        pos = ctx.get("pointOfService") or {}
        addr = pos.get("address") or {}
        return StoreContext(
            seller_id=req(seller, "id"),
            store_reference=(seller.get("storeReference") or {}).get("id"),
            name=pos.get("name") or seller.get("name"),
            channels=list(ctx.get("channels") or []),
            address=" ".join(x for x in (addr.get("line1"), addr.get("zipcode"), addr.get("city")) if x),
        )
    return None


def _first_ean(product: dict) -> str | None:
    eans = product.get("eans") or []
    if not eans:
        return None
    first = eans[0]
    return first.get("value") if isinstance(first, dict) else str(first)


def parse_cart(data: dict) -> Cart:
    """Parse la réponse de GET /cart et POST /cart/update (même format)."""
    c = req(data, "cart")
    lines = []
    for it in c.get("items") or []:
        product = it.get("product") or {}
        offering = req(it, "offering")
        prices = offering.get("prices") or {}
        lines.append(
            CartLine(
                line_id=req(it, "id"),
                product_id=req(it, "productId"),
                offer_id=req(it, "offerId"),
                name=product.get("name"),
                brand=(product.get("brand") or {}).get("name"),
                ean=_first_ean(product),
                desired=int(req(it, "desiredQuantity")),
                actual=int(offering.get("actualQuantity") or 0),
                max_qty=offering.get("maxQuantity"),
                unit_price=Money.parse(prices.get("price")),
                total=Money.parse(prices.get("totalPrice")),
            )
        )
    return Cart(
        cart_id=req(c, "id"),
        version=c.get("version"),
        lines=lines,
        total=Money.parse((c.get("prices") or {}).get("totalPrice")),
        revised=list(data.get("revisedItems") or []),
    )
