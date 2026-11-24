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

from . import config
from .errors import ApiError, AuchanError, NotAuthenticated, SchemaChanged
from .models import Cart, Product, StoreContext, UpdateResult, parse_cart, parse_store
from .parsing import parse_search
from .transport import Response, Transport

_POSTMESSAGE_RE = re.compile(r"postMessage\((\{.*?\})\s*,", re.S)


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
        resp = self.t.request("GET", "/recherche", params={"text": text}, accept_json=False)
        if resp.status >= 400:
            raise ApiError(resp.status, "/recherche", resp.text)
        return parse_search(resp.text)

    # ---------- panier ----------

    def cart(self) -> Cart:
        params: dict[str, Any] = {"consentId": self.t.get_cookie("lark-consentId")}
        anonymous = not self.is_authenticated()
        if anonymous:
            params["cartId"] = self.t.get_cookie("lark-cart")
        cart = parse_cart(self._json(self.t.request("GET", "/cart", params=params), "/cart"))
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
