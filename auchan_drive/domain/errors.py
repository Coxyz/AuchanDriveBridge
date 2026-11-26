"""Erreurs explicites : chaque panne doit dire quoi faire."""

from __future__ import annotations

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


class ApiError(AuchanError):
    def __init__(self, status: int, path: str, body: str):
        self.status = status
        self.path = path
        self.body = body
        # Code métier Auchan (CART_ERROR_CODES) trouvé dans le corps, sinon None.
        self.code: str | None = next((code for code in CART_ERROR_CODES if code in body), None)
        hint = CART_ERROR_CODES.get(self.code) if self.code else None
        super().__init__(
            f"HTTP {status} sur {path}" + (f" : {hint}" if hint else "") + f"\n{body[:300]}"
        )


class SchemaChanged(AuchanError):
    """La réponse ne ressemble plus à ce qu'on attend : le site a probablement changé."""


class LimitExceeded(AuchanError):
    """Une quantité ou un montant dépasse un plafond de sécurité."""
