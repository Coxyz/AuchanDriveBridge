"""Rythme humain : délai aléatoire entre deux requêtes (0,8 à 1,5 s), horloge et sommeil simulés."""

from __future__ import annotations

import threading
import time

import httpx
import pytest

from custom_components.auchan_drive.core import transport as transport_mod
from custom_components.auchan_drive.core.transport import BASE_URL, HttpTransport, Pacer

pytestmark = pytest.mark.rythme_reel  # la vraie `Pacer.wait`, pas celle neutralisée par conftest


class Horloge:
    """`time.monotonic` et `time.sleep` simulés : dormir avance l'horloge, sans attendre."""

    def __init__(self, depart: float = 1000.0):
        self.maintenant = depart
        self.sommeils: list[float] = []

    def monotonic(self) -> float:
        return self.maintenant

    def sleep(self, duree: float) -> None:
        self.sommeils.append(duree)
        self.maintenant += duree


@pytest.fixture
def horloge(monkeypatch) -> Horloge:
    h = Horloge()
    monkeypatch.setattr(transport_mod.time, "monotonic", h.monotonic)
    monkeypatch.setattr(transport_mod.time, "sleep", h.sleep)
    return h


def test_delais_par_defaut():
    assert (transport_mod.MIN_DELAY, transport_mod.MAX_DELAY) == (0.8, 1.5)
    pacer = Pacer()
    assert (pacer.min_delay, pacer.max_delay) == (0.8, 1.5)


def test_ecart_entre_deux_requetes_entre_0_8_et_1_5_s(horloge):
    pacer = Pacer()
    with pacer.turn():  # première requête : rien à attendre
        debuts = [horloge.maintenant]
    for _ in range(50):
        with pacer.turn():
            debuts.append(horloge.maintenant)
    ecarts = [b - a for a, b in zip(debuts, debuts[1:], strict=False)]
    assert all(0.8 <= e <= 1.5 for e in ecarts), ecarts
    assert len(set(ecarts)) > 1  # aléatoire, pas un délai fixe


def test_pas_d_attente_si_la_derniere_requete_est_ancienne(horloge):
    pacer = Pacer()
    with pacer.turn():
        pass
    horloge.maintenant += 10  # l'utilisateur a laissé passer du temps
    with pacer.turn():
        pass
    assert horloge.sommeils == []


def test_request_attend_avant_chaque_envoi(mock_site, monkeypatch):
    mock_site.get("/cart").respond(200, json={})
    t = HttpTransport()
    ordre: list[str] = []
    monkeypatch.setattr(t.pacer, "wait", lambda *a, **k: ordre.append("attente"))
    envoi = t.client.request

    def espion(*args, **kwargs):
        ordre.append("envoi")
        return envoi(*args, **kwargs)

    monkeypatch.setattr(t.client, "request", espion)
    for _ in range(3):
        t.request("GET", "/cart")
    assert ordre == ["attente", "envoi"] * 3
    t.close()


def test_delai_mesure_depuis_la_fin_de_la_reponse(mock_site, horloge):
    """Une réponse lente (5 s) ne compte pas dans le délai : il se mesure de la fin d'une réponse au début suivant."""
    debuts: list[float] = []

    def lente(request):
        debuts.append(horloge.maintenant)
        horloge.maintenant += 5.0
        return httpx.Response(200, json={})

    mock_site.get("/cart").mock(side_effect=lente)
    t = HttpTransport()
    for _ in range(3):
        t.request("GET", "/cart")
    fins = [d + 5.0 for d in debuts]
    ecarts = [debut - fin for fin, debut in zip(fins, debuts[1:], strict=False)]
    assert all(0.8 <= e <= 1.5 for e in ecarts), ecarts
    t.close()


def test_redirections_suivies_une_par_une_et_espacees(mock_site, horloge):
    """Chaque étape d'une redirection suivie est une requête : elle attend son tour comme les autres."""
    debuts: list[tuple[str, float]] = []

    def note(reponse):
        def f(request):
            debuts.append((request.url.path, horloge.maintenant))
            return reponse

        return f

    mock_site.get("/a").mock(side_effect=note(httpx.Response(302, headers={"Location": BASE_URL + "/b"})))
    mock_site.get("/b").mock(side_effect=note(httpx.Response(301, headers={"Location": "/c"})))
    mock_site.get("/c").mock(side_effect=note(httpx.Response(200, text="<html></html>")))
    t = HttpTransport()

    resp = t.request("GET", "/a", accept_json=False, follow_redirects=True)

    assert resp.status == 200
    assert resp.url == BASE_URL + "/c"
    assert [p for p, _ in debuts] == ["/a", "/b", "/c"]
    ecarts = [b - a for (_, a), (_, b) in zip(debuts, debuts[1:], strict=False)]
    assert all(0.8 <= e <= 1.5 for e in ecarts), ecarts
    t.close()


def test_redirection_non_suivie_par_defaut(mock_site):
    mock_site.get("/a").respond(302, headers={"Location": BASE_URL + "/b"})
    t = HttpTransport()

    resp = t.request("GET", "/a")

    assert resp.status == 302
    t.close()


def test_pacer_partage_jamais_deux_requetes_en_meme_temps(mock_site):
    """Deux transports qui partagent un `Pacer` (entrée et flux de ré-auth) n'envoient jamais en même temps."""
    garde = threading.Lock()
    etat = {"en_vol": 0, "max": 0}

    def lente(request):
        with garde:
            etat["en_vol"] += 1
            etat["max"] = max(etat["max"], etat["en_vol"])
        time.sleep(0.02)
        with garde:
            etat["en_vol"] -= 1
        return httpx.Response(200, json={})

    mock_site.get("/cart").mock(side_effect=lente)
    pacer = Pacer(0.0, 0.0)
    transports = [HttpTransport(pacer=pacer), HttpTransport(pacer=pacer)]
    fils = [threading.Thread(target=lambda t=t: [t.request("GET", "/cart") for _ in range(3)]) for t in transports]
    for f in fils:
        f.start()
    for f in fils:
        f.join()

    assert etat["max"] == 1
    for t in transports:
        t.close()
