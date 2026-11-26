"""Doublures de test : client HTTP sur un profil temporaire, site simulé par respx."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx

from auchan_drive import config
from auchan_drive.auchan.client import AuchanClient
from auchan_drive.auchan.transport import HttpTransport

CAPTCHA_URL = "https://geo.captcha-delivery.com/captcha/?initialCid=FAUX&cid=FAUX&hash=FAUX&t=fe"


@pytest.fixture
def mock_site():
    """Routeur respx : toute requête non déclarée échoue, et toute route déclarée doit servir.

    Enregistrée comme fixture par `tests/conftest.py`.
    """
    with respx.mock(base_url=config.BASE_URL, assert_all_called=True, assert_all_mocked=True) as router:
        yield router


def json_response(text: str) -> httpx.Response:
    """Réponse 200 JSON dont le corps est le texte tel quel (fixture lue sur disque)."""
    return httpx.Response(200, text=text, headers={"content-type": "application/json"})


def make_http_client(tmp_path: Path, name: str = "test", *, avec_meta: bool = False) -> AuchanClient:
    """`AuchanClient` sur un `HttpTransport` dont le profil vit dans `tmp_path`.

    `avec_meta=True` crée le fichier `<profil>.browser.json` (profil « déjà connecté »).
    Le délai entre requêtes est supprimé par la fixture automatique de `tests/conftest.py`.
    """
    profile = config.Profile(name, root=tmp_path)
    if avec_meta:
        profile.meta_file.write_text("{}", encoding="utf-8")
    return AuchanClient(HttpTransport(profile))
