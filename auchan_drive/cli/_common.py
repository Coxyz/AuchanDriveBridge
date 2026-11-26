"""Aides partagées par les commandes."""

from __future__ import annotations

import json
from dataclasses import asdict

from ..auchan.client import AuchanClient


def dump(obj) -> None:
    """Affiche un objet (dataclass, liste ou dict) en JSON lisible."""
    print(json.dumps(obj if isinstance(obj, (list, dict)) else asdict(obj), ensure_ascii=False, indent=1, default=str))


def ensure_session(client: AuchanClient) -> dict:
    """Profil déjà connecté : renouvelle la session si besoin (SSO silencieux) au lieu de
    continuer en anonyme sur un autre panier. Profil anonyme : simple lecture de l'état."""
    if client.transport.profile.meta_file.exists():
        return client.session.ensure(require_auth=True)
    return client.session.user_info()
