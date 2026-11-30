"""Connexion par adresse collée (`core/auth.py`) : réponses calquées sur l'essai réel du 30/11/2026."""

from __future__ import annotations

import hashlib
import json
import logging
import urllib.parse

import pytest

from custom_components.auchan_drive.core.auth import (
    LoginError,
    LoginStart,
    account_fingerprint,
    finish_login,
    start_login,
)
from custom_components.auchan_drive.core.errors import AuchanError, SchemaChanged
from custom_components.auchan_drive.core.transport import HttpTransport

STATE = "51f1b741-0c3e-4f6a-9d2b-7e8a1c4b5d60"
SESSION_STATE = "8b0c2d4e-1f3a-4b5c-9d6e-7f8a9b0c1d2e"
CODE = "code-opaque-FAUX.0123456789abcdef"
KEYCLOAK = "https://compte.auchan.fr/auth/realms/auchan.fr/protocol/openid-connect/auth"
AUTHORIZE = (
    KEYCLOAK
    + "?"
    + urllib.parse.urlencode(
        {
            "client_id": "lark-crest",
            "state": STATE,
            "redirect_uri": "https://www.auchan.fr/auth/login/2F?auth_callback=1",
            "scope": "openid",
            "response_type": "code",
        }
    )
)
START = LoginStart(authorize_url=AUTHORIZE + "&response_mode=fragment", state=STATE)
PASTED = f"https://www.auchan.fr/#state={STATE}&session_state={SESSION_STATE}&code={CODE}"


@pytest.fixture
def transport():
    t = HttpTransport()
    yield t
    t.close()


@pytest.fixture
def connecte(load_fixture) -> dict:
    return json.loads(load_fixture("user_info.json"))


def _callback(mock_site, status: int = 302, location: str = "/auth/login/2F"):
    return mock_site.get("/auth/login/2F", params={"auth_callback": "1"}).respond(
        status, headers={"location": location}
    )


# ---------- début de connexion ----------


def test_start_login_ajoute_response_mode_fragment(mock_site, transport):
    route = mock_site.get("/auth/login/2F").respond(302, headers={"location": AUTHORIZE})

    debut = start_login(transport)

    assert debut.authorize_url == AUTHORIZE + "&response_mode=fragment"
    assert debut.authorize_url.endswith("&response_mode=fragment")
    assert debut.state == STATE
    assert "redirect_uri=https%3A%2F%2Fwww.auchan.fr%2Fauth%2Flogin%2F2F%3Fauth_callback%3D1" in debut.authorize_url
    assert route.call_count == 1  # la redirection n'est pas suivie


def test_start_login_autre_statut_leve_schema_changed(mock_site, transport):
    mock_site.get("/auth/login/2F").respond(200, text="<html></html>")
    with pytest.raises(SchemaChanged):
        start_login(transport)


def test_start_login_sans_state_leve_schema_changed(mock_site, transport):
    mock_site.get("/auth/login/2F").respond(302, headers={"location": KEYCLOAK + "?client_id=lark-crest"})
    with pytest.raises(SchemaChanged):
        start_login(transport)


def test_login_start_gelee():
    with pytest.raises(AttributeError):
        START.state = "autre"  # type: ignore[misc]


# ---------- fin de connexion ----------


def test_finish_login_par_fragment(mock_site, transport, connecte):
    callback = _callback(mock_site)
    mock_site.get("/auth/user-info").respond(200, json=connecte)

    info = finish_login(transport, START, PASTED)

    assert info == connecte
    params = dict(callback.calls.last.request.url.params)
    assert params == {"auth_callback": "1", "state": STATE, "session_state": SESSION_STATE, "code": CODE}


def test_finish_login_code_en_requete_accepte(mock_site, transport, connecte):
    callback = _callback(mock_site)
    mock_site.get("/auth/user-info").respond(200, json=connecte)
    colle = f"  https://www.auchan.fr/auth/login/2F?auth_callback=1&state={STATE}&session_state={SESSION_STATE}&code={CODE}\n"

    assert finish_login(transport, START, colle)["authenticated"] is True
    assert dict(callback.calls.last.request.url.params)["code"] == CODE


def test_finish_login_lien_different(mock_site, transport):
    colle = PASTED.replace(STATE, "00000000-0000-4000-8000-000000000000")
    with pytest.raises(LoginError) as exc:
        finish_login(transport, START, colle)
    assert exc.value.reason == "lien_different"
    assert mock_site.calls.call_count == 0


def test_finish_login_code_expire(mock_site, transport):
    _callback(mock_site, 307, "/auth/login/2F?accessDenied=1")
    with pytest.raises(LoginError) as exc:
        finish_login(transport, START, PASTED)
    assert exc.value.reason == "code_expire"


