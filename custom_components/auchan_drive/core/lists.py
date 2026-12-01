"""Listes de courses du compte.

GET  /client/mes-listes-de-courses        index des listes (HTML)
GET  /client/mes-listes-de-courses/<id>   produits d'une liste (HTML)
POST /wishlist/ajax/list-add-item/        ajout d'un produit à une liste (formulaire `formAddToList` du site ;
                                          format déduit du formulaire, à confirmer par l'essai réel)
"""

from __future__ import annotations

import urllib.parse

from .errors import ApiError, NotAuthenticated, SchemaChanged
from .models import Product, ShoppingList
from .parsing.lists import parse_list_products, parse_lists
from .transport import HttpTransport, get_page

_INDEX = "/client/mes-listes-de-courses"
_AJOUT = "/wishlist/ajax/list-add-item/"


class ListsApi:
    def __init__(self, t: HttpTransport):
        self.t = t

    def lists(self) -> list[ShoppingList]:
        return parse_lists(get_page(self.t, _INDEX).text)

    def products(self, list_id: str) -> list[Product]:
        # L'identifiant vient du site, mais reste encodé : il ne doit jamais changer le chemin demandé.
        return parse_list_products(get_page(self.t, f"{_INDEX}/{urllib.parse.quote(list_id, safe='')}").text)

    def add_product(self, list_id: str, product_id: str) -> None:
        """Ajoute un produit à une liste du compte, comme le formulaire « Ajouter à une liste » du site.

        Envoi AJAX du formulaire (`application/x-www-form-urlencoded`, `X-Requested-With`) ; la forme de la réponse
        n'est pas connue : tout 2xx est un succès (corps ignoré), 401 → `NotAuthenticated`, ≥ 400 → `ApiError`, et
        une autre réponse (redirection) n'est pas comptée comme un succès → `SchemaChanged`.
        """
        resp = self.t.request("POST", _AJOUT, form={"productId": product_id, "wishlistId": list_id})
        if resp.status == 401:
            raise NotAuthenticated(f"{_AJOUT} : connexion requise (HTTP 401)")
        if resp.status >= 400:
            raise ApiError(resp.status, _AJOUT, resp.text)
        if not 200 <= resp.status < 300:
            raise SchemaChanged(f"{_AJOUT} : réponse inattendue (HTTP {resp.status})")
