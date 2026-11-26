"""Tests de caractérisation de la CLI (`auchan_drive.cli.main`), appelée en processus, HTTP simulé par respx."""

import json

import httpx
import pytest
import respx

from auchan_drive import config
from auchan_drive.cli import main
from auchan_drive.transport import Pacer

BASE = config.BASE_URL
CAPTCHA_URL = "https://geo.captcha-delivery.com/captcha/?initialCid=FAUX&cid=FAUX&hash=FAUX&t=fe"

CART_ATTENDU = (
    "Panier 00000000-0000-4000-8000-000000000001 (version 20) — total 13,30 €\n"
    "  1 × LACTEL Vita'Vie Lait 12 vitamines — 6,81 € = 5,71 €\n"
    "      productId fe940762-4d98-46f6-b193-b7e7dd6ba000  offerId 03de7d5c-e479-5b05-8e60-2f4035b2636a"
    "  EAN 3428271240029  max 26\n"
    "  1 × LACTEL Lait demi-écrémé UHT — 7,59 € = 7,59 €\n"
    "      productId 2195be55-0125-4266-9da4-360388afa760  offerId b132c8db-1f19-56d3-95ef-a9fb559cc7b8"
    "  EAN 3252210490110  max 8\n"
)


@pytest.fixture(autouse=True)
def etat_temporaire(tmp_path, monkeypatch):
    """Profil `x` dans un dossier temporaire, sans délai entre requêtes."""
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(Pacer, "wait", lambda self: None)


@pytest.fixture
def mock_site():
    """Aucun accès réseau réel : toute requête non déclarée échoue."""
    with respx.mock(base_url=BASE, assert_all_called=False, assert_all_mocked=True) as router:
        yield router


def _json_response(text: str) -> httpx.Response:
    return httpx.Response(200, text=text, headers={"content-type": "application/json"})


def _profil_connecte(tmp_path):
    """Un profil qui a déjà fait un login (fichier meta) : la CLI tente alors le SSO silencieux."""
    (tmp_path / "x.browser.json").write_text("{}", encoding="utf-8")


def test_cart_code_0_et_sortie(mock_site, load_fixture, capsys):
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))
    mock_site.get("/cart").mock(return_value=_json_response(load_fixture("cart.json")))

    code = main(["--profile", "x", "cart"])

    sortie = capsys.readouterr()
    assert code == 0
    assert sortie.out == CART_ATTENDU
    assert sortie.err == ""


def test_cart_json(mock_site, load_fixture, capsys):
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))
    mock_site.get("/cart").mock(return_value=_json_response(load_fixture("cart.json")))

    assert main(["--profile", "x", "cart", "--json"]) == 0

    donnees = json.loads(capsys.readouterr().out)
    assert donnees["cart_id"] == "00000000-0000-4000-8000-000000000001"
    assert len(donnees["lines"]) == 2


def test_cart_session_refusee_code_2(tmp_path, mock_site, capsys):
    _profil_connecte(tmp_path)
    mock_site.get("/auth/user-info").respond(200, json={"authenticated": False})
    mock_site.get("/auth/silent-check-sso").respond(
        200, text='<script>parent.postMessage({"authenticated":false}, "https://www.auchan.fr");</script>'
    )

    code = main(["--profile", "x", "cart"])

    sortie = capsys.readouterr()
    assert code == 2
    assert "Session expirée et renouvellement silencieux refusé" in sortie.err
    assert sortie.out == ""


def test_cart_datadome_code_3(mock_site, capsys):
    mock_site.get("/auth/user-info").respond(
        403, headers={"x-dd-b": "1", "content-type": "application/json"}, json={"url": CAPTCHA_URL}
    )

    code = main(["--profile", "x", "cart"])

    sortie = capsys.readouterr()
    assert code == 3
    assert "DataDome a bloqué la requête (HTTP 403)" in sortie.err
    assert CAPTCHA_URL in sortie.err


def test_refresh_refuse_code_2(mock_site, capsys):
    mock_site.get("/auth/user-info").respond(200, json={"authenticated": False})
    mock_site.get("/auth/silent-check-sso").respond(
        200, text='<script>parent.postMessage({"authenticated":false}, "https://www.auchan.fr");</script>'
    )

    code = main(["--profile", "x", "refresh"])

    assert code == 2
    assert "SSO silencieux : refusé (connexion humaine nécessaire)" in capsys.readouterr().out


def test_set_au_dela_de_12_code_1_sans_ecriture(mock_site, load_fixture, capsys):
    # caractérisation : comportement actuel, à revoir — la CLI lit d'abord l'état de connexion (_session)
    # avant que `set_quantity` ne refuse la quantité ; aucune requête d'écriture ni de panier n'est faite.
    user_info = mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))

    code = main(["--profile", "x", "set", "prod", "offre", "13"])

    sortie = capsys.readouterr()
    assert code == 1
    assert "quantité 13 > 12" in sortie.err
    assert mock_site.calls.call_count == 1
    assert user_info.called


def test_cart_erreur_api_code_1(mock_site, load_fixture, capsys):
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))
    mock_site.get("/cart").respond(500, text="boom")

    code = main(["--profile", "x", "cart"])

    assert code == 1
    assert "HTTP 500 sur /cart" in capsys.readouterr().err


def test_search_sortie(mock_site, load_fixture, capsys):
    mock_site.get("/recherche").respond(200, text=load_fixture("search_redirect.html"))

    assert main(["--profile", "x", "search", "lait", "--limit", "1"]) == 0

    lignes = capsys.readouterr().out.splitlines()
    assert lignes[0] == "✓ AUCHAN Lait demi-écrémé stérilisé UHT — 8x1L — 7,09 € (0,89€ / l)"
    assert lignes[1] == (
        "    productId 8a61d072-97ff-423e-8349-ab2107881f91  offerId b54cea3d-e9a0-525a-b2a6-f09029b7fa42"
        "  stock 22  ref C1171534"
    )
    assert len(lignes) == 2
