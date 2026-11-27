"""Enveloppe ASGI du serveur (`api/server.py`) : dernier mot sur les 500, journal d'accès sûr."""

from __future__ import annotations

import logging
import logging.config
import sys

from fastapi.testclient import TestClient

from auchan_drive.api import server
from tests.api.conftest import AUTH


def _app_qui_plante(env):
    @env.app.get("/v1/boum")
    def boum():
        raise RuntimeError("secret: jean.dupont@example.org")

    return server.SafeASGI(env.app)


def test_500_journalise_sans_trace_ni_donnee(env, caplog):
    client = TestClient(_app_qui_plante(env), raise_server_exceptions=False)
    with caplog.at_level(logging.DEBUG):
        r = client.get("/v1/boum")
    assert r.status_code == 500
    assert r.json() == {"error": "internal", "detail": "erreur interne"}
    assert caplog.records, "l'erreur doit être journalisée"
    for rec in caplog.records:
        assert rec.exc_info is None and rec.exc_text is None
    texte = caplog.text
    assert "Traceback" not in texte and "dupont" not in texte
    assert "RuntimeError" in texte and "/v1/boum" in texte


def test_500_l_exception_ne_remonte_pas_au_serveur(env):
    # Même avec raise_server_exceptions=True : l'enveloppe avale l'exception relancée par Starlette,
    # uvicorn n'a donc rien à journaliser (sa trace contiendrait le message de l'exception).
    client = TestClient(_app_qui_plante(env))
    assert client.get("/v1/boum").status_code == 500


def test_journal_d_acces_sans_chaine_de_requete(env, caplog):
    client = TestClient(server.SafeASGI(env.app))
    with caplog.at_level(logging.INFO, logger="auchan_drive.access"):
        r = client.get("/v1/health", params={"q": "lait secret"})
    assert r.status_code == 200
    lignes = [rec.getMessage() for rec in caplog.records if rec.name == "auchan_drive.access"]
    assert lignes == ["GET /v1/health 200"]


def _lignes_d_acces(caplog) -> list[str]:
    return [rec.getMessage() for rec in caplog.records if rec.name == "auchan_drive.access"]


def test_journal_d_acces_gabarit_de_route_jamais_le_chemin_brut(env, caplog):
    client = TestClient(server.SafeASGI(env.app))
    with caplog.at_level(logging.INFO, logger="auchan_drive.access"):
        client.put(
            "/v1/mappings/lait demi écrémé",
            headers=AUTH,
            json={"product_id": "p1", "offer_id": "o-p1", "name": "Lait", "default_qty": 1},
        )
        client.delete("/v1/mappings/lait demi écrémé", headers=AUTH)
        client.get("/v1/products/C123", headers=AUTH)
        client.get("/v1/jobs/inconnue", headers=AUTH)
    assert _lignes_d_acces(caplog) == [
        "PUT /v1/mappings/{label} 200",
        "DELETE /v1/mappings/{label} 204",
        "GET /v1/products/{ref} 200",
        "GET /v1/jobs/{job_id} 404",
    ]
    assert "écrémé" not in caplog.text


def test_journal_d_acces_route_inconnue_et_pages_fixes(env, caplog):
    client = TestClient(server.SafeASGI(env.app))
    with caplog.at_level(logging.INFO, logger="auchan_drive.access"):
        client.get("/v1/jean.dupont@example.org", headers=AUTH)
        client.get("/docs")
        client.get("/openapi.json")
    assert _lignes_d_acces(caplog) == ["GET <inconnue> 404", "GET /docs 200", "GET /openapi.json 200"]


def test_erreur_avant_reponse_donne_un_500():
    async def app(scope, receive, send):
        raise ValueError("donnée perso")

    client = TestClient(server.SafeASGI(app))
    r = client.get("/x")
    assert r.status_code == 500
    assert r.json()["error"] == "internal"


def test_filtre_retire_les_traces(caplog):
    filtre = server.NoTraceback()
    try:
        raise KeyError("jean.dupont@example.org")
    except KeyError:
        info = sys.exc_info()
    rec = logging.LogRecord("uvicorn.error", logging.ERROR, __file__, 1, "Exception in %s", ("app",), info)
    assert filtre.filter(rec) is True
    assert rec.exc_info is None and rec.exc_text is None
    assert rec.getMessage() == "Exception in app (KeyError)"


def test_config_de_journal_valide():
    # dictConfig touche à l'état global de `logging` : sauvegardé puis remis, pour ne pas fausser `caplog`.
    noms = ["", "uvicorn", "uvicorn.error", "uvicorn.access", "auchan_drive"]
    avant = {n: (lg.level, lg.handlers[:], lg.propagate, lg.disabled) for n in noms for lg in [logging.getLogger(n)]}
    try:
        logging.config.dictConfig(server.LOG_CONFIG)
        assert logging.getLogger("auchan_drive").level == logging.INFO
        assert logging.getLogger("uvicorn.access").level > logging.INFO
        for nom in ("", "uvicorn"):
            handlers = logging.getLogger(nom).handlers
            assert handlers and all(any(isinstance(f, server.NoTraceback) for f in h.filters) for h in handlers)
    finally:
        for n, (level, handlers, propagate, disabled) in avant.items():
            lg = logging.getLogger(n)
            lg.setLevel(level)
            lg.handlers[:] = handlers
            lg.propagate = propagate
            lg.disabled = disabled
