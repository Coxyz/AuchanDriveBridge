"""Correspondance libellé → produit : normalisation et candidats (fonctions pures)."""

from dataclasses import replace

import pytest

from custom_components.auchan_drive.core.matching import candidates, normalize_label
from custom_components.auchan_drive.core.parsing.lists import parse_list_products


@pytest.mark.parametrize(
    ("libelle", "attendu"),
    [
        ("Du pain", "pain"),
        ("Œufs", "oeuf"),
        ("2 laits", "lait"),  # nombre seul en tête : quantité, ignorée
        ("12 œufs bio", "oeuf bio"),
        ("lait 2", "lait 2"),  # ailleurs qu'en tête, un nombre reste un mot
        ("7up", "7up"),
        ("Pain !", "pain"),  # ponctuation retirée (même découpage que les candidats)
        ("lait, beurre.", "lait beurre"),
        ("Lait demi-écrémé", "lait demi ecreme"),
        ("2", ""),
        ("  De la   Crème  fraîche ", "creme fraiche"),
        ("l'huile d'olive", "huile olive"),
        ("L’eau", "eau"),
        ("Des pâtes", "pate"),
        ("Les yaourts", "yaourt"),
        ("une baguette", "baguette"),
        ("", ""),
        ("   ", ""),
    ],
)
def test_normalize_label(libelle, attendu):
    assert normalize_label(libelle) == attendu


@pytest.fixture
def favoris(load_fixture):
    return parse_list_products(load_fixture("list_favoris.html"))


def test_candidates(favoris):
    pain = candidates("pain", favoris)
    assert [p.name for p in pain] == ["Baguette la mie dinette"]  # trouvée par sa marque « PAIN FRAIS »
    lait = candidates("Du lait", favoris)
    assert [p.name for p in lait] == ["CULTIVONS LE BON Lait demi-écrémé UHT"]
    assert candidates("zzz", favoris) == []
    assert candidates("", favoris) == []
    assert candidates("de la", favoris) == []


def test_candidates_quantite_en_tete_ignoree(favoris):
    assert [p.name for p in candidates("2 laits", favoris)] == ["CULTIVONS LE BON Lait demi-écrémé UHT"]
    assert [p.name for p in candidates("Du pain !", favoris)] == ["Baguette la mie dinette"]
    assert candidates("2", favoris) == []


@pytest.mark.parametrize(
    ("a", "b"), [("2 laits", "Du lait"), ("Pain !", "du pain"), ("Lait demi-écrémé", "lait demi ecreme")]
)
def test_meme_cle_de_souvenir(a, b):
    assert normalize_label(a) == normalize_label(b)


def test_candidates_tous_les_mots_au_singulier(favoris):
    assert [p.brand for p in candidates("Frites", favoris)] == ["AUCHAN"]
    assert candidates("frites surgelées", favoris) == []  # « surgelee » n'apparaît pas


def test_candidates_meilleurs_d_abord(favoris):
    base = favoris[0]
    long_ = replace(base, product_id="1", name="Lait entier bio en bouteille", brand=None)
    court = replace(base, product_id="2", name="Lait entier", brand=None)
    apres = replace(base, product_id="3", name="Brique de lait", brand=None)
    assert [p.product_id for p in candidates("lait", [apres, long_, court])] == ["2", "1", "3"]
