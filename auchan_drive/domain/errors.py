"""Erreurs explicites : chaque panne doit dire quoi faire."""

from __future__ import annotations

import json
import re

# Codes métier renvoyés par /cart/update (lus dans /cart/config).
CART_ERROR_CODES = {
    "99001": "produit indisponible",
    "99002": "produit indisponible",
    "99003": "produit indisponible",
    "99004": "produit indisponible",
    "99005": "produit indisponible",
    "99006": "quantité maximum atteinte pour ce produit",
    "99007": "produit indisponible suite à la modification",
}


class AuchanError(Exception):
    """Erreur générique du client Auchan."""


class NotAuthenticated(AuchanError):
    """La session n'est pas (ou plus) connectée."""


class NetworkError(AuchanError):
    """Auchan injoignable (DNS, connexion, délai dépassé) : passager, à réessayer plus tard."""


class Interrupted(AuchanError):
    """Arrêt du service demandé : la requête n'est pas partie, la tâche sera rejouée au prochain démarrage."""


class NeedsHuman(AuchanError):
    """Une action humaine est nécessaire (connexion, code e-mail, challenge)."""


class DataDomeChallenge(NeedsHuman):
    """DataDome a bloqué la requête et demande un challenge (captcha)."""

    def __init__(self, status: int, url: str | None):
        self.status = status
        self.url = url
        super().__init__(
            f"DataDome a bloqué la requête (HTTP {status}). Ne force pas : ouvre le site "
            "dans le Chrome du profil (`auchan login`) et résous le challenge à la main, "
            "ou réessaie avec `--transport browser`."
            + (f"\nLien du challenge : {url}" if url else "")
        )


_CODE_RE = re.compile(r"(?<!\d)(?:" + "|".join(CART_ERROR_CODES) + r")(?!\d)")


def _cart_error_code(body: str) -> str | None:
    """Code métier Auchan (CART_ERROR_CODES) d'un corps d'erreur, sinon None.

    D'abord le champ JSON `code` / `errorCode` s'il existe, puis le PREMIER code isolé du texte
    (bornes numériques : un horodatage qui contient 99001 n'en est pas un).
    """
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    if isinstance(data, dict):
        for field in ("code", "errorCode"):
            value = str(data.get(field, ""))
            if value in CART_ERROR_CODES:
                return value
    match = _CODE_RE.search(body)
    return match.group(0) if match else None


class ApiError(AuchanError):
    """Réponse d'Auchan en erreur (HTTP ≥ 400).

    Le corps reste dans `.body` (lu pour le code métier) et n'entre JAMAIS dans le message : il peut
    contenir des données personnelles, et le message finit dans les tâches, les journaux, la CLI.
    """

    def __init__(self, status: int, path: str, body: str):
        self.status = status
        self.path = path
        self.body = body
        self.code: str | None = _cart_error_code(body)
        hint = CART_ERROR_CODES.get(self.code) if self.code else None
        super().__init__(f"HTTP {status} sur {path}" + (f" : {hint} (code {self.code})" if hint else ""))


class NotFound(AuchanError):
    """La ressource demandée n'existe pas chez Auchan (ex. fiche produit en 404)."""


class SchemaChanged(AuchanError):
    """La réponse ne ressemble plus à ce qu'on attend : le site a probablement changé.

    Le message est écrit par nous ; l'extrait de réponse éventuel reste dans `.body`, hors du message.
    """

    def __init__(self, message: str, body: str | None = None):
        self.body = body
        super().__init__(message)


class IdempotencyConflict(AuchanError):
    """Une même `Idempotency-Key` est réutilisée avec une requête différente."""


class LimitExceeded(AuchanError):
    """Une quantité ou un montant dépasse un plafond de sécurité."""
