"""Listes de courses du compte (lecture seule).

GET  /client/mes-listes-de-courses        index des listes (HTML)
GET  /client/mes-listes-de-courses/<id>   produits d'une liste (HTML)
"""

from __future__ import annotations

import urllib.parse

from .models import Product, ShoppingList
from .parsing.lists import parse_list_products, parse_lists
from .transport import HttpTransport, get_page

_INDEX = "/client/mes-listes-de-courses"


class ListsApi:
    def __init__(self, t: HttpTransport):
        self.t = t

    def lists(self) -> list[ShoppingList]:
        return parse_lists(get_page(self.t, _INDEX).text)

    def products(self, list_id: str) -> list[Product]:
        # L'identifiant vient du site, mais reste encodé : il ne doit jamais changer le chemin demandé.
        return parse_list_products(get_page(self.t, f"{_INDEX}/{urllib.parse.quote(list_id, safe='')}").text)
