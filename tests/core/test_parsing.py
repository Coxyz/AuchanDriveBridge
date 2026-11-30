"""Tests du parsing de la fidélité sur les fixtures anonymisées (avec et sans carte)."""

import json
from dataclasses import fields

import pytest

from custom_components.auchan_drive.core.errors import SchemaChanged
from custom_components.auchan_drive.core.models import Loyalty, Money
from custom_components.auchan_drive.core.parsing import parse_cart, parse_loyalty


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


def test_parse_cart_lit_l_image_et_laisse_le_conditionnement_vide(load_fixture):
    lignes = parse_cart(json.loads(load_fixture("cart.json"))).lines
    assert lignes[0].image == "https://cdn.auchan.fr/media/S010000000413VVPRIMARY_0x0/B2CD/"
    assert all(ligne.image and ligne.image.startswith("https://cdn.auchan.fr/media/") for ligne in lignes)
    assert all(ligne.packaging is None for ligne in lignes)  # absent du JSON du panier


def test_parse_cart_ligne_sans_image(load_fixture):
    data = json.loads(load_fixture("cart.json"))
    data["cart"]["items"][0]["product"]["images"] = []
    del data["cart"]["items"][1]["product"]["images"]
    assert [ligne.image for ligne in parse_cart(data).lines] == [None, None]
