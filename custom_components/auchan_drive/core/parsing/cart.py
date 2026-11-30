"""Panier : réponse JSON de GET /cart et de POST /cart/update (même format)."""

from __future__ import annotations

from ..models import Cart, CartLine, Money
from ._json import req


def _first_ean(product: dict) -> str | None:
    eans = product.get("eans") or []
    if not eans:
        return None
    first = eans[0]
    return first.get("value") if isinstance(first, dict) else str(first)


def _first_image(product: dict) -> str | None:
    """URL d'origine de la première image (CDN public), sinon None."""
    for image in product.get("images") or []:
        url = image.get("url") if isinstance(image, dict) else None
        if url:
            return url
    return None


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
                image=_first_image(product),
                packaging=None,  # absent du JSON du panier
            )
        )
    return Cart(
        cart_id=req(c, "id"),
        version=c.get("version"),
        lines=lines,
        total=Money.parse((c.get("prices") or {}).get("totalPrice")),
        revised=list(data.get("revisedItems") or []),
    )
