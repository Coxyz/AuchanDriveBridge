import os
import stat
from pathlib import Path

import pytest

from auchan_drive import config


def test_rythme_assoupli():
    assert (config.MIN_DELAY, config.MAX_DELAY) == (0.8, 1.5)


def test_profil_dans_state_dir_par_defaut(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    profil = config.Profile("x")
    assert profil.storage_file == tmp_path / "x.storage.json"
    assert profil.meta_file == tmp_path / "x.browser.json"
    assert profil.chrome_dir == tmp_path / "x.chrome-profile"


def test_profil_avec_root():
    profil = config.Profile("x", root=Path("/ailleurs"))
    assert profil.storage_file == Path("/ailleurs/x.storage.json")
    assert profil.meta_file == Path("/ailleurs/x.browser.json")
    assert profil.chrome_dir == Path("/ailleurs/x.chrome-profile")


def test_write_private_atomique_fsync_et_date(tmp_path, monkeypatch):
    synchros = []
    vrai_fsync = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: (synchros.append(fd), vrai_fsync(fd)))
    cible = tmp_path / "prive" / "f.json"
    mtime = config.write_private(cible, "contenu")
    assert cible.read_text(encoding="utf-8") == "contenu"
    assert stat.S_IMODE(os.stat(cible).st_mode) == 0o600
    assert synchros  # données sur disque avant le rename
    assert mtime == os.stat(cible).st_mtime_ns  # date prise sur le temporaire, gardée par le rename
    assert [p.name for p in cible.parent.iterdir()] == ["f.json"]


def test_write_private_temporaire_unique_et_nettoye_si_erreur(tmp_path, monkeypatch):
    cible = tmp_path / "f.json"
    cible.write_text("ancien", encoding="utf-8")

    def casse(*a):
        raise OSError("disque plein (simulé)")

    monkeypatch.setattr(os, "replace", casse)
    with pytest.raises(OSError):
        config.write_private(cible, "nouveau")
    assert cible.read_text(encoding="utf-8") == "ancien"
    assert [p.name for p in tmp_path.iterdir()] == ["f.json"]


def test_une_seule_source_pour_le_plafond_et_le_port():
    from auchan_drive.cli.main import build_parser
    from auchan_drive.domain.limits import DEFAULT_MAX_CART_CENTS

    jeton = "j" * 32
    assert DEFAULT_MAX_CART_CENTS == 30000
    assert config.ApiSettings(tokens=(jeton,)).max_cart_cents == DEFAULT_MAX_CART_CENTS
    assert config.ApiSettings.from_env({"AUCHAN_API_TOKENS": jeton}).max_cart_cents == DEFAULT_MAX_CART_CENTS
    assert config.DEFAULT_API_PORT == 8765
    assert config.ApiSettings(tokens=(jeton,)).port == config.DEFAULT_API_PORT
    assert build_parser().parse_args(["serve"]).port == config.DEFAULT_API_PORT
