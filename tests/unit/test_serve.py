"""Commande `auchan serve` et enveloppe ASGI du serveur, sans jamais lancer uvicorn."""

from __future__ import annotations

import pytest
import uvicorn

from auchan_drive import config
from auchan_drive.api import server
from auchan_drive.cli.main import main

JETON = "s" * 40


@pytest.fixture(autouse=True)
def etat_temporaire(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setenv("AUCHAN_API_TOKENS", JETON)
    monkeypatch.delenv("AUCHAN_API_PROFILE", raising=False)
    monkeypatch.delenv("AUCHAN_MAX_CART_CENTS", raising=False)


@pytest.fixture
def appels(monkeypatch):
    """Remplace `uvicorn.run` : les arguments sont relevés, aucun serveur ne démarre."""
    vus: list[tuple[object, dict]] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: vus.append((app, kw)))
    return vus


def test_serve_refuse_une_ip_lan_sans_option(appels, capsys):
    code = main(["--profile", "dev", "serve", "--host", "192.168.1.20"])
    assert code == 1
    assert appels == []
    assert "--allow-lan" in capsys.readouterr().err


@pytest.mark.parametrize("hote", ["0.0.0.0", "::", "auchan.local"])
def test_serve_refuse_toute_adresse_non_locale(appels, hote):
    assert main(["serve", "--host", hote]) == 1
    assert appels == []


def test_serve_accepte_le_lan_avec_option(appels, capsys):
    assert main(["--profile", "dev", "serve", "--host", "0.0.0.0", "--allow-lan"]) == 0
    assert appels[0][1]["host"] == "0.0.0.0"
    assert "LAN" in capsys.readouterr().err


@pytest.mark.parametrize("hote", ["127.0.0.1", "localhost", "::1"])
def test_serve_accepte_les_adresses_locales(appels, hote):
    assert main(["serve", "--host", hote]) == 0
    assert appels[0][1]["host"] == hote


def test_serve_lance_uvicorn_un_seul_worker_et_journal_sur(appels, monkeypatch):
    monkeypatch.setenv("AUCHAN_API_PROFILE", "autre")
    assert main(["--profile", "dev", "serve", "--port", "9000"]) == 0
    app, kw = appels[0]
    assert kw["workers"] == 1
    assert (kw["host"], kw["port"]) == ("127.0.0.1", 9000)
    assert kw["access_log"] is False  # remplacé par notre journal sans chaîne de requête
    assert kw["log_config"] is server.LOG_CONFIG
    assert isinstance(app, server.SafeASGI)
    settings = app.app.state.settings
    # L'option globale `--profile` l'emporte sur AUCHAN_API_PROFILE.
    assert settings.profile == "dev"
    assert (settings.host, settings.port) == ("127.0.0.1", 9000)


def test_serve_defauts(appels):
    assert main(["serve"]) == 0
    app, kw = appels[0]
    assert (kw["host"], kw["port"]) == ("127.0.0.1", 8765)
    assert app.app.state.settings.profile == "default"


def test_serve_profil_lu_dans_l_environnement_sans_option(appels, monkeypatch):
    monkeypatch.setenv("AUCHAN_API_PROFILE", "dev")
    assert main(["serve"]) == 0
    assert appels[0][0].app.state.settings.profile == "dev"


def test_serve_option_profil_l_emporte_sur_l_environnement(appels, monkeypatch):
    monkeypatch.setenv("AUCHAN_API_PROFILE", "dev")
    assert main(["--profile", "x", "serve"]) == 0
    assert appels[0][0].app.state.settings.profile == "x"


def test_autres_commandes_ignorent_auchan_api_profile(monkeypatch, tmp_path, mock_site, load_fixture):
    # Seuls `serve` et `unblock` suivent la variable de l'API : `search` reste sur `default`, même
    # quand le profil de la variable est bloqué (sinon il refuserait de partir, code 3).
    from auchan_drive.storage.db import Database
    from auchan_drive.storage.state import StateRepo

    db = Database(tmp_path / "dev.db")
    StateRepo(db).set("blocked", '{"since": "2026-11-26T10:00:00+00:00", "reason": "datadome_http_403"}')
    db.close()
    monkeypatch.setenv("AUCHAN_API_PROFILE", "dev")
    mock_site.get("/recherche").respond(200, text=load_fixture("search_redirect.html"))
    assert main(["search", "lait", "--limit", "1"]) == 0
    assert not (tmp_path / "default.db").exists()


def test_serve_allow_lan_explique_toutes_les_interfaces(appels, capsys):
    assert main(["serve", "--host", "0.0.0.0", "--allow-lan"]) == 0
    assert "toutes les interfaces" in capsys.readouterr().err


def test_serve_sans_jeton_refuse_de_demarrer(appels, monkeypatch, capsys):
    monkeypatch.delenv("AUCHAN_API_TOKENS")
    assert main(["serve"]) == 1
    assert appels == []
    assert "AUCHAN_API_TOKENS" in capsys.readouterr().err


@pytest.mark.parametrize("port", ["0", "70000"])
def test_serve_refuse_un_port_invalide(appels, port):
    assert main(["serve", "--port", port]) == 1
    assert appels == []
