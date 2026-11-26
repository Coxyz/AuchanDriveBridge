"""Client métier Auchan Drive, indépendant du transport (HTTP pur ou navigateur).

Endpoints utilisés (tous observés sur le site, voir docs/API.md) :
  GET  /auth/user-info          état de connexion
  GET  /auth/silent-check-sso   renouvellement OIDC silencieux (prompt=none)
  GET  /journey                 drive / mode de retrait actif
  POST /journey/update          choisir un drive (formulaire)
  GET  /recherche?text=         recherche (HTML)
  GET  /cart                    panier (JSON)
  POST /cart/update             fixer la quantité d'une ligne (JSON)
"""

from __future__ import annotations

import json
import re
from typing import Any

from urllib.parse import urlsplit

from . import config
from .errors import ApiError, AuchanError, NotAuthenticated, SchemaChanged
from .models import (
    Cart,
    FavoriteShelf,
    Loyalty,
    Product,
    ProductDetails,
    StoreContext,
    UpdateResult,
    parse_cart,
    parse_store,
)
from .parsing import parse_favorites_page, parse_loyalty, parse_product, parse_search
from .transport import Response, Transport

_POSTMESSAGE_RE = re.compile(r"postMessage\((\{.*?\})\s*,", re.S)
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


class AuchanClient:
    def __init__(self, transport: Transport):
        self.t = transport
        self._authenticated: bool | None = None

    # ---------- utilitaires ----------

    def _json(self, resp: Response, path: str) -> Any:
        if resp.status == 401:
            raise NotAuthenticated(f"{path} : connexion requise (HTTP 401)")
        if resp.status >= 400:
            raise ApiError(resp.status, path, resp.text)
        try:
            return resp.json()
        except ValueError as exc:
            raise SchemaChanged(f"{path} : réponse non JSON ({resp.text[:120]!r})") from exc

    # ---------- session ----------

    def user_info(self) -> dict:
        data = self._json(self.t.request("GET", "/auth/user-info"), "/auth/user-info")
        self._authenticated = bool(data.get("authenticated"))
        return data

    def is_authenticated(self) -> bool:
        if self._authenticated is None:
            self.user_info()
        return bool(self._authenticated)

    def refresh_session(self) -> bool:
        """Rejoue le SSO silencieux du site, sans mot de passe ni navigateur.

        /auth/silent-check-sso redirige vers Keycloak avec prompt=none. Si les cookies
        Keycloak de « Se souvenir de moi » sont encore valides, Keycloak renvoie un code
        et le site recrée la session (nouveau connect.sid). Sinon : il faut un humain.
        """
        resp = self.t.request("GET", "/auth/silent-check-sso", accept_json=False, follow_redirects=True)
        match = _POSTMESSAGE_RE.search(resp.text)
        if not match:
            raise SchemaChanged(f"/auth/silent-check-sso : réponse inattendue ({resp.status})")
        ok = bool(json.loads(match.group(1)).get("authenticated"))
        self._authenticated = None  # à relire
        return ok

    def ensure_session(self, require_auth: bool = True) -> dict:
        info = self.user_info()
        if info.get("authenticated") or not require_auth:
            return info
        if self.refresh_session():
            info = self.user_info()
            if info.get("authenticated"):
                return info
        raise NotAuthenticated(
            "Session expirée et renouvellement silencieux refusé : relance `auchan login` "
            "(pense à cocher « Se souvenir de moi »)."
        )

    # ---------- drive ----------

    def journey(self) -> dict:
        return self._json(self.t.request("GET", "/journey"), "/journey")

    def store(self) -> StoreContext | None:
        return parse_store(self.journey())

    def set_pickup_store(
        self,
        seller_id: str,
        store_reference: str,
        zipcode: str = "",
        city: str = "",
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> StoreContext:
        """Choisit un drive en retrait (PICK_UP), comme le bouton « Choisir » du site."""
        form: dict[str, Any] = {
            "offeringContext.seller.id": seller_id,
            "offeringContext.channels[0]": "PICK_UP",
            "offeringContext.storeReference": store_reference,
            "address.zipcode": zipcode,
            "address.city": city,
            "address.country": "France",
            "accuracy": "MUNICIPALITY",
            "position": 1,
        }
        if latitude is not None and longitude is not None:
            form["location.latitude"] = latitude
            form["location.longitude"] = longitude
        data = self._json(self.t.request("POST", "/journey/update", form=form), "/journey/update")
        if not self.is_authenticated():
            # En anonyme, c'est le JavaScript du site qui pose ce cookie : on l'imite.
            self.t.set_cookie("lark-journey", data["id"])
        store = parse_store(data)
        if not store:
            raise SchemaChanged("/journey/update : pas de contexte GROCERY dans la réponse")
        return store

    # ---------- catalogue ----------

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
            raise AuchanError(f"produit introuvable : {ref}")
        if resp.status >= 400:
            raise ApiError(resp.status, path, resp.text)
        return parse_product(resp.text, urlsplit(resp.url).path)

    # ---------- compte (lecture seule) ----------

    def active_contexts(self) -> str:
        """Paramètre `activeContexts` des fragments, au format du site :
        GROCERY--{sellerId}__PICK_UP,ONLINE,STORE--{sellerId}__PICK_UP__SELF"""
        parts = []
        for active in self.journey().get("activeContexts") or []:
            ctx = active.get("context")
            if ctx and ctx.get("seller"):
                parts.append(f"{active['type']}--{ctx['seller']['id']}__" + "__".join(sorted(ctx.get("channels") or [])))
            else:
                parts.append(active["type"])
        return ",".join(sorted(parts))

    def _page(self, path: str) -> Response:
        resp = self.t.request("GET", path, accept_json=False, follow_redirects=True)
        if not resp.url.startswith(config.BASE_URL):
            raise NotAuthenticated(f"{path} : redirigé vers la connexion")
        if resp.status >= 400:
            raise ApiError(resp.status, path, resp.text)
        return resp

    def favorites(self) -> list[FavoriteShelf]:
        """« Mes produits préférés », rayon par rayon (une requête par rayon chargé en différé)."""
        shelves = parse_favorites_page(self._page("/client/mes-produits-preferes").text)
        contexts = None
        for shelf, lazy in shelves:
            if lazy and shelf.node_id:
                contexts = contexts or self.active_contexts()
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

    def loyalty(self, full: bool = True) -> Loyalty:
        """Cagnotte Waaoh! (fragment léger) + bons et défis (page fidélité si `full`)."""
        infos = self.t.request("GET", "/client/accueil/loyalty-infos", crest="customer-renderer")
        if infos.status >= 400:
            raise ApiError(infos.status, "/client/accueil/loyalty-infos", infos.text)
        page = self._page("/fidelite/accueil").text if full else None
        return parse_loyalty(infos.text, page)

    # ---------- panier ----------

    def cart(self) -> Cart:
        params: dict[str, Any] = {"consentId": self.t.get_cookie("lark-consentId")}
        anonymous = not self.is_authenticated()
        if anonymous:
            params["cartId"] = self.t.get_cookie("lark-cart")
        raw = self._json(self.t.request("GET", "/cart", params=params), "/cart")
        self.last_cart_raw = raw  # réponse brute (fiche produit complète de chaque ligne)
        cart = parse_cart(raw)
        if anonymous and not self.t.get_cookie("lark-cart"):
            # Même logique que le JS du site pour un visiteur non connecté.
            self.t.set_cookie("lark-cart", cart.cart_id)
        return cart

    def set_quantity(
        self,
        product_id: str,
        offer_id: str,
        quantity: int,
        seller_id: str | None = None,
        force: bool = False,
    ) -> UpdateResult:
        """Fixe la quantité CIBLE d'un produit (0 = retirer). Idempotent par construction."""
        if quantity < 0:
            raise AuchanError("quantité négative")
        if quantity > config.MAX_QTY_PER_LINE and not force:
            raise AuchanError(f"quantité {quantity} > {config.MAX_QTY_PER_LINE} : ajoute --force si c'est voulu")

        cart = self.cart()  # le panier sur le site fait foi : on le relit avant d'écrire
        line = cart.line_for(product_id)
        if line is None and quantity == 0:
            return UpdateResult(requested=0, cart=cart, line=None)
        if seller_id is None:
            store = self.store()
            if store is None:
                raise AuchanError("aucun drive choisi : lance `auchan login` (ou `set-store` en anonyme)")
            seller_id = store.seller_id

        item: dict[str, Any] = {
            "productId": product_id,
            "offerId": offer_id,
            "sellerType": "GROCERY",
            "desiredQuantity": quantity,
            "desiredType": "DEFAULT",
            "sellerId": seller_id,
        }
        if line is not None:
            # Sans l'id de la ligne, une modification ou un retrait renvoie une erreur 500.
            item["id"] = line.line_id
        body = {
            "cartId": cart.cart_id,
            "items": [item],
            "consentId": self.t.get_cookie("lark-consentId"),
            "reservationId": self.t.get_cookie("lark-slot"),
            "mbaAvailabilityNeeded": self.t.get_cookie("lark-reservation") is None,
        }
        data = self._json(self.t.request("POST", "/cart/update", json_body=body), "/cart/update")
        new_cart = parse_cart(data)
        return UpdateResult(requested=quantity, cart=new_cart, line=new_cart.line_for(product_id))
