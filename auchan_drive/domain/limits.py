"""Plafonds de sécurité (quantités, montant du panier)."""

from __future__ import annotations

from .errors import LimitExceeded

# Garde-fou : au-delà, il faut --force pour fixer une quantité.
MAX_QTY_PER_LINE = 12

# Plafond absolu, même avec --force / `force: true` : au-delà, c'est une erreur de saisie.
MAX_QTY_FORCED = 99

# Montant maximal du panier par défaut, en centimes (300 €).
DEFAULT_MAX_CART_CENTS = 30000


def check_line_quantity(quantity: int, *, force: bool = False) -> None:
    """Refuse une quantité négative, supérieure au plafond sans `force`, ou à 99 même avec `force`."""
    if quantity < 0:
        raise LimitExceeded("quantité négative")
    if quantity > MAX_QTY_FORCED:
        raise LimitExceeded(f"quantité {quantity} > {MAX_QTY_FORCED} : refusée, même avec --force")
    if quantity > MAX_QTY_PER_LINE and not force:
        raise LimitExceeded(f"quantité {quantity} > {MAX_QTY_PER_LINE} : ajoute --force si c'est voulu")
