"""Mise en forme commune à l'attribut `lignes` du panier et à l'action « rechercher »."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .const import THUMBNAIL_QUERY

if TYPE_CHECKING:
    from .core.models import Money


def prix(money: Money | None) -> float | None:
    """Montant en euros (nombre à 2 décimales) depuis les centimes d'Auchan ; None s'il est inconnu."""
    if money is None:
        return None
    return round(money.amount / 100, 2)


def vignette(url: str | None) -> str | None:
    """URL de l'image du CDN public réduite en vignette (`?width=160&format=jpg`) ; None sans image."""
    if not url:
        return None
    separateur = "&" if "?" in url else "?"
    return f"{url}{separateur}{THUMBNAIL_QUERY}"
