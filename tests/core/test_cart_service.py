"""Tests de `cart_service.set_quantity` sur un faux client Auchan en mémoire."""

from __future__ import annotations

from dataclasses import replace

import pytest

from custom_components.auchan_drive.core.cart_service import set_quantity
from custom_components.auchan_drive.core.errors import AuchanError, CartChanged, LimitExceeded
from custom_components.auchan_drive.core.models import CartLine, Money
from tests.fakes import FakeAuchanClient, FakeCartApi


def line(product_id: str, qty: int) -> CartLine:
    return CartLine(
        line_id=f"ligne-{product_id}",
        product_id=product_id,
        offer_id=f"o-{product_id}",
        name=product_id,
        brand=None,
        ean=None,
        desired=qty,
        actual=qty,
        max_qty=None,
        unit_price=Money(100),
        total=Money(100 * qty),
    )


def test_set_quantity_zero_retire_la_ligne():
    cart = FakeCartApi([line("a", 2)])

    result = set_quantity(FakeAuchanClient(cart), "a", "o-a", 0)

    ((item,),) = cart.update_calls
    assert (item.product_id, item.quantity, item.line_id) == ("a", 0, "ligne-a")
    assert result.line is None
    assert not hasattr(result, "ok")  # code mort retiré : la liste relit le panier, elle n'utilise pas `ok`


def test_set_quantity_modifie_une_ligne_existante_avec_son_id():
    cart = FakeCartApi([line("a", 2)])

    result = set_quantity(FakeAuchanClient(cart), "a", "o-a", 5)

    ((item,),) = cart.update_calls
    assert (item.quantity, item.line_id) == (5, "ligne-a")
    assert result.requested == 5 and result.line.actual == 5


def test_set_quantity_ajoute_une_ligne_sans_id():
    cart = FakeCartApi()

    result = set_quantity(FakeAuchanClient(cart), "a", "o-a", 1)

    ((item,),) = cart.update_calls
    assert item.line_id is None
    assert result.line is not None and result.line.product_id == "a"


def test_set_quantity_relit_le_panier_avant_d_ecrire():
    cart = FakeCartApi()
    set_quantity(FakeAuchanClient(cart), "a", "o-a", 1)
    assert cart.get_calls == 1


def test_set_quantity_retrait_d_une_ligne_absente_n_ecrit_rien():
    cart = FakeCartApi()
    client = FakeAuchanClient(cart)

    result = set_quantity(client, "a", "o-a", 0)

    assert cart.update_calls == []
    assert client.account.store_calls == 0
    assert result.requested == 0 and result.line is None


@pytest.mark.parametrize("quantite", [13, -1])
def test_set_quantity_refuse_hors_plafond_sans_requete(quantite):
    cart = FakeCartApi()
    with pytest.raises(LimitExceeded):
        set_quantity(FakeAuchanClient(cart), "a", "o-a", quantite)
    assert cart.get_calls == 0


def test_set_quantity_seller_id_fourni_ne_lit_pas_le_drive():
    cart = FakeCartApi()
    client = FakeAuchanClient(cart)

    set_quantity(client, "a", "o-a", 1, seller_id="vendeur-produit")

    assert client.account.store_calls == 0
    assert cart.seller_ids == ["vendeur-produit"]


def test_set_quantity_vendeur_lu_dans_le_drive():
    cart = FakeCartApi()
    client = FakeAuchanClient(cart)

    set_quantity(client, "a", "o-a", 1)

    assert client.account.store_calls == 1
    assert cart.seller_ids == ["vendeur-test"]


def test_set_quantity_sans_drive_leve_une_erreur():
    client = FakeAuchanClient(FakeCartApi(), store=None)
    with pytest.raises(AuchanError, match="aucun drive choisi"):
        set_quantity(client, "a", "o-a", 1)


def test_set_quantity_cible_egale_a_la_quantite_lue_n_ecrit_rien():
    cart = FakeCartApi([line("a", 2)])
    client = FakeAuchanClient(cart)

    result = set_quantity(client, "a", "o-a", 2)

    assert cart.update_calls == []
    assert client.account.store_calls == 0
    assert result.requested == 2 and result.line is not None and result.line.desired == 2
    assert result.cart.line_for("a") is not None  # panier relu, rendu tel quel


def test_set_quantity_attendue_differente_n_ecrit_rien():
    # La carte croyait 1 ; le panier (changé dans l'appli) en a 3 : « + » ne doit pas écrire 2.
    cart = FakeCartApi([line("a", 3)])
    client = FakeAuchanClient(cart)

    with pytest.raises(CartChanged):
        set_quantity(client, "a", "o-a", 2, expected=1)

    assert cart.get_calls == 1
    assert cart.update_calls == []
    assert client.account.store_calls == 0


def test_set_quantity_attendue_ligne_absente_vaut_zero():
    cart = FakeCartApi()
    set_quantity(FakeAuchanClient(cart), "a", "o-a", 1, expected=0)
    assert len(cart.update_calls) == 1

    # Ligne retirée ailleurs alors que la carte croyait 2 : rien n'est écrit.
    vide = FakeCartApi()
    with pytest.raises(CartChanged):
        set_quantity(FakeAuchanClient(vide), "a", "o-a", 3, expected=2)
    assert vide.update_calls == []


def test_set_quantity_attendue_compare_le_maximum_de_desired_et_actual():
    # Stock limité : 4 demandés, 2 servis. La carte affiche 4 : c'est la quantité attendue.
    ligne = replace(line("a", 4), actual=2)
    cart = FakeCartApi([ligne])

    set_quantity(FakeAuchanClient(cart), "a", "o-a", 5, expected=4)

    ((item,),) = cart.update_calls
    assert item.quantity == 5


def test_set_quantity_attendue_egale_ecrit():
    cart = FakeCartApi([line("a", 2)])

    result = set_quantity(FakeAuchanClient(cart), "a", "o-a", 3, expected=2)

    ((item,),) = cart.update_calls
    assert (item.quantity, item.line_id) == (3, "ligne-a")
    assert result.line.desired == 3
