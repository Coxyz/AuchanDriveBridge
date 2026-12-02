"""Listes de courses du compte (HTML) : index des listes, produits d'une liste et « Mes produits préférés »."""

from __future__ import annotations

from bs4 import BeautifulSoup

from ..errors import SchemaChanged
from ..models import Product, ShoppingList
from .search import THUMBNAIL_SELECTOR, unique_products

# Vignettes de la liste elle-même (la page peut en montrer d'autres : suggestions, carrousels).
_LIST_THUMBNAIL = THUMBNAIL_SELECTOR + '[data-list="shopping_list_detail"]'
# « Mes produits préférés » (automatique) : vignettes marquées `frequent_products`, catégories chargées à part
# (`js-favoriteLazy`), contextes du drive à renvoyer avec chaque catégorie.
_FREQUENT_THUMBNAIL = THUMBNAIL_SELECTOR + '[data-list="frequent_products"]'
_FREQUENT_LAZY = ".js-favoriteLazy[data-category-id]"
_FREQUENT_CONTEXTS = "data-x-cms-active-contexts"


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


def parse_frequent_page(html: str) -> tuple[list[Product], list[str], str | None]:
    """Page `/client/mes-produits-preferes` : produits déjà rendus, catégories chargées à part, contextes.

    Renvoie (produits dans l'ordre sans doublon, identifiants des catégories paresseuses dans l'ordre de la page,
    chaîne `data-x-cms-active-contexts` ou None). Compte sans commande : page reconnue, aucun produit ni catégorie.
    """
    soup = BeautifulSoup(html, "html.parser")
    contenu = soup.select_one(".wishlist__content")
    if contenu is None:
        raise SchemaChanged("page « Mes produits préférés » non reconnue : le site a peut-être changé")
    categories: list[str] = []
    for el in contenu.select(_FREQUENT_LAZY):
        categorie = el.get("data-category-id", "").strip()
        if categorie and categorie not in categories:
            categories.append(categorie)
    porteur = soup.select_one(f"[{_FREQUENT_CONTEXTS}]")
    contextes = (porteur.get(_FREQUENT_CONTEXTS) or "").strip() if porteur is not None else ""
    return unique_products(contenu.select(_FREQUENT_THUMBNAIL)), categories, contextes or None


def parse_frequent_fragment(html: str) -> list[Product]:
    """Fragment d'une catégorie de « Mes produits préférés » : produits, dans l'ordre, sans doublon."""
    return unique_products(BeautifulSoup(html, "html.parser").select(_FREQUENT_THUMBNAIL))
