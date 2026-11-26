"""Drive choisi : contexte GROCERY de la réponse JSON de /journey (et de /journey/update)."""

from __future__ import annotations

from ...domain.models import StoreContext
from ._json import req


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
