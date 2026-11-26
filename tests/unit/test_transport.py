"""`HttpTransport` : cookies partagés avec un autre processus (CLI `import-chrome`, `login`, `refresh`)."""

from __future__ import annotations

import json
import logging
import os
import stat

import httpx
import pytest

from auchan_drive import config
from auchan_drive.auchan.transport import HttpTransport
from auchan_drive.domain.errors import AuchanError, NetworkError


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
