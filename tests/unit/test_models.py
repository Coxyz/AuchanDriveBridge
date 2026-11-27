"""Tests de caractérisation de `auchan_drive.domain.models` (panier, drive, montants)."""

import json
from copy import deepcopy

import pytest

from auchan_drive.auchan.parsing import parse_cart, parse_store
from auchan_drive.domain.errors import SchemaChanged
from auchan_drive.domain.models import Money

LAIT_ID = "fe940762-4d98-46f6-b193-b7e7dd6ba000"
UHT_ID = "2195be55-0125-4266-9da4-360388afa760"


@pytest.fixture
def cart_data(load_fixture):
    return json.loads(load_fixture("cart.json"))


def test_parse_cart_entete_et_total(cart_data):
    cart = parse_cart(cart_data)
    assert cart.cart_id == "00000000-0000-4000-8000-000000000001"
    assert cart.version == 20
    assert cart.total == Money(1330, "EUR")
    assert cart.revised == []
    assert len(cart.lines) == 2


def test_parse_cart_lignes(cart_data):
    premiere, seconde = parse_cart(cart_data).lines
    assert premiere.line_id == "87290e7e-aa53-4ac8-b7c5-38bfd145c29a"
    assert premiere.product_id == LAIT_ID
    assert premiere.offer_id == "03de7d5c-e479-5b05-8e60-2f4035b2636a"
    assert premiere.name == "Vita'Vie Lait 12 vitamines"
    assert premiere.brand == "LACTEL"
    assert premiere.ean == "3428271240029"
    assert (premiere.desired, premiere.actual, premiere.max_qty) == (1, 1, 26)
    assert premiere.unit_price == Money(681, "EUR")
    assert premiere.total == Money(571, "EUR")  # inférieur au prix unitaire : promotion
    assert seconde.product_id == UHT_ID
    assert seconde.name == "Lait demi-écrémé UHT"
    assert seconde.ean == "3252210490110"
    assert seconde.max_qty == 8
    assert seconde.total == Money(759, "EUR")


def test_cart_line_for(cart_data):
    cart = parse_cart(cart_data)
    assert cart.line_for(UHT_ID).line_id == "9684ccb4-a557-420b-bb93-2df1a51b9b46"
    assert cart.line_for("inconnu") is None


def test_parse_cart_vide(load_fixture):
    cart = parse_cart(json.loads(load_fixture("cart_empty.json")))
    assert cart.cart_id == "00000000-0000-4000-8000-000000000001"
    assert cart.version == 22
    assert cart.lines == []
    assert cart.total == Money(0, "EUR")
    assert cart.line_for(LAIT_ID) is None


def test_parse_cart_sans_cart_leve_schema_changed():
    with pytest.raises(SchemaChanged, match="cart"):
        parse_cart({})


def test_parse_cart_sans_id_leve_schema_changed(cart_data):
    del cart_data["cart"]["id"]
    with pytest.raises(SchemaChanged, match="champ manquant : id"):
        parse_cart(cart_data)


@pytest.mark.parametrize("champ", ["id", "productId", "offerId", "desiredQuantity", "offering"])
def test_parse_cart_ligne_sans_champ_obligatoire(cart_data, champ):
    data = deepcopy(cart_data)
    del data["cart"]["items"][0][champ]
    with pytest.raises(SchemaChanged, match=champ):
        parse_cart(data)


def test_parse_store(load_fixture):
    store = parse_store(json.loads(load_fixture("journey.json")))
    assert store.seller_id == "e1a0de16-2bb7-4e30-b1df-934257217798"
    assert store.store_reference == "929"
    assert store.name == "Auchan Drive Exemple"
    assert store.channels == ["PICK_UP"]
    assert store.address == "1 rue de l'Exemple 75000 VILLE-EXEMPLE"


def test_parse_store_sans_contexte_courses():
    assert parse_store({}) is None


def test_money_parse():
    assert Money.parse({"amount": 5}) == Money(5, "EUR")
    assert Money.parse({"amount": 5, "currency": "USD"}) == Money(5, "USD")
    assert Money.parse({"amount": "5"}) is None
    assert Money.parse(None) is None


def test_money_str():
    assert str(Money(1234)) == "12,34 €"
    assert str(Money(5, "USD")) == "0,05 USD"


def test_cart_quantity_of_prend_le_max_de_desired_et_actual():
    from auchan_drive.domain.models import Cart, CartLine, Money

    def ligne(pid, desired, actual):
        return CartLine(f"l-{pid}", pid, f"o-{pid}", pid, None, None, desired, actual, None, Money(100), Money(100))

    cart = Cart("c", 1, [ligne("p1", 3, 2), ligne("p2", 1, 4)], Money(0))
    assert cart.quantity_of("p1") == 3
    assert cart.quantity_of("p2") == 4
    assert cart.quantity_of("absent") == 0
    assert cart.quantity_of(None) == 0
