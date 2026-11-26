"""Écritures du panier (provisoire : le service complet arrive avec la synchro, Tâche 9)."""

from __future__ import annotations

from ..auchan.cart import CartItemUpdate
from ..auchan.client import AuchanClient
from ..domain.errors import AuchanError
from ..domain.limits import check_line_quantity
from ..domain.models import UpdateResult


def set_quantity(
    client: AuchanClient,
    product_id: str,
    offer_id: str,
    quantity: int,
    *,
    force: bool = False,
    seller_id: str | None = None,
) -> UpdateResult:
    """Fixe la quantité CIBLE d'un produit (0 = retirer). Idempotent par construction."""
    check_line_quantity(quantity, force=force)

    cart = client.cart.get()  # le panier sur le site fait foi : on le relit avant d'écrire
    line = cart.line_for(product_id)
    if line is None and quantity == 0:
        return UpdateResult(requested=0, cart=cart, line=None)
    if seller_id is None:
        store = client.account.store()
        if store is None:
            raise AuchanError("aucun drive choisi : lance `auchan login` (ou `set-store` en anonyme)")
        seller_id = store.seller_id

    item = CartItemUpdate(product_id, offer_id, quantity, line.line_id if line is not None else None)
    new_cart = client.cart.update(cart, [item], seller_id)
    return UpdateResult(requested=quantity, cart=new_cart, line=new_cart.line_for(product_id))
