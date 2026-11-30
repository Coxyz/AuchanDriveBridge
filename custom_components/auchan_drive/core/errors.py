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


class DataDomeChallenge(AuchanError):
    """DataDome a bloqué la requête et demande un challenge (captcha) : ne rien forcer.

    Le lien du challenge reste dans `.url`, hors du message : il porte l'identifiant DataDome du client.
    """

    def __init__(self, status: int, url: str | None):
        self.status = status
        self.url = url
        super().__init__(f"DataDome a bloqué la requête (HTTP {status}) : ne pas insister, réessayer plus tard.")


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
    contenir des données personnelles, et le message finit dans les journaux.
    """

    def __init__(self, status: int, path: str, body: str):
        self.status = status
        self.path = path
        self.body = body
        self.code: str | None = _cart_error_code(body)
        hint = CART_ERROR_CODES.get(self.code) if self.code else None
        super().__init__(f"HTTP {status} sur {path}" + (f" : {hint} (code {self.code})" if hint else ""))


class NoStoreSelected(AuchanError):
    """Aucun drive choisi sur le compte : sans lui, pas de vendeur, donc pas d'écriture du panier."""

    def __init__(self) -> None:
        super().__init__("aucun drive choisi sur le compte : choisis-en un sur le site d'Auchan")


class CartChanged(AuchanError):
    """Le panier relu n'a pas la quantité attendue : il a changé ailleurs (appli, site). Rien n'a été écrit."""

    def __init__(self) -> None:
        super().__init__("le panier a changé ailleurs : vérifie la quantité et réessaie")


class SchemaChanged(AuchanError):
    """La réponse ne ressemble plus à ce qu'on attend : le site a probablement changé.

    Le message est écrit par nous ; l'extrait de réponse éventuel reste dans `.body`, hors du message.
    """

    def __init__(self, message: str, body: str | None = None):
        self.body = body
        super().__init__(message)


class LimitExceeded(AuchanError):
    """Une quantité ou un montant dépasse un plafond de sécurité."""
