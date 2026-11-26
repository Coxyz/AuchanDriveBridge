"""Schémas de sortie de l'API, construits à la main depuis les dataclasses du domaine.

Montants en centimes (`*_cents: int | None`). Jamais de numéro de carte en clair : seulement le
numéro masqué produit par le parseur.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from ..domain.models import Cart, CartLine, FavoriteShelf, Loyalty, Money, NextSlot, Product, ProductDetails


def cents(money: Money | None) -> int | None:
    return money.amount if money is not None else None


class _Out(BaseModel):
    model_config = ConfigDict(frozen=True)


class Fresh(_Out):
    """Toute réponse de lecture dit si elle vient d'un cache périmé (passerelle indisponible)."""

    stale: bool = False


class HealthOut(_Out):
    state: str
    last_success: str | None


class ProductOut(_Out):
    product_id: str
    offer_id: str | None
    seller_id: str | None
    reference: str | None
    name: str
    brand: str | None
    packaging: str | None
    price_cents: int | None
    unit_price: str | None
    available: bool
    stock: int | None
    url: str | None
    image: str | None


class SearchOut(Fresh):
    query: str
    products: list[ProductOut]


class ProductDetailsOut(Fresh):
    product_id: str
    reference: str | None
    sku: str | None
    ean: str | None
    url: str
    name: str
    brand: str | None
    packaging: str | None
    price_cents: int | None
    unit_price: str | None
    available: bool
    stock: int | None
    offer_id: str | None
    seller_id: str | None
    rating: float | None
    review_count: int | None
    breadcrumb: list[str]
    images: list[str]
    description: str | None
    sections: dict[str, dict[str, str]]
    nutrition: list[dict[str, str]]


class CartLineOut(_Out):
    line_id: str
    product_id: str
    offer_id: str
    name: str | None
    brand: str | None
    ean: str | None
    desired: int
    actual: int
    max_qty: int | None
    unit_price_cents: int | None
    total_cents: int | None


class CartOut(Fresh):
    cart_id: str
    version: int | None
    total_cents: int | None
    lines: list[CartLineOut]


class ShelfOut(_Out):
    name: str
    node_id: str | None
    products: list[ProductOut]


class FavoritesOut(Fresh):
    shelves: list[ShelfOut]


class LoyaltyOut(Fresh):
    balance_cents: int | None
    balance_date: str | None
    expires: str | None
    card_number_masked: str | None
    vouchers_to_activate: int | None
    vouchers_savings_cents: int | None
    challenges_balance_cents: int | None
    challenges_progress: str | None
    challenges_until: str | None


class SlotOut(_Out):
    text: str
    starts_at: str | None


class NextSlotOut(Fresh):
    slot: SlotOut | None


class ErrorOut(_Out):
    error: str
    detail: str


# ---------- convertisseurs ----------


def product_out(p: Product) -> ProductOut:
    return ProductOut(
        product_id=p.product_id,
        offer_id=p.offer_id,
        seller_id=p.seller_id,
        reference=p.reference,
        name=p.name,
        brand=p.brand,
        packaging=p.packaging,
        price_cents=cents(p.price),
        unit_price=p.unit_price,
        available=p.available,
        stock=p.stock,
        url=p.url,
        image=p.image,
    )


def search_out(query: str, products: list[Product]) -> SearchOut:
    return SearchOut(query=query, products=[product_out(p) for p in products])


def product_details_out(d: ProductDetails) -> ProductDetailsOut:
    return ProductDetailsOut(
        product_id=d.product_id,
        reference=d.reference,
        sku=d.sku,
        ean=d.ean,
        url=d.url,
        name=d.name,
        brand=d.brand,
        packaging=d.packaging,
        price_cents=cents(d.price),
        unit_price=d.unit_price,
        available=d.available,
        stock=d.stock,
        offer_id=d.offer_id,
        seller_id=d.seller_id,
        rating=d.rating,
        review_count=d.review_count,
        breadcrumb=list(d.breadcrumb),
        images=list(d.images),
        description=d.description,
        sections={k: dict(v) for k, v in d.sections.items()},
        nutrition=[dict(n) for n in d.nutrition],
    )


def cart_line_out(line: CartLine) -> CartLineOut:
    return CartLineOut(
        line_id=line.line_id,
        product_id=line.product_id,
        offer_id=line.offer_id,
        name=line.name,
        brand=line.brand,
        ean=line.ean,
        desired=line.desired,
        actual=line.actual,
        max_qty=line.max_qty,
        unit_price_cents=cents(line.unit_price),
        total_cents=cents(line.total),
    )


def cart_out(cart: Cart) -> CartOut:
    return CartOut(
        cart_id=cart.cart_id,
        version=cart.version,
        total_cents=cents(cart.total),
        lines=[cart_line_out(line) for line in cart.lines],
    )


def favorites_out(shelves: list[FavoriteShelf]) -> FavoritesOut:
    return FavoritesOut(
        shelves=[
            ShelfOut(name=s.name, node_id=s.node_id, products=[product_out(p) for p in s.products]) for s in shelves
        ]
    )


def loyalty_out(lo: Loyalty) -> LoyaltyOut:
    return LoyaltyOut(
        balance_cents=cents(lo.balance),
        balance_date=lo.balance_date,
        expires=lo.expires,
        card_number_masked=lo.card_number_masked,
        vouchers_to_activate=lo.vouchers_to_activate,
        vouchers_savings_cents=cents(lo.vouchers_savings),
        challenges_balance_cents=cents(lo.challenges_balance),
        challenges_progress=lo.challenges_progress,
        challenges_until=lo.challenges_until,
    )


def next_slot_out(slot: NextSlot | None) -> NextSlotOut:
    return NextSlotOut(slot=SlotOut(text=slot.text, starts_at=slot.starts_at) if slot is not None else None)
