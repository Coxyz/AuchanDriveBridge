"""Plafond de sécurité des quantités."""

from __future__ import annotations

from .errors import LimitExceeded

# Garde-fou : au-delà, c'est une erreur de saisie (aucun dépassement possible).
MAX_QTY_PER_LINE = 12


def check_line_quantity(quantity: int) -> None:
    """Refuse une quantité négative ou supérieure au plafond par ligne."""
    if quantity < 0:
        raise LimitExceeded("quantité négative")
    if quantity > MAX_QTY_PER_LINE:
        raise LimitExceeded(f"quantité {quantity} > {MAX_QTY_PER_LINE} : refusée")
