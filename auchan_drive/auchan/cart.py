"""Panier : lecture et écriture en quantités CIBLES.

  GET  /cart                    panier (JSON)
  POST /cart/update             fixer la quantité de plusieurs lignes en une fois (JSON)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..domain.errors import ApiError, NotAuthenticated
from ..domain.models import Cart
from .parsing import parse_cart
from .session import SessionApi
from .transport import Transport, read_json


@dataclass(frozen=True)
class CartItemUpdate:
    """Quantité cible d'un produit (0 = retirer). `line_id` : id de la ligne si elle existe déjà."""

    product_id: str
    offer_id: str
    quantity: int
    line_id: str | None


class CartApi:
    def __init__(self, t: Transport, session: SessionApi | None = None):
        self.t = t
        self.session = session or SessionApi(t)
        self.last_raw: dict | None = None  # dernière réponse brute (fiche produit complète de chaque ligne)

    def get(self) -> Cart:
        params: dict[str, Any] = {"consentId": self.t.get_cookie("lark-consentId")}
        anonymous = not self.session.is_authenticated()
        if anonymous:
            params["cartId"] = self.t.get_cookie("lark-cart")
        raw = read_json(self.t.request("GET", "/cart", params=params), "/cart")
        self.last_raw = raw
        cart = parse_cart(raw)
        if anonymous and not self.t.get_cookie("lark-cart"):
            # Même logique que le JS du site pour un visiteur non connecté.
            self.t.set_cookie("lark-cart", cart.cart_id)
        return cart

    def update(self, cart: Cart, items: list[CartItemUpdate], seller_id: str) -> Cart:
        """Un seul POST /cart/update pour tous les `items`. `cart` : le panier relu juste avant.

        Sans `items`, aucune requête : le panier est rendu tel quel.
        """
        if not items:
            return cart
        body_items = []
        for item in items:
            entry: dict[str, Any] = {
                "productId": item.product_id,
                "offerId": item.offer_id,
                "sellerType": "GROCERY",
                "desiredQuantity": item.quantity,
                "desiredType": "DEFAULT",
                "sellerId": seller_id,
            }
            if item.line_id is not None:
                # Sans l'id de la ligne, une modification ou un retrait renvoie une erreur 500.
                entry["id"] = item.line_id
            body_items.append(entry)
        body = {
            "cartId": cart.cart_id,
            "items": body_items,
            "consentId": self.t.get_cookie("lark-consentId"),
            "reservationId": self.t.get_cookie("lark-slot"),
            "mbaAvailabilityNeeded": self.t.get_cookie("lark-reservation") is None,
        }
        resp = self.t.request("POST", "/cart/update", json_body=body)  # DataDome déjà écarté ici
        if resp.status == 403:
            error = ApiError(resp.status, "/cart/update", resp.text)
            if error.code is None:
                # 403 sans code métier : session expirée en cours de tâche, ou refus durable qui ne
                # vient pas d'elle (CSRF, consentement, panier verrouillé…). Une requête de plus,
                # dans ce seul cas, pour trancher : session invalide → NotAuthenticated (la passerelle
                # attend un humain) ; valide → ApiError (la synchro classe l'article `http_403`).
                if not self.session.user_info().get("authenticated"):
                    raise NotAuthenticated("/cart/update : écriture refusée (HTTP 403), session expirée")
            raise error
        raw = read_json(resp, "/cart/update")  # 401 → NotAuthenticated
        self.last_raw = raw
        return parse_cart(raw)
