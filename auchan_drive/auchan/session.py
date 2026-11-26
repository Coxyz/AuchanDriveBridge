"""Session du site : état de connexion et renouvellement OIDC silencieux.

  GET  /auth/user-info          état de connexion
  GET  /auth/silent-check-sso   renouvellement OIDC silencieux (prompt=none)
"""

from __future__ import annotations

import json
import re

from ..domain.errors import NotAuthenticated, SchemaChanged
from .transport import Transport, read_json

_POSTMESSAGE_RE = re.compile(r"postMessage\((\{.*?\})\s*,", re.S)


class SessionApi:
    def __init__(self, t: Transport):
        self.t = t
        self._authenticated: bool | None = None

    def user_info(self) -> dict:
        data = read_json(self.t.request("GET", "/auth/user-info"), "/auth/user-info")
        self._authenticated = bool(data.get("authenticated"))
        return data

    def is_authenticated(self) -> bool:
        """État de connexion, lu une fois puis gardé (relu après `refresh`)."""
        if self._authenticated is None:
            self.user_info()
        return bool(self._authenticated)

    def refresh(self) -> bool:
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

    def ensure(self, require_auth: bool = True) -> dict:
        info = self.user_info()
        if info.get("authenticated") or not require_auth:
            return info
        if self.refresh():
            info = self.user_info()
            if info.get("authenticated"):
                return info
        raise NotAuthenticated(
            "Session expirée et renouvellement silencieux refusé : relance `auchan login` "
            "(pense à cocher « Se souvenir de moi »)."
        )
