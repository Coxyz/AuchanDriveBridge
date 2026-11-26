"""Catalogue : recherche, fiche produit, favoris.

  GET  /recherche?text=                         recherche (HTML ; peut rediriger vers un rayon)
  GET  /pr-{ref}                                fiche produit (301 vers /{slug}/pr-{ref})
  GET  /client/mes-produits-preferes            favoris (page)
  GET  /wishlist/ajax/category/{nXX}            rayon des favoris chargé en différé (fragment crest)
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from ..domain.errors import ApiError, AuchanError, NotFound
from ..domain.models import FavoriteShelf, Product, ProductDetails
from .account import AccountApi
from .parsing import parse_favorites_page, parse_product, parse_search
from .transport import Transport, get_page

_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def _product_path(ref: str) -> str:
    ref = ref.strip()
    if ref.startswith("http"):
        return urlsplit(ref).path
    if ref.startswith("/"):
        return ref
    if re.fullmatch(r"C\d+", ref, re.I):
        return f"/pr-{ref.upper()}"  # le site redirige vers l'URL complète
    if _UUID_RE.fullmatch(ref):
        raise AuchanError(
            "un productId ne suffit pas pour ouvrir la fiche : utilise la référence (C…) ou l'URL, "
            "données par `search` et `favorites`"
        )
    raise AuchanError(f"référence produit non reconnue : {ref!r}")


class CatalogApi:
    def __init__(self, t: Transport, account: AccountApi | None = None):
        self.t = t
        self.account = account or AccountApi(t)

    def search(self, text: str) -> list[Product]:
        # Certains mots-clés redirigent (301) vers une page catégorie (ex. « lait demi-écrémé »
        # → /…/ca-n01010101) : mêmes vignettes produit, donc on suit la redirection.
        resp = self.t.request("GET", "/recherche", params={"text": text}, accept_json=False, follow_redirects=True)
        if resp.status >= 400:
            raise ApiError(resp.status, "/recherche", resp.text)
        return parse_search(resp.text)

    def product(self, ref: str) -> ProductDetails:
        """Fiche produit complète. `ref` : référence (C1815434), chemin (/slug/pr-C…) ou URL."""
        path = _product_path(ref)
        resp = self.t.request("GET", path, accept_json=False, follow_redirects=True)
        if resp.status == 404:
            raise NotFound(f"produit introuvable : {ref}")
        if resp.status >= 400:
            raise ApiError(resp.status, path, resp.text)
        return parse_product(resp.text, urlsplit(resp.url).path)

    def favorites(self) -> list[FavoriteShelf]:
        """« Mes produits préférés », rayon par rayon (une requête par rayon chargé en différé)."""
        shelves = parse_favorites_page(get_page(self.t, "/client/mes-produits-preferes").text)
        contexts = None
        for shelf, lazy in shelves:
            if lazy and shelf.node_id:
                contexts = contexts or self.account.active_contexts()
                frag = self.t.request(
                    "GET",
                    f"/wishlist/ajax/category/{shelf.node_id}",
                    params={"activeContexts": contexts, "newFav": "true"},
                    crest="wishlist-renderer",
                )
                if frag.status >= 400:
                    raise ApiError(frag.status, f"/wishlist/ajax/category/{shelf.node_id}", frag.text)
                shelf.products = parse_search(frag.text)
        return [shelf for shelf, _ in shelves]
