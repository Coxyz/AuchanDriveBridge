"""Calcul pur de la synchronisation : liste de courses + panier + correspondances → actions.

Aucune I/O. Règles de sûreté : on ne baisse jamais une quantité, on ne retire jamais une ligne.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, replace
from enum import StrEnum

from .limits import MAX_QTY_PER_LINE
from .models import Cart


def normalize_label(label: str) -> str:
    """Minuscules, sans accents, espaces réduits et rognés."""
    decomposed = unicodedata.normalize("NFKD", label)
    sans_accents = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(sans_accents.lower().split())


@dataclass(frozen=True)
class WantedItem:
    label: str
    quantity: int | None = None


@dataclass(frozen=True)
class Mapping:
    label: str
    product_ref: str | None
    product_id: str
    offer_id: str
    name: str
    default_qty: int = 1
    unit_price_cents: int | None = None
    stale: bool = False


class ItemStatus(StrEnum):
    UNCHANGED = "unchanged"
    UPDATE = "update"
    UPDATED = "updated"
    NEEDS_CHOICE = "needs_choice"
    REFUSED = "refused"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class PlannedItem:
    label: str  # libellé brut de la 1re occurrence (affichage)
    key: str  # libellé normalisé
    status: ItemStatus
    mapping: Mapping | None
    before: int
    target: int
    reason: str | None = None


@dataclass
class SyncPlan:
    items: list[PlannedItem]

    def updates(self) -> list[PlannedItem]:
        return [i for i in self.items if i.status == ItemStatus.UPDATE]


def _cart_total_cents(cart: Cart) -> int | None:
    """Total actuel du panier, ou None s'il est impossible à établir."""
    if cart.total is not None:
        return cart.total.amount
    if any(line.total is None for line in cart.lines):
        return None
    return sum(line.total.amount for line in cart.lines if line.total is not None)


def _merge(wanted: list[WantedItem], mappings: dict[str, Mapping]) -> list[tuple[str, str, int | None]]:
    """Fusionne les doublons (clé normalisée) : (libellé 1re occurrence, clé, quantité max)."""
    merged: dict[str, tuple[str, int | None]] = {}
    for item in wanted:
        key = normalize_label(item.label)
        mapping = mappings.get(key)
        default = mapping.default_qty if mapping is not None else None
        qty = item.quantity if item.quantity is not None else default
        if key not in merged:
            merged[key] = (item.label, qty)
            continue
        label, previous = merged[key]
        known = [q for q in (previous, qty) if q is not None]  # None seulement sans correspondance
        merged[key] = (label, max(known) if known else None)
    return [(label, key, qty) for key, (label, qty) in merged.items()]


def plan_sync(
    cart: Cart,
    wanted: list[WantedItem],
    mappings: dict[str, Mapping],
    *,
    max_cart_cents: int,
    max_qty: int = MAX_QTY_PER_LINE,
) -> SyncPlan:
    """Décide, pour chaque article voulu, ce qu'il faut faire. Les clés de `mappings` sont normalisées.

    La quantité actuelle d'une ligne est `actual` (ce que le panier contient vraiment, comme
    `UpdateResult.actual`). Le plafond de montant est cumulé dans l'ordre de la liste et ne
    compte que la hausse (delta × prix unitaire).
    """
    running = _cart_total_cents(cart)
    entries = _merge(wanted, mappings)

    # Cible maximale par produit : deux libellés liés au même produit ne font qu'une écriture.
    group_target: dict[str, int] = {}
    for _, key, quantity in entries:
        mapping = mappings.get(key)
        if mapping is not None and not mapping.stale and quantity is not None:
            group_target[mapping.product_id] = max(group_target.get(mapping.product_id, 0), quantity)

    planned: list[PlannedItem] = []
    seen: set[str] = set()

    for label, key, quantity in entries:
        mapping = mappings.get(key)
        if mapping is None or mapping.stale:
            planned.append(PlannedItem(label, key, ItemStatus.NEEDS_CHOICE, mapping, 0, quantity or 1))
            continue

        cart_line = cart.line_for(mapping.product_id)
        actual = cart_line.actual if cart_line is not None else 0
        # On ne baisse jamais le `desired` du site (stock limité : desired > actual).
        current = max(cart_line.desired, actual) if cart_line is not None else 0
        target = group_target.get(mapping.product_id, mapping.default_qty)
        base = PlannedItem(label, key, ItemStatus.UNCHANGED, mapping, current, max(target, current))

        if mapping.product_id in seen:
            planned.append(replace(base, target=target, reason="meme_produit"))
            continue
        seen.add(mapping.product_id)

        if target <= current:
            planned.append(base)
            continue
        base = replace(base, target=target)
        if target > max_qty:
            planned.append(replace(base, status=ItemStatus.REFUSED, reason="plafond_ligne"))
            continue

        unit = None
        if cart_line is not None and cart_line.unit_price is not None:
            unit = cart_line.unit_price.amount
        elif mapping.unit_price_cents is not None:
            unit = mapping.unit_price_cents
        if unit is None or running is None:
            planned.append(replace(base, status=ItemStatus.REFUSED, reason="prix_inconnu"))
            continue

        increase = (target - actual) * unit  # delta depuis `actual` : prudent
        if running + increase > max_cart_cents:
            planned.append(replace(base, status=ItemStatus.REFUSED, reason="plafond_montant"))
            continue

        running += increase
        planned.append(replace(base, status=ItemStatus.UPDATE))

    return SyncPlan(planned)
