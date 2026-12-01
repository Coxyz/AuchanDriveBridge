"""Mise en forme commune à l'attribut `lignes` du panier, à l'action « rechercher » et au capteur
« Correspondances »."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .const import THUMBNAIL_QUERY

if TYPE_CHECKING:
    from .core.models import Money, Product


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


def produit(product: Product, *, favori: bool = False) -> dict[str, Any]:
    """Produit tel que le rend `rechercher` (et le capteur « Correspondances ») ; `favori` : vient des favoris."""
    return {
        "product_id": product.product_id,
        "offer_id": product.offer_id,
        "reference": product.reference,
        "nom": product.name,
        "marque": product.brand,
        "conditionnement": product.packaging,
        "prix": prix(product.price),
        "prix_mesure": product.unit_price,  # prix au kilo ou au litre, tel qu'affiché (« 1,14€ / l »)
        # Sans offre, le produit ne peut pas entrer au panier (`regler_quantite` exige `offer_id`).
        "disponible": product.available and product.offer_id is not None,
        "image": vignette(product.image),
        "favori": favori,
    }
