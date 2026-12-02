"""Catalogue : recherche de produits et fiche produit (lecture seule).

GET  /recherche?text=                        recherche (HTML ; peut rediriger vers une page rayon ou une fiche)
GET  /product/<id>?productWrapperMode=COLUMN  vignette d'un produit (fragment crest `product-renderer`) : lien de fiche
GET  /pr-<référence>                          fiche produit (redirige vers `/<slug>/pr-<référence>`, HTML)
"""

from __future__ import annotations

import re
import urllib.parse

import httpx

from .errors import ApiError, NotAuthenticated, SchemaChanged
from .models import Product, ProductDetail
from .parsing import parse_product, parse_product_reference, parse_search
from .transport import BASE_URL, HttpTransport

_HOTE = httpx.URL(BASE_URL).host
# Fiche produit : « /<slug>/pr-C1815434 » (une référence exacte y mène directement).
_FICHE_PRODUIT = re.compile(r"/pr-C\d+/?$")
# Référence d'une fiche : une lettre majuscule puis des chiffres (« C1163407 ») ; rien d'autre n'entre dans le chemin.
REFERENCE_RE = re.compile(r"[A-Z]\d{1,15}")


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

    def product_reference(self, product_id: str) -> str | None:
        """Référence de fiche (« C1163407 ») d'un produit, lue dans sa vignette ; None si la vignette n'a pas de lien
        de fiche. 401 → `NotAuthenticated`, ≥ 400 → `ApiError` (404 : produit inconnu), redirection → `SchemaChanged`.
        """
        # Identifiant encodé : il ne doit jamais changer le chemin demandé.
        path = f"/product/{urllib.parse.quote(product_id, safe='')}"
        resp = self.t.request("GET", path, params={"productWrapperMode": "COLUMN"}, crest="product-renderer")
        if resp.status == 401:
            raise NotAuthenticated(f"{path} : connexion requise (HTTP 401)")
        if resp.status >= 400:
            raise ApiError(resp.status, path, resp.text)
        if not 200 <= resp.status < 300:
            raise SchemaChanged(f"{path} : réponse inattendue (HTTP {resp.status})")
        return parse_product_reference(resp.text)

    def detail(self, reference: str) -> ProductDetail:
        """Fiche produit d'une référence (« C1163407 »), redirection vers la page du produit suivie.

        Référence invalide → `ValueError` (aucune requête) ; 401 ou redirection hors du site → `NotAuthenticated` ;
        ≥ 400 → `ApiError` (404 : produit inconnu) ; page sans bloc produit → `SchemaChanged`.
        """
        if not isinstance(reference, str) or not REFERENCE_RE.fullmatch(reference):
            raise ValueError("référence de produit invalide")
        path = f"/pr-{urllib.parse.quote(reference, safe='')}"
        resp = self.t.request("GET", path, accept_json=False, follow_redirects=True)
        url = httpx.URL(resp.url)
        if resp.status == 401 or url.scheme != "https" or url.host != _HOTE:
            raise NotAuthenticated(f"{path} : connexion requise")
        if resp.status >= 400:
            raise ApiError(resp.status, path, resp.text)
        # Adresse absolue de la page, sans chaîne de requête (paramètres de suivi du site).
        return parse_product(resp.text, url=str(url.copy_with(query=None, fragment=None)))
