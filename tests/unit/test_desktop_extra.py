"""Outils Mac sans l'extra `desktop` : message clair au lieu d'une trace d'erreur."""

from __future__ import annotations

import importlib.util

import pytest

from auchan_drive.cli.main import main

_find_spec = importlib.util.find_spec


@pytest.mark.parametrize(
    ("commande", "absent"),
    [
        (["import-chrome"], "cryptography"),
        (["login"], "playwright"),
        (["capture"], "playwright"),
    ],
)
def test_outil_mac_sans_extra_desktop(monkeypatch, capsys, tmp_path, commande, absent):
    # Sécurité : si le garde-fou manque, aucun vrai outil (trousseau, Chrome) ne doit partir.
    def interdit(*a, **k):
        raise AssertionError("outil Mac appelé malgré l'extra absent")

    monkeypatch.setattr("auchan_drive.desktop.chrome_import.preview", interdit)
    monkeypatch.setattr("auchan_drive.desktop.chrome_import.import_session", interdit)
    monkeypatch.setattr("auchan_drive.desktop.browser.login", interdit)
    monkeypatch.setattr("auchan_drive.desktop.browser.capture", interdit)
    monkeypatch.setattr("auchan_drive.config.STATE_DIR", tmp_path)
    monkeypatch.setattr(
        importlib.util, "find_spec", lambda name, *a: None if name == absent else _find_spec(name, *a)
    )

    code = main(["--profile", "x", *commande])

    err = capsys.readouterr().err
    assert code == 1
    assert absent in err
    assert f"uv run --extra desktop auchan {commande[0]}" in err
    assert "Traceback" not in err
