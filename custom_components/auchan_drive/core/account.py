"""Compte : drive choisi, fidélité et prochain créneau (lecture seule).

GET  /journey                         drive / mode de retrait actif
GET  /client/accueil/loyalty-infos    cagnotte Waaoh! (fragment crest)
GET  /fidelite/accueil                bons et défis (page)
GET  /fragment/slot                   prochain créneau « Dès … » (fragment crest, lecture seule)
"""

from __future__ import annotations

from .errors import ApiError
from .models import Loyalty, NextSlot, StoreContext
from .parsing import parse_loyalty, parse_next_slot, parse_store
from .transport import HttpTransport, get_page, read_json


class AccountApi:
    def __init__(self, t: HttpTransport):
        self.t = t

    # ---------- drive ----------

    def journey(self) -> dict:
        return read_json(self.t.request("GET", "/journey"), "/journey")

    def store(self) -> StoreContext | None:
        return parse_store(self.journey())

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
