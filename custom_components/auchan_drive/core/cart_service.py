"""Fixer la quantité d'une ligne du panier.

Le panier sur le site fait foi : il est relu avant toute écriture. L'écriture passe par
`CartApi.update` (quantité CIBLE).
"""

from __future__ import annotations

from .cart import CartItemUpdate
from .client import AuchanClient
from .errors import NoStoreSelected
from .limits import check_line_quantity
from .models import UpdateResult


def set_quantity(
    client: AuchanClient,
    product_id: str,
    offer_id: str,
    quantity: int,
    *,
    seller_id: str | None = None,
) -> UpdateResult:
    """Fixe la quantité CIBLE d'un produit (0 = retirer). Idempotent par construction.

    `seller_id` : vendeur déjà connu ; sinon lu dans le drive du compte, seulement s'il faut écrire.
    """
    check_line_quantity(quantity)

    cart = client.cart.get()  # on relit avant d'écrire
    line = cart.line_for(product_id)
    if line is None and quantity == 0:
        return UpdateResult(requested=0, cart=cart, line=None)
    if seller_id is None:
        store = client.account.store()
        if store is None:
            raise NoStoreSelected
        seller_id = store.seller_id

    item = CartItemUpdate(product_id, offer_id, quantity, line.line_id if line is not None else None)
    new_cart = client.cart.update(cart, [item], seller_id)
    return UpdateResult(requested=quantity, cart=new_cart, line=new_cart.line_for(product_id))
