"""`HttpTransport` : cookies partagés avec un autre processus (CLI `import-chrome`, `login`, `refresh`)."""

from __future__ import annotations

import json
import os
import stat

from auchan_drive import config
from auchan_drive.auchan.transport import HttpTransport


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
    assert not profile.storage_file.with_name(profile.storage_file.name + ".tmp").exists()
    # Notre propre écriture ne compte pas comme un changement venu d'ailleurs.
    assert t.reload_if_changed() is False
    t.set_cookie("connect.sid", "encore")
    t.save()
    assert _lu(profile)["connect.sid"] == "encore"
    t.client.close()
