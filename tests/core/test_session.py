"""Entretien de session (`SessionApi.keep_alive`) : `GET /auth/force-refresh` quand le jeton approche de sa fin."""

from __future__ import annotations

import json

import httpx
import pytest

from custom_components.auchan_drive.core.errors import ApiError, NotAuthenticated, SchemaChanged
from custom_components.auchan_drive.core.session import SessionApi
from custom_components.auchan_drive.core.transport import HttpTransport

MAINTENANT = 1_800_000_000.0


@pytest.fixture
def connecte(load_fixture) -> dict:
    return json.loads(load_fixture("user_info.json"))


def _session() -> SessionApi:
    return SessionApi(HttpTransport(), now=lambda: MAINTENANT)


def test_keep_alive_rafraichit_si_moins_de_10_min(mock_site, connecte):
    proche = {**connecte, "expiry": int(MAINTENANT) + 599}
    renouvele = {**connecte, "expiry": int(MAINTENANT) + 2100}
    mock_site.get("/auth/user-info").mock(
        side_effect=[httpx.Response(200, json=proche), httpx.Response(200, json=renouvele)]
    )
    refresh = mock_site.get("/auth/force-refresh").respond(
        200, json={}, headers={"set-cookie": "connect.sid=NOUVEAU; Path=/; HttpOnly"}
    )
    session = _session()

    assert session.keep_alive() == int(MAINTENANT) + 2100
    assert refresh.call_count == 1
    assert session.t.get_cookie("connect.sid") == "NOUVEAU"


def test_keep_alive_ne_fait_rien_sinon(mock_site, connecte):
    loin = {**connecte, "expiry": int(MAINTENANT) + 600}
    info = mock_site.get("/auth/user-info").respond(200, json=loin)

    assert _session().keep_alive() == int(MAINTENANT) + 600
    assert info.call_count == 1
    assert not any(c.request.url.path == "/auth/force-refresh" for c in mock_site.calls)


def test_keep_alive_seuil_personnalise(mock_site, connecte):
    mock_site.get("/auth/user-info").respond(200, json={**connecte, "expiry": int(MAINTENANT) + 1000})
    refresh = mock_site.get("/auth/force-refresh").respond(200, json={})

    _session().keep_alive(min_remaining=1200)

    assert refresh.call_count == 1


def test_keep_alive_session_perdue(mock_site):
    mock_site.get("/auth/user-info").respond(200, json={"authenticated": False})
    refresh = mock_site.get("/auth/force-refresh").respond(200, json={})
    session = _session()

    with pytest.raises(NotAuthenticated):
        session.keep_alive()
    assert refresh.call_count == 1  # une tentative de renouvellement avant d'abandonner
    assert session.is_authenticated() is False


def test_keep_alive_session_rattrapee_par_force_refresh(mock_site, connecte):
    mock_site.get("/auth/user-info").mock(
        side_effect=[
            httpx.Response(200, json={"authenticated": False}),
            httpx.Response(200, json={**connecte, "expiry": int(MAINTENANT) + 2100}),
        ]
    )
    mock_site.get("/auth/force-refresh").respond(200, json={})

    assert _session().keep_alive() == int(MAINTENANT) + 2100


def test_keep_alive_force_refresh_401_puis_anonyme(mock_site, connecte):
    mock_site.get("/auth/user-info").mock(
        side_effect=[
            httpx.Response(200, json={**connecte, "expiry": int(MAINTENANT) + 10}),
            httpx.Response(200, json={"authenticated": False}),
        ]
    )
    mock_site.get("/auth/force-refresh").respond(401)

    with pytest.raises(NotAuthenticated):
        _session().keep_alive()


def test_keep_alive_force_refresh_en_panne_leve_api_error(mock_site, connecte):
    mock_site.get("/auth/user-info").respond(200, json={**connecte, "expiry": int(MAINTENANT) + 10})
    mock_site.get("/auth/force-refresh").respond(502, text="panne")

    with pytest.raises(ApiError) as exc:
        _session().keep_alive()
    assert exc.value.status == 502


def test_keep_alive_expiry_illisible_leve_schema_changed(mock_site, connecte):
    mock_site.get("/auth/user-info").respond(200, json={**connecte, "expiry": "demain"})
    mock_site.get("/auth/force-refresh").respond(200, json={})

    with pytest.raises(SchemaChanged):
        _session().keep_alive()


def test_horloge_par_defaut_time_time():
    import time

    assert SessionApi(HttpTransport()).now is time.time


def test_plus_de_sso_silencieux():
    assert not hasattr(SessionApi, "refresh")
    assert not hasattr(SessionApi, "ensure")
