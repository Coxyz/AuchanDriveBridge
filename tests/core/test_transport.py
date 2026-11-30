"""`HttpTransport` : cookies en mémoire (aucun fichier), User-Agent, erreurs réseau."""

from __future__ import annotations

import importlib.util
import logging
import sys
import threading
import time

import httpx
import pytest

from custom_components.auchan_drive.core.errors import AuchanError, NetworkError
from custom_components.auchan_drive.core.transport import DEFAULT_UA, HttpTransport, Pacer

COOKIES = [
    {"name": "connect.sid", "value": "v", "domain": "www.auchan.fr", "path": "/", "expires": None, "secure": False}
]


def test_cookies_en_memoire_aller_retour(mock_site):
    t = HttpTransport(cookies=[dict(c) for c in COOKIES])
    assert t.get_cookie("connect.sid") == "v"
    assert t.export_cookies() == COOKIES

    mock_site.get("/auth/user-info").respond(200, json={}, headers={"Set-Cookie": "connect.sid=w; Path=/"})
    t.request("GET", "/auth/user-info")
    assert t.get_cookie("connect.sid") == "w"
    assert t.export_cookies() == [{**COOKIES[0], "value": "w"}]
    t.close()


def test_cookie_envoye_au_site(mock_site):
    route = mock_site.get("/cart").respond(200, json={})
    t = HttpTransport(cookies=COOKIES)
    t.request("GET", "/cart")
    assert route.calls.last.request.headers["cookie"] == "connect.sid=v"
    t.close()


def test_cookies_au_format_playwright_acceptes():
    """Champs en plus (`httpOnly`, `secure`, `sameSite`) et `expires: -1` (cookie de session) acceptés."""
    t = HttpTransport(
        cookies=[
            {
                "name": "a",
                "value": "1",
                "domain": ".auchan.fr",
                "path": "/",
                "expires": -1,
                "httpOnly": True,
                "secure": True,
                "sameSite": "Lax",
            },
            {"name": "b", "value": "2", "domain": ".auchan.fr", "path": "/", "expires": 4102444800.0},
        ]
    )
    assert sorted((c["name"], c["expires"]) for c in t.export_cookies()) == [("a", None), ("b", 4102444800)]
    t.close()


def test_export_garde_secure_et_accepte_les_entrees_sans_secure():
    t = HttpTransport(
        cookies=[
            {"name": "a", "value": "1", "domain": "www.auchan.fr", "path": "/", "expires": None, "secure": True},
            {"name": "b", "value": "2", "domain": "www.auchan.fr", "path": "/", "expires": None},  # ancien format
        ]
    )
    assert {c["name"]: c["secure"] for c in t.export_cookies()} == {"a": True, "b": False}
    t.close()


def test_export_ecarte_les_cookies_expires():
    t = HttpTransport(
        cookies=[
            {"name": "perime", "value": "1", "domain": "www.auchan.fr", "path": "/", "expires": time.time() - 60},
            {"name": "valide", "value": "2", "domain": "www.auchan.fr", "path": "/", "expires": time.time() + 3600},
        ]
    )
    assert [c["name"] for c in t.export_cookies()] == ["valide"]
    t.close()


def test_une_seule_requete_a_la_fois_entre_threads(mock_site):
    """Plusieurs threads sur un même transport : les envois ne se chevauchent jamais (verrou rythme + envoi)."""
    en_cours = 0
    maximum = 0
    garde = threading.Lock()

    def lent(request):
        nonlocal en_cours, maximum
        with garde:
            en_cours += 1
            maximum = max(maximum, en_cours)
        time.sleep(0.05)
        with garde:
            en_cours -= 1
        return httpx.Response(200, json={})

    mock_site.get("/cart").mock(side_effect=lent)
    t = HttpTransport()
    fils = [threading.Thread(target=t.request, args=("GET", "/cart")) for _ in range(4)]
    for f in fils:
        f.start()
    for f in fils:
        f.join()

    assert mock_site.calls.call_count == 4
    assert not hasattr(t, "request_count")  # compteur réservé aux tests : retiré, respx compte les appels
    assert maximum == 1
    t.close()


def test_sans_cookies():
    t = HttpTransport()
    assert t.export_cookies() == []
    assert t.get_cookie("connect.sid") is None
    t.close()


def test_user_agent(mock_site):
    route = mock_site.get("/cart").respond(200, json={})
    with HttpTransport() as t:
        t.request("GET", "/cart")
    assert route.calls.last.request.headers["user-agent"] == DEFAULT_UA

    with HttpTransport(user_agent="Mozilla/5.0 (test)") as t:
        t.request("GET", "/cart")
    assert route.calls.last.request.headers["user-agent"] == "Mozilla/5.0 (test)"


def test_erreur_reseau_devient_network_error(mock_site):
    mock_site.get("/cart").mock(side_effect=httpx.ConnectError("injoignable"))
    t = HttpTransport()
    with pytest.raises(NetworkError) as exc:
        t.request("GET", "/cart")
    assert isinstance(exc.value, AuchanError)
    assert isinstance(exc.value.__cause__, httpx.TransportError)
    t.close()


# ---------- filtre du journal de httpx ----------


def _filtres_auchan() -> list[logging.Filter]:
    return [f for f in logging.getLogger("httpx").filters if type(f).__name__ == "_HideAuchanQuery"]


def _ligne_httpx(url: str) -> str:
    record = logging.LogRecord("httpx", logging.INFO, __file__, 1, "HTTP Request: %s %s", ("GET", httpx.URL(url)), None)
    for f in _filtres_auchan():
        f.filter(record)
    return record.getMessage()


def test_filtre_httpx_retire_la_requete_auchan():
    ligne = _ligne_httpx("https://www.auchan.fr/auth/login/2F?auth_callback=1&code=secret&state=s")
    assert ligne == "HTTP Request: GET https://www.auchan.fr/auth/login/2F"


def test_filtre_httpx_laisse_les_autres_sites_intacts():
    url = "https://example.com/chemin?a=1&b=2"
    assert _ligne_httpx(url) == f"HTTP Request: GET {url}"


def test_filtre_httpx_installe_une_seule_fois(monkeypatch):
    """Recharger le module (rechargement de l'intégration) ne double pas le filtre : test par nom de classe."""
    assert len(_filtres_auchan()) == 1
    nom = "custom_components.auchan_drive.core._transport_recharge"
    spec = importlib.util.spec_from_file_location(nom, sys.modules[HttpTransport.__module__].__file__)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, nom, module)
    spec.loader.exec_module(module)

    assert len(_filtres_auchan()) == 1


def test_pacer_transmis_au_nouveau_transport():
    """Un nouveau transport peut reprendre le rythme de l'ancien : pas de requête collée à la précédente."""
    ancien = HttpTransport()
    nouveau = HttpTransport(pacer=ancien.pacer)
    assert nouveau.pacer is ancien.pacer
    assert isinstance(HttpTransport().pacer, Pacer)
    ancien.close()
    nouveau.close()
