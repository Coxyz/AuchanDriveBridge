"""Tests du service panier (`CartService`) sur un faux client Auchan en mémoire."""

from __future__ import annotations

from dataclasses import replace as replace_line

import pytest

from auchan_drive.domain.errors import AuchanError, LimitExceeded
from auchan_drive.domain.models import CartLine, Money
from auchan_drive.domain.sync import ItemStatus, Mapping, WantedItem, normalize_label
from auchan_drive.services.cart import CartService, SyncResult
from tests.fakes import FakeAuchanClient, FakeCartApi


def line(product_id: str, qty: int, *, desired: int | None = None) -> CartLine:
    return CartLine(
        line_id=f"ligne-{product_id}",
        product_id=product_id,
        offer_id=f"o-{product_id}",
        name=product_id,
        brand=None,
        ean=None,
        desired=qty if desired is None else desired,
        actual=qty,
        max_qty=None,
        unit_price=Money(100),
        total=Money(100 * qty),
    )


def mappings(*product_ids: str) -> dict[str, Mapping]:
    return {
        normalize_label(pid): Mapping(pid, None, pid, f"o-{pid}", pid, unit_price_cents=100) for pid in product_ids
    }


def service(cart: FakeCartApi, *, batch: bool = True) -> tuple[CartService, FakeAuchanClient]:
    client = FakeAuchanClient(cart)
    return CartService(client, batch=batch), client


def statuses(result: SyncResult) -> list[tuple[str, ItemStatus, str | None]]:
    return [(i.label, i.status, i.reason) for i in result.items]


# ---------- sync ----------


def test_sync_lit_le_panier_une_seule_fois():
    cart = FakeCartApi()
    svc, client = service(cart)

    result = svc.sync([WantedItem("a", 1), WantedItem("b", 2), WantedItem("c", 3)], mappings("a", "b", "c"))

    assert cart.get_calls == 1
    assert len(cart.update_calls) == 1
    assert [(u.product_id, u.quantity) for u in cart.update_calls[0]] == [("a", 1), ("b", 2), ("c", 3)]
    assert cart.seller_ids == ["vendeur-test"]
    assert client.account.store_calls == 1
    assert statuses(result) == [
        ("a", ItemStatus.UPDATED, None),
        ("b", ItemStatus.UPDATED, None),
        ("c", ItemStatus.UPDATED, None),
    ]
    assert [(ln.product_id, ln.actual) for ln in result.cart.lines] == [("a", 1), ("b", 2), ("c", 3)]


def test_sync_repli_article_par_article():
    cart = FakeCartApi(fail_batch=True, fail_products={"b": "99001"})
    svc, _ = service(cart)

    result = svc.sync([WantedItem("a", 1), WantedItem("b", 2), WantedItem("c", 3)], mappings("a", "b", "c"))

    # 1 appel groupé refusé, puis 3 appels unitaires.
    assert [len(call) for call in cart.update_calls] == [3, 1, 1, 1]
    assert statuses(result) == [
        ("a", ItemStatus.UPDATED, None),
        ("b", ItemStatus.UNAVAILABLE, "99001"),
        ("c", ItemStatus.UPDATED, None),
    ]
    assert sorted(ln.product_id for ln in result.cart.lines) == ["a", "c"]


def test_sync_repli_apres_lot_passe_en_partie_saute_l_article_deja_atteint():
    # Le lot applique « a » puis échoue ; une écriture unitaire de « a » échouerait aussi.
    cart = FakeCartApi(fail_batch=True, partial_batch=1, fail_products={"a": "99001"})
    svc, _ = service(cart)

    result = svc.sync([WantedItem("a", 1), WantedItem("b", 2), WantedItem("c", 3)], mappings("a", "b", "c"))

    assert cart.get_calls == 2  # lecture initiale + relecture après le lot refusé
    assert [[u.product_id for u in call] for call in cart.update_calls[1:]] == [["b"], ["c"]]
    assert statuses(result) == [
        ("a", ItemStatus.UPDATED, None),
        ("b", ItemStatus.UPDATED, None),
        ("c", ItemStatus.UPDATED, None),
    ]


def test_sync_repli_ne_baisse_jamais_une_quantite_montee_entre_temps():
    def telephone(fake: FakeCartApi) -> None:
        # Pendant le lot refusé, l'utilisateur monte « a » à 5 et met « b » à 1 sur son téléphone.
        fake.lines = [line("a", 5), replace_line(line("b", 1), line_id="ligne-b-telephone")]

    cart = FakeCartApi(fail_batch=True, on_batch_fail=telephone)
    svc, _ = service(cart)

    result = svc.sync([WantedItem("a", 3), WantedItem("b", 2)], mappings("a", "b"))

    assert cart.get_calls == 2
    unitaires = [item for call in cart.update_calls[1:] for item in call]
    assert [(u.product_id, u.quantity, u.line_id) for u in unitaires] == [("b", 2, "ligne-b-telephone")]
    assert statuses(result) == [("a", ItemStatus.UPDATED, None), ("b", ItemStatus.UPDATED, None)]
    assert result.cart.line_for("a").desired == 5


