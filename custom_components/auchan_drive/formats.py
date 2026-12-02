"""Mise en forme commune à l'attribut `lignes` du panier, aux actions « rechercher » et « detail » et au capteur
« Correspondances »."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .const import IMAGE_QUERY, THUMBNAIL_QUERY

if TYPE_CHECKING:
    from .core.models import Money, Product, ProductDetail


def prix(money: Money | None) -> float | None:
    """Montant en euros (nombre à 2 décimales) depuis les centimes d'Auchan ; None s'il est inconnu."""
    if money is None:
        return None
    return round(money.amount / 100, 2)


def _reduite(url: str | None, requete: str) -> str | None:
    if not url:
        return None
    separateur = "&" if "?" in url else "?"
    return f"{url}{separateur}{requete}"


def vignette(url: str | None) -> str | None:
    """URL de l'image du CDN public réduite en vignette (`?width=160&format=jpg`) ; None sans image."""
    return _reduite(url, THUMBNAIL_QUERY)


def grande_image(url: str | None) -> str | None:
    """URL de l'image du CDN public pour la fiche produit (`?width=600&format=jpg`) ; None sans image."""
    return _reduite(url, IMAGE_QUERY)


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


def fiche(detail: ProductDetail, product_id: str) -> dict[str, Any]:
    """Fiche produit telle que la rend l'action `detail` (noms des champs stables : une carte s'en sert).

    `product_id` : celui de l'appel (clé du cache). Catalogue public seulement : rien du compte.
    """
    nutrition = detail.nutrition
    return {
        "product_id": product_id,
        "reference": detail.reference,
        "nom": detail.name,
        "marque": detail.brand,
        "conditionnement": detail.packaging,
        "prix": prix(detail.price),
        "prix_mesure": detail.unit_price,
        "images": [url for url in (grande_image(i) for i in detail.images) if url],
        "nutriscore": detail.nutriscore,
        "note": detail.rating,
        "avis": detail.reviews,
        "description": detail.description,
        "sections": [
            {"titre": s.title, "lignes": [{"libelle": f.label, "valeur": f.value} for f in s.features]}
            for s in detail.sections
        ],
        "nutrition": (
            {"base": nutrition.base, "lignes": [{"nom": r.name, "valeur": r.value} for r in nutrition.rows]}
            if nutrition is not None
            else None
        ),
        "ean": detail.ean,
        "url": detail.url,
    }
