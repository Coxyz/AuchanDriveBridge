"""Rythme humain : délai aléatoire entre deux requêtes (0,8 à 1,5 s), horloge et sommeil simulés."""

from __future__ import annotations

import pytest

from auchan_drive import config
from auchan_drive.auchan import transport as transport_mod
from auchan_drive.auchan.transport import HttpTransport, Pacer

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
    assert (config.MIN_DELAY, config.MAX_DELAY) == (0.8, 1.5)
    pacer = Pacer()
    assert (pacer.min_delay, pacer.max_delay) == (0.8, 1.5)


def test_ecart_entre_deux_requetes_entre_0_8_et_1_5_s(horloge):
    pacer = Pacer()
    pacer.wait()  # première requête : rien à attendre
    debuts = [horloge.maintenant]
    for _ in range(50):
        pacer.wait()
        debuts.append(horloge.maintenant)
    ecarts = [b - a for a, b in zip(debuts, debuts[1:], strict=False)]
    assert all(0.8 <= e <= 1.5 for e in ecarts), ecarts
    assert len(set(ecarts)) > 1  # aléatoire, pas un délai fixe


def test_pas_d_attente_si_la_derniere_requete_est_ancienne(horloge):
    pacer = Pacer()
    pacer.wait()
    horloge.maintenant += 10  # l'utilisateur a laissé passer du temps
    pacer.wait()
    assert horloge.sommeils == []


def test_request_attend_avant_chaque_envoi(tmp_path, mock_site, monkeypatch):
    mock_site.get("/cart").respond(200, json={})
    t = HttpTransport(config.Profile("t", root=tmp_path))
    ordre: list[str] = []
    monkeypatch.setattr(t.pacer, "wait", lambda *a, **k: ordre.append("attente"))
    envoi = t._send

    def espion(*args, **kwargs):
        ordre.append("envoi")
        return envoi(*args, **kwargs)

    monkeypatch.setattr(t, "_send", espion)
    for _ in range(3):
        t.request("GET", "/cart")
    assert ordre == ["attente", "envoi"] * 3
    t.client.close()