def test_sync_repli_s_arrete_a_la_premiere_panne_serveur():
    cart = FakeCartApi(fail_products={"a": None})  # 503 sans code Auchan
    svc, _ = service(cart, batch=False)

    result = svc.sync([WantedItem("a", 1), WantedItem("b", 2), WantedItem("c", 3)], mappings("a", "b", "c"))

    assert len(cart.update_calls) == 1
    assert statuses(result) == [
        ("a", ItemStatus.UNAVAILABLE, "http_503"),
        ("b", ItemStatus.UNAVAILABLE, "http_503"),
        ("c", ItemStatus.UNAVAILABLE, "http_503"),
    ]


def test_sync_rien_a_faire_aucune_ecriture():
    cart = FakeCartApi([line("a", 2), line("b", 1)])
    svc, client = service(cart)

    result = svc.sync([WantedItem("a", 2), WantedItem("b", 1)], mappings("a", "b"))

    assert cart.update_calls == []
    assert client.account.store_calls == 0
    assert [i.status for i in result.items] == [ItemStatus.UNCHANGED, ItemStatus.UNCHANGED]


def test_sync_sans_mode_groupe_un_appel_par_article_sur_le_panier_precedent():
    cart = FakeCartApi([line("b", 1)])
    svc, _ = service(cart, batch=False)

    result = svc.sync([WantedItem("a", 1), WantedItem("b", 2)], mappings("a", "b"))

    assert cart.get_calls == 1
    assert [[(u.product_id, u.line_id) for u in call] for call in cart.update_calls] == [
        [("a", None)],
        [("b", "ligne-b")],
    ]
    assert [i.status for i in result.items] == [ItemStatus.UPDATED, ItemStatus.UPDATED]


def test_sync_stock_limite_compte_le_desired():
    cart = FakeCartApi(stock={"a": 0})  # Auchan accepte, mais ne sert rien
    svc, _ = service(cart)

    result = svc.sync([WantedItem("a", 2)], mappings("a"))

    # desired 2 garde la ligne à 2 : max(desired, actual) atteint la cible.
    assert result.items[0].status == ItemStatus.UPDATED


def test_sync_ligne_absente_apres_ecriture_est_indisponible():
    class Disparait(FakeCartApi):
        def update(self, cart, items, seller_id):
            super().update(cart, items, seller_id)
            self.lines = []
            return self._cart()

    svc, _ = service(Disparait())

    result = svc.sync([WantedItem("a", 2)], mappings("a"))

    assert statuses(result) == [("a", ItemStatus.UNAVAILABLE, "quantite_non_atteinte")]


def test_sync_doublon_suit_la_premiere_occurrence():
    cart = FakeCartApi(fail_products={"lait": "99006"})
    ms = {
        "lait": Mapping("lait", None, "lait", "o-lait", "lait", unit_price_cents=100),
        "lait demi": Mapping("lait demi", None, "lait", "o-lait", "lait", unit_price_cents=100),
    }
    svc, _ = service(cart)

    result = svc.sync([WantedItem("lait", 1), WantedItem("lait demi", 2)], ms)

    assert [len(call) for call in cart.update_calls] == [1]  # une seule écriture pour le produit
    assert statuses(result) == [
        ("lait", ItemStatus.UNAVAILABLE, "99006"),
        ("lait demi", ItemStatus.UNAVAILABLE, "99006"),
    ]


def test_sync_garde_les_statuts_du_plan_pour_les_articles_non_ecrits():
    svc, _ = service(FakeCartApi())

    result = svc.sync([WantedItem("a", 1), WantedItem("inconnu")], mappings("a"))

    assert statuses(result)[1] == ("inconnu", ItemStatus.NEEDS_CHOICE, None)


def test_sync_sans_drive_leve_une_erreur():
    client = FakeAuchanClient(FakeCartApi(), store=None)
    with pytest.raises(AuchanError, match="aucun drive choisi"):
        CartService(client).sync([WantedItem("a", 1)], mappings("a"))


# ---------- set_quantity ----------


def test_set_quantity_zero_retire_la_ligne():
    cart = FakeCartApi([line("a", 2)])
    svc, _ = service(cart)

    result = svc.set_quantity("a", "o-a", 0)

    ((item,),) = cart.update_calls
    assert (item.product_id, item.quantity, item.line_id) == ("a", 0, "ligne-a")
    assert result.line is None
    assert result.ok


def test_set_quantity_refuse_au_dela_du_plafond_sans_requete():
    cart = FakeCartApi()
    svc, _ = service(cart)
    with pytest.raises(LimitExceeded):
        svc.set_quantity("a", "o-a", 13)
    assert cart.get_calls == 0


def test_set_quantity_seller_id_fourni_ne_lit_pas_le_drive():
    cart = FakeCartApi()
    client = FakeAuchanClient(cart)

    CartService(client, seller_id="vendeur-produit").set_quantity("a", "o-a", 1)

    assert client.account.store_calls == 0
    assert cart.seller_ids == ["vendeur-produit"]