@pytest.mark.parametrize(
    "colle",
    [
        "https://www.google.com/",
        "pas une url",
        "",
        "https://www.auchan.fr/",
        f"https://www.auchan.fr/#state={STATE}&session_state={SESSION_STATE}",  # sans code
        f"http://www.auchan.fr.example.com/#state={STATE}&code={CODE}",
        f"https://compte.auchan.fr/#state={STATE}&code={CODE}",
    ],
)
def test_finish_login_adresse_invalide(mock_site, transport, colle):
    with pytest.raises(LoginError) as exc:
        finish_login(transport, START, colle)
    assert exc.value.reason == "adresse_invalide"
    assert mock_site.calls.call_count == 0


def test_finish_login_refuse(mock_site, transport):
    _callback(mock_site)
    mock_site.get("/auth/user-info").respond(200, json={"authenticated": False})
    with pytest.raises(LoginError) as exc:
        finish_login(transport, START, PASTED)
    assert exc.value.reason == "refuse"


@pytest.mark.parametrize(
    ("callback", "user_info", "colle"),
    [
        ((307, "/auth/login/2F?accessDenied=1"), None, PASTED),  # code expiré
        ((500, ""), None, PASTED),  # panne du site
        ((302, "/auth/login/2F"), False, PASTED),  # refusé, avec des valeurs perso dans user-info
        (None, None, PASTED.replace(STATE, "autre-state-0123456789")),  # lien différent
    ],
)
def test_finish_login_rien_de_secret_dans_les_messages_ni_les_journaux(
    mock_site, transport, connecte, caplog, callback, user_info, colle
):
    """Ni le code, ni le state, ni une valeur de user-info dans un message d'erreur ou un journal du cœur."""
    caplog.set_level(logging.DEBUG, logger="custom_components.auchan_drive")
    if callback is not None:
        _callback(mock_site, *callback)
    if user_info is not None:
        mock_site.get("/auth/user-info").respond(200, json={**connecte, "authenticated": user_info})

    with pytest.raises(AuchanError) as exc:
        finish_login(transport, START, colle)

    texte = "\n".join([str(exc.value), *(r.getMessage() for r in caplog.records)])
    secrets = [CODE, STATE, SESSION_STATE, "autre-state-0123456789"]
    secrets += [str(v) for k, v in connecte.items() if k != "authenticated"]
    for secret in secrets:
        assert secret not in texte


def test_finish_login_transmet_iss(mock_site, transport, connecte):
    """Keycloak ajoute `iss` au retour (RFC 9207) : on le rejoue tel quel au site."""
    callback = _callback(mock_site)
    mock_site.get("/auth/user-info").respond(200, json=connecte)
    iss = "https://compte.auchan.fr/auth/realms/auchan.fr"

    finish_login(transport, START, PASTED + "&iss=" + urllib.parse.quote(iss, safe=""))

    assert dict(callback.calls.last.request.url.params)["iss"] == iss


def test_finish_login_sans_iss_ne_l_envoie_pas(mock_site, transport, connecte):
    callback = _callback(mock_site)
    mock_site.get("/auth/user-info").respond(200, json=connecte)

    finish_login(transport, START, PASTED)

    assert "iss" not in dict(callback.calls.last.request.url.params)


@pytest.mark.parametrize(
    "colle",
    [
        f'"{PASTED}"',
        f"'{PASTED}'",
        f"<{PASTED}>",
        f'  "<{PASTED}>" ',
        f"\t{PASTED}\n",
    ],
)
def test_finish_login_adresse_entouree_acceptee(mock_site, transport, connecte, colle):
    callback = _callback(mock_site)
    mock_site.get("/auth/user-info").respond(200, json=connecte)

    assert finish_login(transport, START, colle)["authenticated"] is True
    assert dict(callback.calls.last.request.url.params)["code"] == CODE


@pytest.mark.parametrize(
    "colle",
    [
        f"https://www.auchan.fr/#error=access_denied&state={STATE}",
        f"https://www.auchan.fr/#error=login_required&error_description=x&state={STATE}&session_state={SESSION_STATE}",
        f"https://www.auchan.fr/auth/login/2F?auth_callback=1&error=access_denied&state={STATE}",
    ],
)
def test_finish_login_erreur_keycloak_refuse(mock_site, transport, colle):
    with pytest.raises(LoginError) as exc:
        finish_login(transport, START, colle)
    assert exc.value.reason == "refuse"
    assert mock_site.calls.call_count == 0


def test_login_error_raison_et_message_fixes():
    err = LoginError("code_expire")
    assert isinstance(err, AuchanError)
    assert err.reason == "code_expire"
    assert str(err)


# ---------- empreinte du compte ----------


def test_empreinte_compte():
    assert account_fingerprint({"rcw_id": "123"}) == hashlib.sha256(b"123").hexdigest()[:16]


def test_empreinte_compte_sans_rcw_id():
    with pytest.raises(SchemaChanged):
        account_fingerprint({"authenticated": True})
