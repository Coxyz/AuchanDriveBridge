"""Session du site : état de connexion et entretien.

GET  /auth/user-info          état de connexion, `expiry` (secondes epoch) du jeton d'accès
GET  /auth/force-refresh      renouvelle le jeton ET le cookie `connect.sid` (cookie glissant de 24 h)
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from .errors import ApiError, NotAuthenticated, SchemaChanged
from .transport import HttpTransport, read_json

log = logging.getLogger(__name__)

# Seuil par défaut de `keep_alive` : en dessous de 10 minutes restantes, on renouvelle.
MIN_REMAINING = 600


class SessionApi:
    def __init__(self, t: HttpTransport, *, now: Callable[[], float] = time.time):
        self.t = t
        self.now = now  # horloge (secondes epoch), remplaçable dans les tests
        self._authenticated: bool | None = None

    def user_info(self) -> dict:
        """Réponse de /auth/user-info. Contient des données personnelles : ni journal, ni stockage."""
        data = read_json(self.t.request("GET", "/auth/user-info"), "/auth/user-info")
        self._authenticated = bool(data.get("authenticated"))
        return data

    def is_authenticated(self) -> bool:
        """État de connexion, lu une fois puis gardé (relu à chaque `user_info` ou `keep_alive`)."""
        if self._authenticated is None:
            self.user_info()
        return bool(self._authenticated)

    def keep_alive(self, *, min_remaining: int = MIN_REMAINING) -> int:
        """Garde la session en vie ; renvoie l'`expiry` (secondes epoch) du jeton d'accès.

        Si le jeton expire dans moins de `min_remaining` secondes (ou si la session paraît perdue),
        `GET /auth/force-refresh` puis relecture. Toujours non connecté après coup → NotAuthenticated
        (une connexion humaine est nécessaire).
        """
        info = self.user_info()
        expiry = _expiry(info) if info.get("authenticated") else None
        if expiry is not None and expiry - self.now() >= min_remaining:
            return expiry

        resp = self.t.request("GET", "/auth/force-refresh")
        log.debug("force-refresh → HTTP %s", resp.status)
        if resp.status >= 400 and resp.status != 401:
            # 401 : session perdue, tranché par la relecture ci-dessous. Le reste est une panne du site.
            raise ApiError(resp.status, "/auth/force-refresh", resp.text)
        info = self.user_info()
        if not info.get("authenticated"):
            raise NotAuthenticated("Session Auchan expirée : une nouvelle connexion est nécessaire.")
        expiry = _expiry(info)
        if expiry is None:
            raise SchemaChanged("/auth/user-info : champ `expiry` absent ou illisible")
        return expiry


def _expiry(info: dict) -> int | None:
    value = info.get("expiry")
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return int(value)
