"""Candidats pour un libellé sans correspondance : favoris d'abord, puis recherche."""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Literal

from ..domain.models import FavoriteShelf, Product
from ..domain.sync import Mapping, normalize_label

if TYPE_CHECKING:
    from ..auchan.catalog import CatalogApi

SEUIL_SCORE = 0.5  # ratio minimal de ressemblance
_MOTS = re.compile(r"[a-z0-9]+")
MIN_FAVORIS = 3 # en dessous, on complète par la recherche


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


def _singulier(word: str) -> str:
    return word[:-1] if len(word) > 2 and word.endswith("s") else word


def _score(label: str, name: str) -> tuple[int, bool, float] | None:
    """Score (niveau, commence par le 1er mot, ratio) ; None si le produit ne correspond pas.

    Niveau 2 : tous les mots du libellé sont des mots entiers du nom (pluriel en « s » toléré).
    Niveau 1 : mots seulement contenus comme sous-chaînes, ou ratio suffisant.
    """
    a, b = normalize_label(label), normalize_label(name)
    ratio = SequenceMatcher(None, a, b).ratio()
    words = [w for w in _MOTS.findall(a) if len(w) >= 2]
    if words:
        starts = b.startswith(words[0])
        name_words = {_singulier(w) for w in _MOTS.findall(b)}
        if all(_singulier(w) in name_words for w in words):
            return (2, starts, ratio)
        if all(w in b for w in words):
            return (1, starts, ratio)
    return (1, False, ratio) if ratio >= SEUIL_SCORE else None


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
    """Propose jusqu'à `limit` produits : favoris proches du libellé, puis résultats de recherche.

    Les erreurs de `catalog.search` remontent telles quelles : l'appelant (la passerelle) gère
    DataDome et la session.
    """
    if limit <= 0 or not normalize_label(label):
        return []
    seen: set[str] = set()
    scored: list[tuple[tuple[int, bool, float], Product]] = []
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
