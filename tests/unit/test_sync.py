"""Tests du calcul pur de la synchronisation d'une liste vers le panier."""

from __future__ import annotations

from auchan_drive.domain.models import Cart, CartLine, Money
from auchan_drive.domain.sync import (
    ItemStatus,
    Mapping,
    WantedItem,
    normalize_label,
    plan_sync,
)

MAX = 30000


def line(product_id: str, qty: int, unit: int | None = 100, *, desired: int | None = None) -> CartLine:
    return CartLine(
        line_id=f"l-{product_id}",
        product_id=product_id,
        offer_id=f"o-{product_id}",
        name=product_id,
        brand=None,
        ean=None,
        desired=qty if desired is None else desired,
        actual=qty,
        max_qty=None,
        unit_price=Money(unit) if unit is not None else None,
        total=Money(unit * qty) if unit is not None else None,
    )


def make_cart(lines: list[CartLine] | None = None, total: int | None = 0) -> Cart:
    return Cart("c", 1, lines or [], Money(total) if total is not None else None)


def mapping(label: str, product_id: str, **kw) -> Mapping:
    return Mapping(label, None, product_id, f"o-{product_id}", product_id, **kw)


def mappings(*items: Mapping) -> dict[str, Mapping]:
    return {normalize_label(m.label): m for m in items}


def test_normalize_label():
    assert normalize_label("  Lait  Demi-Écrémé ") == "lait demi-ecreme"


def test_plan_sync_monte_jusqu_a_la_cible():
    cart = make_cart([line("lait", 1)], total=100)
    plan = plan_sync(cart, [WantedItem("Lait", 3)], mappings(mapping("lait", "lait")), max_cart_cents=MAX)
    (item,) = plan.items
    assert (item.status, item.before, item.target) == (ItemStatus.UPDATE, 1, 3)
    assert plan.updates() == [item]


def test_plan_sync_ne_baisse_jamais():
    cart = make_cart([line("lait", 5)], total=500)
    plan = plan_sync(cart, [WantedItem("lait", 2)], mappings(mapping("lait", "lait")), max_cart_cents=MAX)
    (item,) = plan.items
    assert (item.status, item.before, item.target) == (ItemStatus.UNCHANGED, 5, 5)
    assert plan.updates() == []


def test_plan_sync_ne_baisse_pas_le_desired_du_site():
    # desired 5 (limité par le stock à 3) : voulu 4 serait une baisse du desired.
    cart = make_cart([line("lait", 3, desired=5)], total=300)
    plan = plan_sync(cart, [WantedItem("lait", 4)], mappings(mapping("lait", "lait")), max_cart_cents=MAX)
    assert (plan.items[0].status, plan.items[0].before, plan.items[0].target) == (ItemStatus.UNCHANGED, 5, 5)


def test_plan_sync_monte_au_dessus_du_desired():
    cart = make_cart([line("lait", 3, desired=5)], total=300)
    plan = plan_sync(cart, [WantedItem("lait", 6)], mappings(mapping("lait", "lait")), max_cart_cents=MAX)
    assert (plan.items[0].status, plan.items[0].before, plan.items[0].target) == (ItemStatus.UPDATE, 5, 6)


def test_plan_sync_deux_libelles_meme_produit():
    ms = mappings(
        mapping("lait", "lait", unit_price_cents=100),
        mapping("lait demi", "lait", unit_price_cents=100),
    )
    wanted = [WantedItem("lait", 2), WantedItem("Lait demi", 4)]
    plan = plan_sync(make_cart(total=0), wanted, ms, max_cart_cents=500)
    first, second = plan.items
    assert (first.status, first.target) == (ItemStatus.UPDATE, 4)
    # Le doublon suit la 1re occurrence ; une seule écriture par produit.
    assert (second.status, second.target, second.reason) == (ItemStatus.UPDATE, 4, "meme_produit")
    assert plan.updates() == [first]


def test_plan_sync_doublon_d_un_produit_refuse_reste_refuse():
    ms = mappings(
        mapping("lait", "lait", unit_price_cents=100),
        mapping("lait demi", "lait", unit_price_cents=100),
    )
    wanted = [WantedItem("lait", 13), WantedItem("Lait demi", 2)]
    plan = plan_sync(make_cart(total=0), wanted, ms, max_cart_cents=MAX)
    first, second = plan.items
    assert (first.status, first.target, first.reason) == (ItemStatus.REFUSED, 13, "plafond_ligne")
    assert (second.status, second.target, second.reason) == (ItemStatus.REFUSED, 13, "plafond_ligne")
    assert plan.updates() == []


def test_plan_sync_doublon_jamais_sous_la_quantite_actuelle():
    cart = make_cart([line("lait", 5)], total=500)
    ms = mappings(mapping("lait", "lait"), mapping("lait demi", "lait"))
    plan = plan_sync(cart, [WantedItem("lait", 1), WantedItem("lait demi", 2)], ms, max_cart_cents=MAX)
    first, second = plan.items
    assert (first.status, first.before, first.target) == (ItemStatus.UNCHANGED, 5, 5)
    assert (second.status, second.before, second.target, second.reason) == (
        ItemStatus.UNCHANGED, 5, 5, "meme_produit"
    )


def test_plan_sync_cible_du_groupe_compte_la_quantite_par_defaut():
    ms = mappings(
        mapping("lait", "lait", default_qty=3, unit_price_cents=100),
        mapping("lait demi", "lait", default_qty=1, unit_price_cents=100),
    )
    plan = plan_sync(make_cart(), [WantedItem("lait demi", 2), WantedItem("lait")], ms, max_cart_cents=MAX)
    first, second = plan.items
    assert (first.status, first.target) == (ItemStatus.UPDATE, 3)
    assert (second.status, second.target) == (ItemStatus.UPDATE, 3)


