"""« Mes produits préférés » (HTML de /client/mes-produits-preferes)."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup

from ...domain.errors import SchemaChanged
from ...domain.models import FavoriteShelf
from ._html import text as _text
from .search import parse_search

# Textes de l'état vide, relevés sur la page réelle du compte `dev` le 27/11/2026 (compte sans commande).
_EMPTY_MARKERS = ("Commencer mes achats", "Ils s'ajoutent automatiquement")


def _is_empty_state(soup: BeautifulSoup) -> bool:
    """« Aucun favori » seulement sur preuve positive : `.wishlist__content` avec un texte de l'état vide,
    sans rayon différé ni vignette produit. Tout le reste est un changement du site."""
    content = soup.select_one(".wishlist__content")
    if content is None or soup.select_one(".js-favoriteLazy") is not None or parse_search(str(content)):
        return False
    text = " ".join(content.get_text(" ", strip=True).split())
    return any(marker in text for marker in _EMPTY_MARKERS)


def parse_favorites_page(html: str) -> list[tuple[FavoriteShelf, bool]]:
    """Rayons de « Mes produits préférés ». Renvoie (rayon, à_charger_par_fragment)."""
    soup = BeautifulSoup(html, "html.parser")
    containers = soup.select(".wishlist-list__container")
    if not containers:
        if _is_empty_state(soup):
            return []
        raise SchemaChanged("page des favoris : aucun rayon trouvé (le site a peut-être changé)")
    shelves = []
    for cont in containers:
        title = _text(cont.select_one(".wishlist-shelves__title"))
        lazy = cont.select_one(".js-favoriteLazy[data-category-id]")
        link = cont.select_one("a.wishlist-shelves__link")
        node = lazy.get("data-category-id") if lazy else None
        if not node and link:
            match = re.search(r"/ca-(n\d+)", link.get("href", ""))
            node = match.group(1) if match else None
        shelves.append((FavoriteShelf(title or node or "?", node, parse_search(str(cont))), lazy is not None))
    return shelves
