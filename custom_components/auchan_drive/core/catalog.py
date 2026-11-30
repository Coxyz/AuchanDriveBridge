"""Catalogue : recherche de produits (lecture seule).

GET  /recherche?text=    recherche (HTML ; peut rediriger vers une page rayon ou une fiche produit)
"""

from __future__ import annotations

import re

import httpx

from .errors import ApiError, NotAuthenticated
from .models import Product
from .parsing import parse_search
from .transport import BASE_URL, HttpTransport

_HOTE = httpx.URL(BASE_URL).host
# Fiche produit : « /<slug>/pr-C1815434 » (une référence exacte y mène directement).
_FICHE_PRODUIT = re.compile(r"/pr-C\d+/?$")


class CatalogApi:
    def __init__(self, t: HttpTransport):
        self.t = t

    def search(self, text: str) -> list[Product]:
        # Certains mots-clés redirigent (301) vers une page catégorie (ex. « lait demi-écrémé »
        # → /…/ca-n01010101) : mêmes vignettes produit, donc on suit la redirection.
        resp = self.t.request("GET", "/recherche", params={"text": text}, accept_json=False, follow_redirects=True)
        url = httpx.URL(resp.url)
        # L'hôte exact : « https://www.auchan.fr.example.com » commence aussi par l'adresse du site.
        if resp.status == 401 or url.scheme != "https" or url.host != _HOTE:
            raise NotAuthenticated("/recherche : connexion requise")
        if resp.status >= 400:
            raise ApiError(resp.status, "/recherche", resp.text)
        if _FICHE_PRODUIT.search(url.path):
            return []  # une fiche produit n'a pas de vignettes : aucun résultat à proposer, pas une erreur
        return parse_search(resp.text)
