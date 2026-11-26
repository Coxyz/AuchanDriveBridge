"""Service panier : fixer une quantité, synchroniser une liste de courses.

Le panier sur le site fait foi : il est relu avant toute écriture. Les écritures passent par
`CartApi.update` (quantités CIBLES), en un seul appel si `config.CART_BATCH_UPDATE`.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from .. import config
from ..auchan.cart import CartItemUpdate
from ..auchan.client import AuchanClient
from ..domain.errors import ApiError, AuchanError
from ..domain.limits import DEFAULT_MAX_CART_CENTS, check_line_quantity
from ..domain.models import Cart, UpdateResult
from ..domain.sync import ItemStatus, Mapping, PlannedItem, WantedItem, plan_sync


@dataclass
class SyncResult:
    items: list[PlannedItem]  # statut final par article de la liste
    cart: Cart  # panier après les écritures


class CartService:
    def __init__(
        self,
        client: AuchanClient,
        *,
        max_cart_cents: int = DEFAULT_MAX_CART_CENTS,
        seller_id: str | None = None,
        batch: bool | None = None,
    ):
        """`seller_id` : vendeur déjà connu (sinon lu une fois dans le drive du compte).
        `batch` : écriture groupée ; par défaut `config.CART_BATCH_UPDATE`."""
        self.client = client
        self.max_cart_cents = max_cart_cents
        self._seller_id = seller_id
        self.batch = config.CART_BATCH_UPDATE if batch is None else batch

    def _seller(self) -> str:
        if self._seller_id is None:
            store = self.client.account.store()
            if store is None:
                raise AuchanError("aucun drive choisi : lance `auchan login` (ou `set-store` en anonyme)")
            self._seller_id = store.seller_id
        return self._seller_id

    # ---------- une ligne ----------

    def set_quantity(self, product_id: str, offer_id: str, quantity: int, *, force: bool = False) -> UpdateResult:
        """Fixe la quantité CIBLE d'un produit (0 = retirer). Idempotent par construction."""
        check_line_quantity(quantity, force=force)

        cart = self.client.cart.get()  # on relit avant d'écrire
        line = cart.line_for(product_id)
        if line is None and quantity == 0:
            return UpdateResult(requested=0, cart=cart, line=None)
        seller_id = self._seller()

        item = CartItemUpdate(product_id, offer_id, quantity, line.line_id if line is not None else None)
        new_cart = self.client.cart.update(cart, [item], seller_id)
        return UpdateResult(requested=quantity, cart=new_cart, line=new_cart.line_for(product_id))

    # ---------- synchro d'une liste ----------

    def sync(self, wanted: list[WantedItem], mappings: dict[str, Mapping]) -> SyncResult:
        """Monte le panier aux quantités voulues (jamais de baisse ni de retrait).

        Panier lu une fois ; écritures groupées si possible, sinon article par article, chacune sur
        le panier renvoyé par la précédente. Lot refusé : relecture du panier (le lot a pu passer en
        partie), puis repli article par article sur le panier relu.
        """
        cart = self.client.cart.get()
        plan = plan_sync(cart, wanted, mappings, max_cart_cents=self.max_cart_cents)
        todo = plan.updates()
        if not todo:
            return SyncResult(list(plan.items), cart)

        seller_id = self._seller()
        errors: dict[str, str] = {}  # product_id → raison du refus
        if self.batch and len(todo) > 1:
            try:
                cart = self.client.cart.update(cart, [_item(cart, p) for p in todo], seller_id)
            except ApiError:
                # Lot refusé : on relit (un lot a pu passer en partie) puis on isole le fautif.
                cart, errors = self._one_by_one(self.client.cart.get(), todo, seller_id)
        else:
            cart, errors = self._one_by_one(cart, todo, seller_id)

        final: dict[str, PlannedItem] = {}
        for planned in todo:
            pid = _pid(planned)
            # La quantité atteinte prime sur une erreur (ex. lot passé en partie avant l'erreur).
            if _reached(cart, pid) >= planned.target:
                final[pid] = replace(planned, status=ItemStatus.UPDATED, reason=None)
            else:
                reason = errors.get(pid, "quantite_non_atteinte")
                final[pid] = replace(planned, status=ItemStatus.UNAVAILABLE, reason=reason)

        items: list[PlannedItem] = []
        for planned in plan.items:
            done = final.get(_pid(planned)) if planned.status == ItemStatus.UPDATE else None
            if done is None:
                items.append(planned)  # pas écrit : statut du plan
            elif any(planned is p for p in todo):
                items.append(done)
            else:  # doublon `meme_produit` : suit sa 1re occurrence
                items.append(replace(planned, status=done.status, reason=done.reason or "meme_produit"))
        return SyncResult(items, cart)

    def _one_by_one(self, cart: Cart, todo: list[PlannedItem], seller_id: str) -> tuple[Cart, dict[str, str]]:
        """Une écriture par article, sur le panier renvoyé par la précédente.

        Un article dont la ligne atteint (ou dépasse) déjà sa cible n'est pas écrit : jamais de baisse.
        Une erreur sans code Auchan (panne serveur) arrête le repli : les articles restants prennent
        la même raison, sans écritures vouées à l'échec.
        """
        errors: dict[str, str] = {}
        for index, planned in enumerate(todo):
            if _reached(cart, _pid(planned)) >= planned.target:
                continue
            try:
                cart = self.client.cart.update(cart, [_item(cart, planned)], seller_id)
            except ApiError as exc:
                if exc.code is None:
                    for rest in todo[index:]:
                        errors[_pid(rest)] = f"http_{exc.status}"
                    break
                errors[_pid(planned)] = exc.code  # code Auchan (ex. 99001)
        return cart, errors


def _reached(cart: Cart, product_id: str) -> int:
    """Quantité de la ligne dans `cart` : max(desired, actual), 0 si absente."""
    line = cart.line_for(product_id)
    return max(line.desired, line.actual) if line is not None else 0


def _pid(planned: PlannedItem) -> str:
    assert planned.mapping is not None
    return planned.mapping.product_id


def _item(cart: Cart, planned: PlannedItem) -> CartItemUpdate:
    """Mise à jour vers la cible, avec l'id de la ligne si elle est déjà dans `cart`."""
    mapping = planned.mapping
    assert mapping is not None
    line = cart.line_for(mapping.product_id)
    return CartItemUpdate(mapping.product_id, mapping.offer_id, planned.target, line.line_id if line else None)
