"""Prochain créneau : parsing du fragment, AccountApi.next_slot et commande `auchan slots`."""

import pytest

from auchan_drive import config
from auchan_drive.auchan.account import AccountApi
from auchan_drive.auchan.parsing.slot import parse_next_slot
from auchan_drive.auchan.transport import make_transport
from auchan_drive.cli.main import main
from auchan_drive.domain.models import NextSlot

SANS_CRENEAU = '<div class="slot-selector__container"><div class="slot-selector__journey"></div></div>'


def test_fragment_reel(load_fixture):
    slot = parse_next_slot(load_fixture("slot_fragment.html"))
    assert slot == NextSlot(text="Dès Jeudi 26 novembre 17:30", starts_at="Jeudi 26 novembre 17:30")


def test_texte_sans_date_lisible():
    html = '<span class="slot-selector__status">Dès demain</span>'
    assert parse_next_slot(html) == NextSlot(text="Dès demain", starts_at=None)


def test_fragment_sans_creneau():
    assert parse_next_slot(SANS_CRENEAU) is None
    assert parse_next_slot("") is None


@pytest.fixture
def etat_temporaire(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)


def test_next_slot_requete_crest(etat_temporaire, mock_site, load_fixture):
    route = mock_site.get("/fragment/slot").respond(200, text=load_fixture("slot_fragment.html"))
    with make_transport("http", config.Profile("x")) as transport:
        slot = AccountApi(transport).next_slot()
    assert slot.starts_at == "Jeudi 26 novembre 17:30"
    requete = route.calls.last.request
    assert requete.url.params["displayMode"] == "JOURNEY_BUTTON"
    assert requete.headers["x-crest-renderer"] == "slot-renderer"


def test_cli_slots(etat_temporaire, mock_site, load_fixture, capsys):
    mock_site.get("/fragment/slot").respond(200, text=load_fixture("slot_fragment.html"))
    assert main(["--profile", "x", "slots"]) == 0
    assert capsys.readouterr().out == "Prochain créneau : Dès Jeudi 26 novembre 17:30\n"


def test_cli_slots_aucun(etat_temporaire, mock_site, capsys):
    mock_site.get("/fragment/slot").respond(200, text=SANS_CRENEAU)
    assert main(["--profile", "x", "slots"]) == 0
    assert capsys.readouterr().out == "Aucun créneau annoncé\n"


def test_cli_slots_erreur_http(etat_temporaire, mock_site, capsys):
    mock_site.get("/fragment/slot").respond(500, text="boom")
    assert main(["--profile", "x", "slots"]) == 1
    assert "HTTP 500 sur /fragment/slot" in capsys.readouterr().err
