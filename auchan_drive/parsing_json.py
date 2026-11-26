"""Parsing des réponses JSON (provisoire : ira dans `auchan/parsing/`).

Règle : on échoue BRUYAMMENT (SchemaChanged) si un champ indispensable disparaît,
plutôt que de renvoyer un panier vide en silence.
"""

from __future__ import annotations

from typing import Any

from .domain.errors import SchemaChanged
from .domain.models import Cart, CartLine, Money, StoreContext


def req(d: Any, *path: str) -> Any:
    """Lit d[path[0]][path[1]]… ou lève SchemaChanged avec le chemin manquant."""
    cur = d
    for i, key in enumerate(path):
        if not isinstance(cur, dict) or key not in cur or cur[key] is None:
            raise SchemaChanged(f"champ manquant : {'.'.join(path[: i + 1])}")
        cur = cur[key]
    return cur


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
