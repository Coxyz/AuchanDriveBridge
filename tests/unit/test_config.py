from pathlib import Path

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
