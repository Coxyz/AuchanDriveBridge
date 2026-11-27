"""Tests de caractérisation de la CLI (`auchan_drive.cli.main`), appelée en processus, HTTP simulé par respx."""

import json

import pytest

from auchan_drive import config
from auchan_drive.cli.main import main
from tests.fakes import CAPTCHA_URL, json_response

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
    """Profil `x` dans un dossier temporaire."""
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)


def _profil_connecte(tmp_path):
    """Un profil qui a déjà fait un login (fichier meta) : la CLI tente alors le SSO silencieux."""
    (tmp_path / "x.browser.json").write_text("{}", encoding="utf-8")


def test_cart_code_0_et_sortie(mock_site, load_fixture, capsys):
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))
    mock_site.get("/cart").mock(return_value=json_response(load_fixture("cart.json")))

    code = main(["--profile", "x", "cart"])

    sortie = capsys.readouterr()
    assert code == 0
    assert sortie.out == CART_ATTENDU
    assert sortie.err == ""


def test_cart_json(mock_site, load_fixture, capsys):
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))
    mock_site.get("/cart").mock(return_value=json_response(load_fixture("cart.json")))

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


def test_set_force_au_dela_de_99_code_1_sans_ecriture(mock_site, load_fixture, capsys):
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))

    code = main(["--profile", "x", "set", "prod", "offre", "100", "--force"])

    sortie = capsys.readouterr()
    assert code == 1
    assert "quantité 100 > 99" in sortie.err
    assert mock_site.calls.call_count == 1  # aucune lecture ni écriture du panier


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


def test_unblock_leve_le_blocage_sans_toucher_a_auchan(tmp_path, mock_site, capsys):
    from auchan_drive.storage.db import Database
    from auchan_drive.storage.state import StateRepo

    db = Database(tmp_path / "x.db")
    StateRepo(db).set("blocked", '{"since": "2026-11-26T10:00:00+00:00", "reason": "datadome_http_403"}')
    db.close()

    code = main(["--profile", "x", "unblock"])

    sortie = capsys.readouterr().out
    assert code == 0
    assert len(sortie.strip().splitlines()) == 1 and "débloqu" in sortie
    db = Database(tmp_path / "x.db")
    assert StateRepo(db).get("blocked") is None
    db.close()
    assert mock_site.calls.call_count == 0


def test_unblock_sans_blocage(tmp_path, capsys):
    from auchan_drive.storage.db import Database

    Database(tmp_path / "x.db").close()
    assert main(["--profile", "x", "unblock"]) == 0
    assert len(capsys.readouterr().out.strip().splitlines()) == 1


def test_unblock_sans_base_code_1_et_rien_cree(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("AUCHAN_API_PROFILE", raising=False)
    assert main(["--profile", "x", "unblock"]) == 1
    assert "aucune base pour le profil x" in capsys.readouterr().err
    assert not (tmp_path / "x.db").exists()


def test_unblock_suit_le_profil_de_serve(tmp_path, capsys, monkeypatch):
    """Sans --profile : AUCHAN_API_PROFILE, comme `serve` (sinon default)."""
    _bloque(tmp_path, "maison")
    monkeypatch.setenv("AUCHAN_API_PROFILE", "maison")
    assert main(["unblock"]) == 0
    assert "débloqu" in capsys.readouterr().out
    from auchan_drive.storage.state import read_blocked

    assert read_blocked(tmp_path / "maison.db") is None
    _bloque(tmp_path, "maison")
    assert main(["--profile", "x", "unblock"]) == 1  # l'option l'emporte sur la variable
    assert read_blocked(tmp_path / "maison.db") is not None


def test_unblock_sans_option_ni_variable_profil_default(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("AUCHAN_API_PROFILE", raising=False)
    _bloque(tmp_path, "default")
    assert main(["unblock"]) == 0
    from auchan_drive.storage.state import read_blocked

    assert read_blocked(tmp_path / "default.db") is None


def test_unblock_passe_les_taches_bloquees_en_echec(tmp_path, capsys):
    from auchan_drive.storage.db import Database
    from auchan_drive.storage.jobs import JobRepo, JobStatus

    db = Database(tmp_path / "x.db")
    job, _ = JobRepo(db).create("sync", {"items": []})
    JobRepo(db).set_status(job.id, JobStatus.BLOCKED, error="DataDome (HTTP 403)")
    db.close()

    assert main(["--profile", "x", "unblock"]) == 0
    assert len(capsys.readouterr().out.strip().splitlines()) == 1
    db = Database(tmp_path / "x.db")
    fini = JobRepo(db).get(job.id)
    db.close()
    assert fini.status is JobStatus.FAILED
    assert fini.error == "bloqué par l'anti-bot, à renvoyer"


# --- profil bloqué par DataDome (base de l'API) : la CLI n'envoie rien -------------------------------


def _bloque(tmp_path, nom: str = "x") -> None:
    from auchan_drive.storage.db import Database
    from auchan_drive.storage.state import StateRepo

    db = Database(tmp_path / f"{nom}.db")
    StateRepo(db).set("blocked", '{"since": "2026-11-26T10:00:00+00:00", "reason": "datadome_http_403"}')
    db.close()


@pytest.mark.parametrize(
    "commande",
    [["cart"], ["status"], ["refresh"], ["search", "lait"], ["set", "p", "o", "1"], ["smoke"], ["capture"]],
)
def test_profil_bloque_refuse_les_commandes_reseau_code_3(tmp_path, mock_site, capsys, commande):
    _bloque(tmp_path)

    code = main(["--profile", "x", *commande])

    sortie = capsys.readouterr()
    assert code == 3
    assert "bloqué par DataDome" in sortie.err and "auchan unblock" in sortie.err
    assert mock_site.calls.call_count == 0


def test_profil_bloque_n_empeche_pas_routes(tmp_path, capsys):
    _bloque(tmp_path)
    capture = tmp_path / "vide.jsonl"
    capture.write_text("", encoding="utf-8")
    assert main(["--profile", "x", "routes", str(capture)]) == 0


def test_blocage_d_un_autre_profil_sans_effet(tmp_path, mock_site, load_fixture):
    _bloque(tmp_path, "autre")
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))
    mock_site.get("/cart").mock(return_value=json_response(load_fixture("cart.json")))
    assert main(["--profile", "x", "cart"]) == 0


def test_sans_base_la_cli_n_en_cree_pas(tmp_path, mock_site, load_fixture):
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))
    mock_site.get("/cart").mock(return_value=json_response(load_fixture("cart.json")))
    assert main(["--profile", "x", "cart"]) == 0
    assert not (tmp_path / "x.db").exists()


@pytest.mark.parametrize(
    ("statut", "attendu"), [(500, "HTTP 500 sur /cart"), (200, "/cart : réponse non JSON")]
)
def test_sortie_de_la_cli_sans_le_corps_d_auchan(mock_site, load_fixture, capsys, statut, attendu):
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))
    mock_site.get("/cart").respond(statut, text="<html>MARQUEUR-PERSO</html>")

    assert main(["--profile", "x", "cart"]) == 1

    sortie = capsys.readouterr()
    assert attendu in sortie.err
    assert "MARQUEUR-PERSO" not in sortie.err + sortie.out
