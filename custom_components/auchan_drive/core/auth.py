"""Connexion par adresse collée (flux OIDC du site, validé par un essai réel le 30/11/2026).

1. `start_login` : `GET /auth/login/2F` sur une session neuve → 302 vers Keycloak. On rend cette URL avec
   `&response_mode=fragment` : après la connexion dans SON navigateur, l'utilisateur atterrit sur
   `https://www.auchan.fr/#state=…&session_state=…&code=…`, que le site ne consomme pas.
2. `finish_login` : l'utilisateur colle cette adresse ; on rejoue le retour OIDC
   `GET /auth/login/2F?auth_callback=1&state&session_state&code` avec LA MÊME session (le `state` est lié
   à son cookie `connect.sid`), puis on vérifie `/auth/user-info`.

Le code expire en moins de 75 s. Ni le code, ni le `state`, ni une valeur de `user-info` n'entrent dans un
message d'erreur ou un journal.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import urllib.parse
from dataclasses import dataclass
from typing import Literal

from .errors import ApiError, AuchanError, SchemaChanged
from .session import SessionApi
from .transport import HttpTransport

log = logging.getLogger(__name__)

LOGIN_PATH = "/auth/login/2F"
SITE_HOST = "www.auchan.fr"

LoginReason = Literal["adresse_invalide", "lien_different", "code_expire", "refuse"]

_MESSAGES: dict[str, str] = {
    "adresse_invalide": (
        "Adresse collée invalide : copier l'adresse complète de la page www.auchan.fr affichée après la connexion."
    ),
    "lien_different": "L'adresse collée ne vient pas du dernier lien de connexion : recommencer avec un nouveau lien.",
    "code_expire": "Code de connexion expiré (il vaut moins de 75 s) : recommencer avec un nouveau lien.",
    "refuse": "Auchan a refusé la connexion : recommencer avec un nouveau lien.",
}


class LoginError(AuchanError):
    """Échec de la connexion par adresse collée. `reason` dit quoi montrer ; le message est fixe."""

    def __init__(self, reason: LoginReason):
        self.reason = reason
        super().__init__(_MESSAGES[reason])


@dataclass(frozen=True)
class LoginStart:
    """Début de connexion : l'URL à ouvrir dans le navigateur et le `state` attendu au retour."""

    authorize_url: str
    state: str


def start_login(transport: HttpTransport) -> LoginStart:
    """Démarre la connexion sur `transport` (session neuve, à garder jusqu'à `finish_login`)."""
    resp = transport.request("GET", LOGIN_PATH, accept_json=False, follow_redirects=False)
    location = resp.headers.get("location", "")
    if resp.status != 302 or not location:
        raise SchemaChanged(f"{LOGIN_PATH} : redirection vers la connexion attendue (HTTP {resp.status})")
    states = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query).get("state")
    if not states or not states[0]:
        raise SchemaChanged(f"{LOGIN_PATH} : `state` absent de la redirection vers la connexion")
    return LoginStart(authorize_url=location + "&response_mode=fragment", state=states[0])


# Entourage fréquent d'une adresse copiée (guillemets d'un message, chevrons d'un e-mail).
_WRAPPERS = "\"'<>"


def _read_pasted(pasted: str) -> dict[str, str]:
    """Paramètres OIDC de l'adresse collée : le fragment d'abord, sinon la requête.

    Un `error=` (connexion refusée ou annulée côté Keycloak) → `refuse`."""
    cleaned = pasted.strip().strip(_WRAPPERS).strip()
    try:
        parts = urllib.parse.urlsplit(cleaned)
        host = parts.hostname
    except ValueError:
        raise LoginError("adresse_invalide") from None
    if parts.scheme != "https" or host != SITE_HOST:
        raise LoginError("adresse_invalide")
    fragment = urllib.parse.parse_qs(parts.fragment)
    query = urllib.parse.parse_qs(parts.query)
    if "error" in fragment or "error" in query:
        raise LoginError("refuse")
    params = fragment if "code" in fragment else query
    found = {key: values[0] for key, values in params.items() if values and values[0]}
    if not found.get("state") or not found.get("code"):
        raise LoginError("adresse_invalide")
    return found


def finish_login(transport: HttpTransport, start: LoginStart, pasted: str) -> dict:
    """Termine la connexion avec l'adresse collée ; renvoie `user_info` (données personnelles : ne rien garder
    d'autre que ce qui est nécessaire, ne rien journaliser)."""
    found = _read_pasted(pasted)
    if not hmac.compare_digest(found["state"].encode(), start.state.encode()):
        raise LoginError("lien_different")

    params = {
        "auth_callback": "1",
        "state": found["state"],
        "session_state": found.get("session_state"),
        "code": found["code"],
        "iss": found.get("iss"),  # ajouté par Keycloak (RFC 9207) ; absent → non envoyé
    }
    resp = transport.request("GET", LOGIN_PATH, params=params, accept_json=False, follow_redirects=False)
    log.debug("retour de connexion → HTTP %s", resp.status)
    if resp.status >= 400:
        # Corps ignoré : il pourrait reprendre les paramètres de la requête.
        raise ApiError(resp.status, LOGIN_PATH, "")
    if not 300 <= resp.status < 400:
        raise SchemaChanged(f"{LOGIN_PATH} : redirection attendue au retour de connexion (HTTP {resp.status})")
    if "accessDenied" in resp.headers.get("location", ""):
        raise LoginError("code_expire")

    info = SessionApi(transport).user_info()
    if not info.get("authenticated"):
        raise LoginError("refuse")
    return info


def account_fingerprint(user_info: dict) -> str:
    """Pseudonyme stable du compte (pas une donnée anonyme) : 16 premiers hex du SHA-256 de `rcw_id`."""
    rcw_id = user_info.get("rcw_id")
    if rcw_id is None or rcw_id == "":
        raise SchemaChanged("/auth/user-info : identifiant de compte (`rcw_id`) absent")
    return hashlib.sha256(str(rcw_id).encode()).hexdigest()[:16]
