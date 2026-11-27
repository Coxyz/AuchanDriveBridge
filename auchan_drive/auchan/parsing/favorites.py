"""« Mes produits préférés » (HTML de /client/mes-produits-preferes)."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup

from ...domain.errors import SchemaChanged
from ...domain.models import FavoriteShelf
from ._html import text as _text
from .search import parse_search


def parse_favorites_page(html: str) -> list[tuple[FavoriteShelf, bool]]:
    """Rayons de « Mes produits préférés ». Renvoie (rayon, à_charger_par_fragment)."""
    soup = BeautifulSoup(html, "html.parser")
    containers = soup.select(".wishlist-list__container")
    if not containers:
        # Compte sans favori (ils naissent des commandes passées) : `.wishlist__content` présent, avec
        # son appel à l'action, sans aucune vignette produit. Relevé sur le compte `dev` le 27/11/2026.
        content = soup.select_one(".wishlist__content")
        if content is not None and not parse_search(str(content)):
            return []
        if len(html) > 50_000:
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
