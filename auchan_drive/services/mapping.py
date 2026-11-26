"""Candidats pour un libellé sans correspondance : favoris d'abord, puis recherche."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Literal

from ..domain.models import FavoriteShelf, Product
from ..domain.sync import Mapping, normalize_label

if TYPE_CHECKING:
    from ..auchan.catalog import CatalogApi

SEUIL_SCORE = 0.5  # ratio minimal de ressemblance
MIN_FAVORIS = 3  # en dessous, on complète par la recherche


@dataclass(frozen=True)
class Candidate:
    product_ref: str | None
    product_id: str
    offer_id: str
    name: str
    unit_price_cents: int | None
    source: Literal["favorite", "search"]

    def to_mapping(self, label: str, default_qty: int = 1) -> Mapping:
        return Mapping(
            label=label,
            product_ref=self.product_ref,
            product_id=self.product_id,
            offer_id=self.offer_id,
            name=self.name,
            default_qty=default_qty,
            unit_price_cents=self.unit_price_cents,
        )


def _score(label: str, name: str) -> float | None:
    """Score de ressemblance (None si le produit ne correspond pas au libellé)."""
    a, b = normalize_label(label), normalize_label(name)
    ratio = SequenceMatcher(None, a, b).ratio()
    if a and all(word in b for word in a.split()):
        return 1.0 + ratio  # tous les mots présents : passe devant les simples ressemblances
    return ratio if ratio >= SEUIL_SCORE else None


def _usable(product: Product) -> bool:
    return bool(product.offer_id) and product.available


def _candidate(product: Product, source: Literal["favorite", "search"]) -> Candidate:
    assert product.offer_id is not None
    return Candidate(
        product_ref=product.reference,
        product_id=product.product_id,
        offer_id=product.offer_id,
        name=product.name,
        unit_price_cents=product.price.amount if product.price else None,
        source=source,
    )


def find_candidates(
    catalog: CatalogApi, label: str, favorites: list[FavoriteShelf], *, limit: int = 5
) -> list[Candidate]:
    """Propose jusqu'à `limit` produits : favoris proches du libellé, puis résultats de recherche."""
    seen: set[str] = set()
    scored: list[tuple[float, Product]] = []
    for shelf in favorites:
        for product in shelf.products:
            if not _usable(product) or product.product_id in seen:
                continue
            score = _score(label, product.name)
            if score is not None:
                seen.add(product.product_id)
                scored.append((score, product))
    scored.sort(key=lambda pair: pair[0], reverse=True)  # tri stable
    result = [_candidate(p, "favorite") for _, p in scored][:limit]

    if len(result) < MIN_FAVORIS:
        for product in catalog.search(label):
            if len(result) >= limit:
                break
            if not _usable(product) or product.product_id in seen:
                continue
            seen.add(product.product_id)
            result.append(_candidate(product, "search"))
    return result
