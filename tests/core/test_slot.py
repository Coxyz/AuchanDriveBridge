"""Prochain créneau : parsing du fragment et AccountApi.next_slot."""

import pytest

from custom_components.auchan_drive.core.account import AccountApi
from custom_components.auchan_drive.core.errors import ApiError, SchemaChanged
from custom_components.auchan_drive.core.models import NextSlot
from custom_components.auchan_drive.core.parsing.slot import parse_next_slot
from custom_components.auchan_drive.core.transport import HttpTransport

SANS_CRENEAU = '<div class="slot-selector__container"><div class="slot-selector__journey"></div></div>'


def test_fragment_reel(load_fixture):
    slot = parse_next_slot(load_fixture("slot_fragment.html"))
    assert slot == NextSlot(text="Dès Jeudi 26 novembre 17:30", starts_at="Jeudi 26 novembre 17:30")


def test_texte_sans_date_lisible():
    html = '<div class="slot-selector__container"><span class="slot-selector__status">Dès demain</span></div>'
    assert parse_next_slot(html) == NextSlot(text="Dès demain", starts_at=None)


def test_conteneur_sans_statut():
    assert parse_next_slot(SANS_CRENEAU) is None


@pytest.mark.parametrize("html", ["", "<html><body>Connexion</body></html>", '<span class="autre">Dès 17:30</span>'])
def test_fragment_inconnu_schema_change(html):
    with pytest.raises(SchemaChanged):
        parse_next_slot(html)


def test_texte_sans_pref_des_pas_de_starts_at():
    html = (
        '<div class="slot-selector__container">'
        '<span class="slot-selector__status">Aucun créneau avant 15 jours</span></div>'
    )
    assert parse_next_slot(html) == NextSlot(text="Aucun créneau avant 15 jours", starts_at=None)


def test_lecture_seule_un_seul_appel(mock_site, load_fixture):
    mock_site.get("/fragment/slot").respond(200, text=load_fixture("slot_fragment.html"))
    with HttpTransport() as transport:
        AccountApi(transport).next_slot()
    assert [(c.request.method, c.request.url.path) for c in mock_site.calls] == [("GET", "/fragment/slot")]


def test_next_slot_requete_crest(mock_site, load_fixture):
    route = mock_site.get("/fragment/slot").respond(200, text=load_fixture("slot_fragment.html"))
    with HttpTransport() as transport:
        slot = AccountApi(transport).next_slot()
    assert slot.starts_at == "Jeudi 26 novembre 17:30"
    requete = route.calls.last.request
    assert requete.url.params["displayMode"] == "JOURNEY_BUTTON"
    assert requete.headers["x-crest-renderer"] == "slot-renderer"


def test_next_slot_aucun(mock_site):
    mock_site.get("/fragment/slot").respond(200, text=SANS_CRENEAU)
    with HttpTransport() as transport:
        assert AccountApi(transport).next_slot() is None


def test_next_slot_erreur_http(mock_site):
    mock_site.get("/fragment/slot").respond(500, text="boom")
    with HttpTransport() as transport, pytest.raises(ApiError, match="HTTP 500 sur /fragment/slot"):
        AccountApi(transport).next_slot()
