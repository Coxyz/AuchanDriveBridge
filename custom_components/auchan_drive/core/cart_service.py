"""Fixer la quantité d'une ligne du panier.

Le panier sur le site fait foi : il est relu avant toute écriture. L'écriture passe par
`CartApi.update` (quantité CIBLE).
"""

from __future__ import annotations

from .cart import CartItemUpdate
from .client import AuchanClient
from .errors import CartChanged, NoStoreSelected
from .limits import check_line_quantity
from .models import CartLine, UpdateResult


def current_quantity(line: CartLine | None) -> int:
    """Quantité d'une ligne telle qu'une carte la montre : la plus grande de `desired` et `actual` ; 0 si absente."""
    return 0 if line is None else max(line.desired, line.actual)


def set_quantity(
    client: AuchanClient,
    product_id: str,
    offer_id: str,
    quantity: int,
    *,
    seller_id: str | None = None,
    expected: int | None = None,
) -> UpdateResult:
    """Fixe la quantité CIBLE d'un produit (0 = retirer). Idempotent par construction.

    `seller_id` : vendeur déjà connu ; sinon lu dans le drive du compte, seulement s'il faut écrire.
    `expected` : quantité que l'appelant croyait au panier (calculée sur un instantané qui peut dater). Si le
    panier relu en a une autre (`current_quantity`), rien n'est écrit et `CartChanged` est levée : une cible
    calculée sur un panier périmé monterait ou baisserait une quantité que personne n'a demandée.
    Cible égale à la quantité demandée de la ligne (ou retrait d'une ligne absente) : aucune écriture.
    """
    check_line_quantity(quantity)

    cart = client.cart.get()  # on relit avant d'écrire
    line = cart.line_for(product_id)
    if expected is not None and current_quantity(line) != expected:
        raise CartChanged
    if (line is None and quantity == 0) or (line is not None and line.desired == quantity):
        return UpdateResult(requested=quantity, cart=cart, line=line)  # rien à faire
    if seller_id is None:
        store = client.account.store()
        if store is None:
            raise NoStoreSelected
        seller_id = store.seller_id

    item = CartItemUpdate(product_id, offer_id, quantity, line.line_id if line is not None else None)
    new_cart = client.cart.update(cart, [item], seller_id)
    return UpdateResult(requested=quantity, cart=new_cart, line=new_cart.line_for(product_id))