def test_plan_sync_panier_vide_sans_total_vaut_zero():
    cart = make_cart(total=None)
    m = mapping("a", "a", unit_price_cents=800)
    plan = plan_sync(cart, [WantedItem("a", 1)], mappings(m), max_cart_cents=MAX)
    assert plan.items[0].status == ItemStatus.UPDATE


def test_plan_sync_cle_normalisee_et_libelle_brut():
    m = mapping("lait", "lait", unit_price_cents=1)
    plan = plan_sync(make_cart(), [WantedItem(" Lait ", 1)], mappings(m), max_cart_cents=MAX)
    assert (plan.items[0].label, plan.items[0].key) == (" Lait ", "lait")


def test_plan_sync_libelle_inconnu():
    plan = plan_sync(make_cart(), [WantedItem("caviar", 1)], {}, max_cart_cents=MAX)
    (item,) = plan.items
    assert item.status == ItemStatus.NEEDS_CHOICE
    assert item.mapping is None
    assert (item.before, item.target) == (0, 1)  # quantité inconnue -> 1


def test_plan_sync_correspondance_perimee():
    m = mapping("lait", "lait", stale=True)
    plan = plan_sync(make_cart(), [WantedItem("lait", 1)], mappings(m), max_cart_cents=MAX)
    assert plan.items[0].status == ItemStatus.NEEDS_CHOICE
    assert plan.items[0].mapping == m


def test_plan_sync_fusionne_les_libelles_en_double():
    wanted = [WantedItem("Lait", 2), WantedItem("lait ", 3)]
    plan = plan_sync(make_cart(), wanted, mappings(mapping("lait", "lait", unit_price_cents=100)), max_cart_cents=MAX)
    (item,) = plan.items
    assert item.target == 3


def test_plan_sync_fusion_none_vaut_quantite_par_defaut():
    wanted = [WantedItem("lait", 1), WantedItem("lait")]
    m = mapping("lait", "lait", default_qty=4, unit_price_cents=100)
    plan = plan_sync(make_cart(), wanted, mappings(m), max_cart_cents=MAX)
    assert [i.target for i in plan.items] == [4]


def test_plan_sync_garde_l_ordre_de_premiere_occurrence():
    ms = mappings(
        mapping("a", "a", unit_price_cents=1),
        mapping("b", "b", unit_price_cents=1),
    )
    wanted = [WantedItem("B", 1), WantedItem("A", 1), WantedItem("b", 2)]
    plan = plan_sync(make_cart(), wanted, ms, max_cart_cents=MAX)
    assert [i.label for i in plan.items] == ["B", "A"]


def test_plan_sync_plafond_ligne():
    m = mapping("lait", "lait", unit_price_cents=100)
    plan = plan_sync(make_cart(), [WantedItem("lait", 13)], mappings(m), max_cart_cents=MAX)
    assert (plan.items[0].status, plan.items[0].reason) == (ItemStatus.REFUSED, "plafond_ligne")


def test_plan_sync_plafond_montant():
    ms = mappings(
        mapping("a", "a", unit_price_cents=800),
        mapping("b", "b", unit_price_cents=800),
    )
    cart = make_cart(total=29000)
    plan = plan_sync(cart, [WantedItem("a", 1), WantedItem("b", 1)], ms, max_cart_cents=MAX)
    assert plan.items[0].status == ItemStatus.UPDATE
    assert (plan.items[1].status, plan.items[1].reason) == (ItemStatus.REFUSED, "plafond_montant")


def test_plan_sync_plafond_montant_ne_compte_que_la_hausse():
    # 2 déjà au panier à 800, cible 3 : seule 1 unité de plus (800) s'ajoute.
    cart = make_cart([line("a", 2, 800)], total=29000)
    plan = plan_sync(cart, [WantedItem("a", 3)], mappings(mapping("a", "a")), max_cart_cents=MAX)
    assert plan.items[0].status == ItemStatus.UPDATE


def test_plan_sync_refuse_si_prix_inconnu():
    m = mapping("lait", "lait", unit_price_cents=None)
    plan = plan_sync(make_cart(), [WantedItem("lait", 1)], mappings(m), max_cart_cents=MAX)
    assert (plan.items[0].status, plan.items[0].reason) == (ItemStatus.REFUSED, "prix_inconnu")


def test_plan_sync_prix_de_la_ligne_prime_sur_la_correspondance():
    cart = make_cart([line("a", 1, 100)], total=100)
    m = mapping("a", "a", unit_price_cents=999999)
    plan = plan_sync(cart, [WantedItem("a", 2)], mappings(m), max_cart_cents=MAX)
    assert plan.items[0].status == ItemStatus.UPDATE


def test_plan_sync_total_somme_des_lignes_si_absent():
    cart = make_cart([line("x", 1, 29500)], total=None)
    m = mapping("a", "a", unit_price_cents=800)
    plan = plan_sync(cart, [WantedItem("a", 1)], mappings(m), max_cart_cents=MAX)
    assert plan.items[0].reason == "plafond_montant"


def test_plan_sync_total_inconnu():
    cart = make_cart([line("x", 1, None)], total=None)
    m = mapping("a", "a", unit_price_cents=800)
    plan = plan_sync(cart, [WantedItem("a", 1)], mappings(m), max_cart_cents=MAX)
    assert (plan.items[0].status, plan.items[0].reason) == (ItemStatus.REFUSED, "prix_inconnu")


def test_plan_sync_quantite_par_defaut():
    m = mapping("lait", "lait", default_qty=2, unit_price_cents=100)
    plan = plan_sync(make_cart(), [WantedItem("lait")], mappings(m), max_cart_cents=MAX)
    assert plan.items[0].target == 2
