"""Tests du parsing de la fidélité sur les fixtures anonymisées (avec et sans carte)."""

from dataclasses import fields

import pytest

from custom_components.auchan_drive.core.errors import SchemaChanged
from custom_components.auchan_drive.core.models import Loyalty, Money
from custom_components.auchan_drive.core.parsing import parse_loyalty


def test_parse_loyalty_sans_carte(load_fixture):
    # Le compte dev n'a pas de carte : état « sans carte » (balance None), avec ou sans la page.
    infos = load_fixture("loyalty_infos.html")
    for loy in (parse_loyalty(infos), parse_loyalty(infos, load_fixture("loyalty_page.html"))):
        assert loy.balance is None
        assert loy.balance_date is None
        assert loy.vouchers_to_activate is None
        assert loy.challenges_balance is None


def test_parse_loyalty_carte_sans_montant_leve_schema_changed():
    # Une carte est affichée mais le montant manque : on ne va pas chercher un « x,xx € » ailleurs.
    infos = '<div class="t-myLoyalty"><p>Carte N° 1234567890123</p><p>Bon de 12,50 €</p></div>'
    with pytest.raises(SchemaChanged, match="cagnotte"):
        parse_loyalty(infos)


def test_parse_loyalty_montant_illisible_leve_schema_changed():
    infos = '<div class="t-myLoyalty"><p class="t-myLoyalty__amount">bientôt</p></div>'
    with pytest.raises(SchemaChanged, match="cagnotte"):
        parse_loyalty(infos)


def test_parse_loyalty_fragment_inconnu_leve_schema_changed():
    with pytest.raises(SchemaChanged, match="fidélité"):
        parse_loyalty("<div>" + "x" * 600 + "</div>")


def test_parse_loyalty_avec_carte(load_fixture):
    # Fixtures synthétiques (le compte dev n'a pas de carte).
    loy = parse_loyalty(load_fixture("loyalty_infos_carte.html"))
    assert loy.balance == Money(1250, "EUR")
    assert loy.balance_date == "21/11/2026"
    # Le numéro de carte n'est ni lu ni gardé, pas même masqué.
    assert "card_number_masked" not in {f.name for f in fields(Loyalty)}
    assert "0123" not in repr(loy)
    assert loy.expires is None
    assert loy.vouchers_to_activate is None
    assert loy.challenges_balance is None


def test_parse_loyalty_avec_page(load_fixture):
    loy = parse_loyalty(load_fixture("loyalty_infos_carte.html"), load_fixture("loyalty_page_carte.html"))
    assert loy.balance == Money(1250, "EUR")
    assert loy.expires == "31/01/28"  # le script (Jusqu'au 01/01/99) est ignoré
    assert loy.vouchers_to_activate == 3
    assert loy.vouchers_savings == Money(420, "EUR")
    assert loy.challenges_balance == Money(150, "EUR")
    assert loy.challenges_progress == "2 / 10"
    assert loy.challenges_until == "15/12/2026"


def test_parse_loyalty_infos_courtes_sans_montant():
    loy = parse_loyalty("<div>Pas de carte</div>")
    assert loy.balance is None
