"""Compte : drive choisi et fidélité (lecture seule, sauf le choix du drive).

  GET  /journey                         drive / mode de retrait actif
  POST /journey/update                  choisir un drive (formulaire)
  GET  /client/accueil/loyalty-infos    cagnotte Waaoh! (fragment crest)
  GET  /fidelite/accueil                bons et défis (page)
  GET  /fragment/slot                   prochain créneau « Dès … » (fragment crest, lecture seule)
"""

from __future__ import annotations

from typing import Any

from ..domain.errors import ApiError, SchemaChanged
from ..domain.models import Loyalty, NextSlot, StoreContext
from .parsing import parse_loyalty, parse_next_slot, parse_store
from .session import SessionApi
from .transport import Transport, get_page, read_json


class AccountApi:
    def __init__(self, t: Transport, session: SessionApi | None = None):
        self.t = t
        self.session = session or SessionApi(t)

    # ---------- drive ----------

    def journey(self) -> dict:
        return read_json(self.t.request("GET", "/journey"), "/journey")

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
        data = read_json(self.t.request("POST", "/journey/update", form=form), "/journey/update")
        if not self.session.is_authenticated():
            # En anonyme, c'est le JavaScript du site qui pose ce cookie : on l'imite.
            self.t.set_cookie("lark-journey", data["id"])
        store = parse_store(data)
        if not store:
            raise SchemaChanged("/journey/update : pas de contexte GROCERY dans la réponse")
        return store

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

    # ---------- créneau ----------

    def next_slot(self) -> NextSlot | None:
        """Prochain créneau annoncé (« Dès … »), lecture seule : ne réserve rien, ne crée aucun brouillon."""
        path = "/fragment/slot"
        resp = self.t.request("GET", path, params={"displayMode": "JOURNEY_BUTTON"}, crest="slot-renderer")
        if resp.status >= 400:
            raise ApiError(resp.status, path, resp.text)
        return parse_next_slot(resp.text)

    # ---------- fidélité ----------

    def loyalty(self, full: bool = True) -> Loyalty:
        """Cagnotte Waaoh! (fragment léger) + bons et défis (page fidélité si `full`)."""
        infos = self.t.request("GET", "/client/accueil/loyalty-infos", crest="customer-renderer")
        if infos.status >= 400:
            raise ApiError(infos.status, "/client/accueil/loyalty-infos", infos.text)
        page = get_page(self.t, "/fidelite/accueil").text if full else None
        return parse_loyalty(infos.text, page)
