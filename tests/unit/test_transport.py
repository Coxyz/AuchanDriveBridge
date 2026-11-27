"""`HttpTransport` : cookies partagés avec un autre processus (CLI `import-chrome`, `login`, `refresh`)."""

from __future__ import annotations

import json
import logging
import os
import stat
import subprocess
import sys
import threading
import time

import httpx
import pytest

from auchan_drive import config
from auchan_drive.auchan import transport as transport_mod
from auchan_drive.auchan.transport import HttpTransport, Pacer, Response
from auchan_drive.domain.errors import AuchanError, Interrupted, NetworkError


def _cookie(name: str, value: str) -> dict:
    return {
        "name": name,
        "value": value,
        "domain": ".auchan.fr",
        "path": "/",
        "expires": -1,
        "httpOnly": True,
        "secure": True,
        "sameSite": "Lax",
    }


def _ecrit(profile: config.Profile, cookies: dict[str, str], *, decalage: float = 0.0) -> None:
    """Écrit le fichier de cookies comme le ferait la CLI ; `decalage` avance sa date de modification."""
    etat = {"cookies": [_cookie(n, v) for n, v in cookies.items()], "origins": []}
    config.write_private(profile.storage_file, json.dumps(etat))
    if decalage:
        st = os.stat(profile.storage_file)
        os.utime(profile.storage_file, ns=(st.st_atime_ns, st.st_mtime_ns + int(decalage * 1e9)))


def _lu(profile: config.Profile) -> dict[str, str]:
    etat = json.loads(profile.storage_file.read_text(encoding="utf-8"))
    return {c["name"]: c["value"] for c in etat["cookies"]}


def test_recharge_si_fichier_plus_recent(tmp_path):
    profile = config.Profile("t", root=tmp_path)
    _ecrit(profile, {"connect.sid": "ancien"})
    t = HttpTransport(profile)
    assert t.reload_if_changed() is False  # rien n'a changé depuis le chargement

    _ecrit(profile, {"connect.sid": "nouveau", "KEYCLOAK_REMEMBER_ME": "oui"}, decalage=5)
    assert t.reload_if_changed() is True
    assert t.get_cookie("connect.sid") == "nouveau"
    assert t.get_cookie("KEYCLOAK_REMEMBER_ME") == "oui"
    assert t.reload_if_changed() is False  # déjà relu
    t.client.close()


def test_recharge_quand_le_fichier_apparait(tmp_path):
    profile = config.Profile("t", root=tmp_path)
    t = HttpTransport(profile)  # pas encore de fichier
    assert t.reload_if_changed() is False
    _ecrit(profile, {"connect.sid": "importe"})
    assert t.reload_if_changed() is True
    assert t.get_cookie("connect.sid") == "importe"
    t.client.close()


def test_recharge_retire_les_cookies_disparus(tmp_path):
    profile = config.Profile("t", root=tmp_path)
    _ecrit(profile, {"connect.sid": "a", "vieux": "x"})
    t = HttpTransport(profile)
    _ecrit(profile, {"connect.sid": "b"}, decalage=5)
    assert t.reload_if_changed() is True
    assert t.get_cookie("vieux") is None
    t.client.close()


def test_save_ne_remplace_pas_un_fichier_plus_recent(tmp_path):
    profile = config.Profile("t", root=tmp_path)
    _ecrit(profile, {"connect.sid": "ancien"})
    t = HttpTransport(profile)
    t.set_cookie("connect.sid", "modifie-en-memoire")

    _ecrit(profile, {"connect.sid": "importe-par-la-cli"}, decalage=5)
    t.save()

    assert _lu(profile) == {"connect.sid": "importe-par-la-cli"}  # fichier intact
    assert t.get_cookie("connect.sid") == "importe-par-la-cli"  # et relu en mémoire
    t.client.close()


