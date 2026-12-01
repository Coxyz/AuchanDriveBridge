"""Listes de courses du compte (HTML) : index des listes et produits d'une liste."""

from __future__ import annotations

from bs4 import BeautifulSoup

from ..errors import SchemaChanged
from ..models import Product, ShoppingList
from .search import THUMBNAIL_SELECTOR, unique_products

# Vignettes de la liste elle-même (la page peut en montrer d'autres : suggestions, carrousels).
_LIST_THUMBNAIL = THUMBNAIL_SELECTOR + '[data-list="shopping_list_detail"]'


def parse_lists(html: str) -> list[ShoppingList]:
    """Index `/client/mes-listes-de-courses` : une liste par bouton portant `data-list-id` et `data-list-name`."""
    soup = BeautifulSoup(html, "html.parser")
    container = soup.select_one(".shoppingList__lists, .shoppingList")
    if container is None:
        raise SchemaChanged("page des listes de courses non reconnue : le site a peut-être changé")
    lists: dict[str, ShoppingList] = {}
    for el in container.select("[data-list-id][data-list-name]"):
        list_id = el.get("data-list-id", "").strip()
        name = el.get("data-list-name", "").strip()
        if list_id and name and list_id not in lists:
            lists[list_id] = ShoppingList(list_id=list_id, name=name)
    return list(lists.values())


def parse_list_products(html: str) -> list[Product]:
    """Page `/client/mes-listes-de-courses/<id>` : produits de la liste, dans l'ordre, sans doublon."""
    soup = BeautifulSoup(html, "html.parser")
    articles = soup.select(_LIST_THUMBNAIL)
    if not articles and soup.select_one(".wishlist__content") is None:
        raise SchemaChanged("page de liste de courses non reconnue : le site a peut-être changé")
    return unique_products(articles)
