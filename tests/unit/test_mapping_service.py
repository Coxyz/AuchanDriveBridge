"""Candidats pour un libellé inconnu : favoris d'abord, puis recherche. Aucun accès réseau."""

from __future__ import annotations

import pytest

from auchan_drive.auchan.parsing.search import parse_search
from auchan_drive.domain.models import FavoriteShelf, Money, Product
from auchan_drive.domain.sync import Mapping, normalize_label
from auchan_drive.services.mapping import Candidate, find_candidates


def prod(pid, name, *, offer="o", available=True, price=199, ref=None):
    return Product(
        product_id=pid,
        offer_id=f"{offer}{pid}" if offer else None,
        seller_id="s",
        name=name,
        brand=None,
        packaging=None,
        price=Money(price) if price is not None else None,
        unit_price=None,
        available=available,
        stock=None,
        reference=ref if ref is not None else f"C{pid}",
        url=None,
    )


class FakeCatalog:
    def __init__(self, results=()):
        self.results = list(results)
        self.calls: list[str] = []

    def search(self, text):
        self.calls.append(text)
        return list(self.results)


def shelf(*products):
    return [FavoriteShelf(name="Rayon", node_id="n1", products=list(products))]


def test_favoris_en_premier():
    catalog = FakeCatalog([prod("s1", "Lait demi-écrémé marque B")])
    favs = shelf(prod("f1", "Lait demi-écrémé UHT"))
    result = find_candidates(catalog, "lait", favs)
    assert [c.product_id for c in result] == ["f1", "s1"]
    assert [c.source for c in result] == ["favorite", "search"]
    assert result[0].product_ref == "Cf1"
    assert result[0].unit_price_cents == 199


def test_complete_par_la_recherche_si_moins_de_3():
    catalog = FakeCatalog([prod("s1", "Lait A"), prod("s2", "Lait B")])
    favs = shelf(prod("f1", "Lait UHT"), prod("x", "Chocolat noir"))
    result = find_candidates(catalog, "lait", favs)
    assert catalog.calls == ["lait"]
    assert [c.product_id for c in result] == ["f1", "s1", "s2"]


def test_pas_de_recherche_si_3_favoris():
    catalog = FakeCatalog([prod("s1", "Lait A")])
    favs = shelf(prod("f1", "Lait 1"), prod("f2", "Lait 2"), prod("f3", "Lait 3"))
    result = find_candidates(catalog, "lait", favs)
    assert catalog.calls == []
    assert len(result) == 3


def test_ignore_les_produits_sans_offre():
    catalog = FakeCatalog([prod("s1", "Lait A", offer=None), prod("s2", "Lait B", available=False)])
    favs = shelf(prod("f1", "Lait C", offer=None), prod("f2", "Lait D", available=False))
    assert find_candidates(catalog, "lait", favs) == []


def test_limite_a_5():
    catalog = FakeCatalog([prod(f"s{i}", f"Lait {i}") for i in range(10)])
    favs = shelf(prod("f1", "Lait fav"))
    assert len(find_candidates(catalog, "lait", favs)) == 5
    assert len(find_candidates(catalog, "lait", favs, limit=2)) == 2


def test_favoris_tries_par_score_et_sans_doublon():
    catalog = FakeCatalog([prod("f2", "Lait entier"), prod("s1", "Lait bio")])
    favs = shelf(prod("f1", "Lait entier bio UHT 1L"), prod("f2", "Lait entier"))
    result = find_candidates(catalog, "Lait entier", favs)
    assert [c.product_id for c in result] == ["f2", "f1", "s1"]


def test_accents_et_casse_ignores():
    favs = shelf(prod("f1", "Crème fraîche épaisse"))
    result = find_candidates(FakeCatalog(), "CREME FRAICHE", favs)
    assert [c.product_id for c in result] == ["f1"]


def test_to_mapping():
    c = Candidate("C1", "p1", "o1", "Lait", 120, "favorite")
    m = c.to_mapping("Lait", default_qty=2)
    assert m == Mapping(
        label="Lait", product_ref="C1", product_id="p1", offer_id="o1", name="Lait",
        default_qty=2, unit_price_cents=120,
    )


def test_avec_vraie_fixture(load_fixture):
    products = parse_search(load_fixture("search_lait.html"))
    catalog = FakeCatalog(products)
    result = find_candidates(catalog, "lait", [])
    assert 1 <= len(result) <= 5
    assert all(c.source == "search" and c.offer_id and c.product_ref for c in result)
    by_id = {p.product_id: p for p in products}
    assert all(by_id[c.product_id].available and by_id[c.product_id].offer_id for c in result)


def test_mots_entiers_avant_sous_chaines():
    favs = shelf(
        prod("f1", "Laitue"),
        prod("f2", "Chocolat au lait"),
        prod("f3", "Lait demi-écrémé UHT 1L"),
    )
    result = find_candidates(FakeCatalog(), "lait", favs)
    assert [c.product_id for c in result] == ["f3", "f2", "f1"]


def test_nom_long_mot_entier_avant_nom_court_sous_chaine():
    favs = shelf(prod("f1", "Laitage"), prod("f2", "Lait demi-écrémé bio UHT 1L marque"))
    result = find_candidates(FakeCatalog(), "lait", favs)
    assert [c.product_id for c in result] == ["f2", "f1"]


def test_pluriel_tolere():
    favs = shelf(prod("f1", "Oeuf plein air"))
    assert [c.product_id for c in find_candidates(FakeCatalog(), "oeufs", favs)] == ["f1"]


def test_libelle_vide_ou_limite_nulle():
    catalog = FakeCatalog([prod("s1", "Lait")])
    assert find_candidates(catalog, "   ", shelf(prod("f1", "Lait"))) == []
    assert find_candidates(catalog, "lait", shelf(prod("f1", "Lait")), limit=0) == []
    assert catalog.calls == []


def test_mot_d_une_lettre_sans_mot_entier():
    favs = shelf(prod("f1", "Pate a tartiner"))
    assert find_candidates(FakeCatalog(), "a", favs) == []


def test_erreur_de_recherche_remonte():
    class Boom:
        def search(self, text):
            raise RuntimeError("DataDome")

    with pytest.raises(RuntimeError):
        find_candidates(Boom(), "lait", [])


def test_ligatures():
    assert normalize_label("Œufs") == "oeufs"
    assert normalize_label("Cæsar") == "caesar"