def test_save_ecrit_si_le_fichier_n_a_pas_bouge(tmp_path):
    profile = config.Profile("t", root=tmp_path)
    _ecrit(profile, {"connect.sid": "ancien"})
    t = HttpTransport(profile)
    t.set_cookie("connect.sid", "renouvele")
    t.save()
    assert _lu(profile)["connect.sid"] == "renouvele"
    assert stat.S_IMODE(os.stat(profile.storage_file).st_mode) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == [profile.storage_file.name]  # aucun temporaire laissé
    # Notre propre écriture ne compte pas comme un changement venu d'ailleurs.
    assert t.reload_if_changed() is False
    t.set_cookie("connect.sid", "encore")
    t.save()
    assert _lu(profile)["connect.sid"] == "encore"
    t.client.close()


def test_json_illisible_au_rechargement_compte_comme_inchange(tmp_path, caplog):
    profile = config.Profile("t", root=tmp_path)
    _ecrit(profile, {"connect.sid": "bon"})
    t = HttpTransport(profile)
    profile.storage_file.write_text('{"cookies": [', encoding="utf-8")  # écriture à moitié faite
    st = os.stat(profile.storage_file)
    os.utime(profile.storage_file, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    with caplog.at_level(logging.WARNING, logger="auchan_drive.transport"):
        assert t.reload_if_changed() is False
    assert t.get_cookie("connect.sid") == "bon"  # session en mémoire intacte
    assert "illisible" in caplog.text
    assert t.reload_if_changed() is False  # pas de nouvel essai tant que le fichier ne rechange pas
    t.save()  # remplace le fichier illisible par notre copie valide, sans exception
    assert _lu(profile) == {"connect.sid": "bon"}
    _ecrit(profile, {"connect.sid": "repare"}, decalage=10)
    assert t.reload_if_changed() is True
    assert t.get_cookie("connect.sid") == "repare"
    t.client.close()


def test_erreur_reseau_devient_network_error(tmp_path, mock_site):
    mock_site.get("/cart").mock(side_effect=httpx.ConnectError("injoignable"))
    t = HttpTransport(config.Profile("t", root=tmp_path))
    with pytest.raises(NetworkError) as exc:
        t.request("GET", "/cart")
    assert isinstance(exc.value, AuchanError)
    assert isinstance(exc.value.__cause__, httpx.TransportError)
    t.client.close()


# --- verrou du profil, commun à tous les processus (serveur, CLI) ------------------------------------


def _reponse_vide(*args, **kwargs) -> Response:
    return Response(200, {}, "{}", config.BASE_URL + "/cart")


def test_fichier_de_verrou_cree_en_0600(tmp_path):
    profile = config.Profile("t", root=tmp_path)
    assert profile.lock_file == tmp_path / "t.lock"
    t = HttpTransport(profile)
    assert not profile.lock_file.exists()  # rien tant qu'aucune requête n'est partie
    t._send = _reponse_vide
    t.request("GET", "/cart")
    assert stat.S_IMODE(os.stat(profile.lock_file).st_mode) == 0o600
    t.client.close()


@pytest.mark.rythme_reel
def test_deux_transports_du_meme_profil_ne_se_chevauchent_jamais(tmp_path):
    """Deux transports (comme le serveur et la CLI) : un envoi à la fois, et l'écart minimal respecté."""
    profile = config.Profile("t", root=tmp_path)
    garde = threading.Lock()
    envois: list[tuple[float, float]] = []
    en_cours, maxi = [0], [0]

    def envoi_lent(*args, **kwargs) -> Response:
        debut = time.monotonic()
        with garde:
            en_cours[0] += 1
            maxi[0] = max(maxi[0], en_cours[0])
        time.sleep(0.01)  # durée de l'envoi simulé, pas une synchronisation
        with garde:
            en_cours[0] -= 1
            envois.append((debut, time.monotonic()))
        return _reponse_vide()

    transports = []
    for _ in range(2):
        t = HttpTransport(profile)
        t.pacer = Pacer(0.05, 0.06)
        t._send = envoi_lent
        transports.append(t)

    def boucle(t):
        for _ in range(4):
            t.request("GET", "/cart")

    threads = [threading.Thread(target=boucle, args=(t,)) for t in transports]
    for th in threads:
        th.start()
    for th in threads:
        th.join(10)
    assert maxi[0] == 1
    debuts = sorted(d for d, _ in envois)
    assert len(debuts) == 8
    assert all(b - a >= 0.05 for a, b in zip(debuts, debuts[1:], strict=False)), debuts
    for t in transports:
        t.client.close()


@pytest.mark.rythme_reel
def test_le_rythme_est_commun_aux_transports_du_profil(tmp_path, monkeypatch):
    """Un nouveau transport (nouveau processus de la CLI) attend après l'envoi d'un autre."""
    horloge = {"t": 5000.0}
    sommeils: list[float] = []

    def dort(duree):
        sommeils.append(duree)
        horloge["t"] += duree

    monkeypatch.setattr(transport_mod.time, "monotonic", lambda: horloge["t"])
    monkeypatch.setattr(transport_mod.time, "sleep", dort)
    profile = config.Profile("t", root=tmp_path)
    serveur, cli = HttpTransport(profile), HttpTransport(profile)
    serveur._send = cli._send = _reponse_vide
    serveur.request("GET", "/cart")
    assert sommeils == []
    cli.request("GET", "/cart")  # sa propre mémoire est vide : seul le fichier dit d'attendre
    assert len(sommeils) == 1 and 0.8 <= sommeils[0] <= 1.5
    serveur.client.close()
    cli.client.close()


@pytest.mark.rythme_reel
def test_heure_d_un_ancien_demarrage_ne_bloque_pas(tmp_path, monkeypatch):
    """Horloge remise à zéro (redémarrage de la machine) : l'attente ne dépasse jamais le délai tiré."""
    sommeils: list[float] = []
    monkeypatch.setattr(transport_mod.time, "monotonic", lambda: 10.0)
    monkeypatch.setattr(transport_mod.time, "sleep", sommeils.append)
    profile = config.Profile("t", root=tmp_path)
    config.write_private(profile.lock_file, "999999.0")
    t = HttpTransport(profile)
    t._send = _reponse_vide
    t.request("GET", "/cart")
    assert len(sommeils) == 1 and sommeils[0] <= 1.5
    t.client.close()


_TIENT_LE_VERROU = """
import fcntl, os, sys
fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)
fcntl.flock(fd, fcntl.LOCK_EX)
print("pris", flush=True)
sys.stdin.read()  # rendu quand le test ferme l'entrée standard
"""


def test_un_autre_processus_qui_tient_le_verrou_retient_l_envoi(tmp_path):
    profile = config.Profile("t", root=tmp_path)
    config.ensure_private_dir(tmp_path)
    autre = subprocess.Popen(
        [sys.executable, "-c", _TIENT_LE_VERROU, str(profile.lock_file)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert autre.stdout.readline().strip() == "pris"
        t = HttpTransport(profile)
        envoye = threading.Event()

        def envoi(*args, **kwargs):
            envoye.set()
            return _reponse_vide()

        t._send = envoi
        th = threading.Thread(target=t.request, args=("GET", "/cart"))
        th.start()
        assert not envoye.wait(0.3)  # l'autre processus tient le verrou : rien ne part
        autre.stdin.close()
        assert envoye.wait(5)
        th.join(5)
        t.client.close()
    finally:
        autre.kill()
        autre.wait()


# --- arrêt du service : plus aucun envoi --------------------------------------------------------------


def test_interrupt_empeche_tout_envoi(tmp_path):
    t = HttpTransport(config.Profile("t", root=tmp_path))
    envois = []
    t._send = lambda *a, **k: envois.append(1) or _reponse_vide()
    t.interrupt()
    with pytest.raises(Interrupted) as exc:
        t.request("GET", "/cart")
    assert isinstance(exc.value, AuchanError)
    assert envois == []
    t.client.close()


def test_interrupt_pendant_l_attente_du_rythme(tmp_path, monkeypatch):
    """Arrêt demandé pendant l'attente du rythme : vérifié juste avant l'envoi."""
    t = HttpTransport(config.Profile("t", root=tmp_path))
    envois = []
    t._send = lambda *a, **k: envois.append(1) or _reponse_vide()
    monkeypatch.setattr(t.pacer, "wait", lambda *a, **k: t.interrupt())
    with pytest.raises(Interrupted):
        t.request("GET", "/cart")
    assert envois == []
    t.client.close()
