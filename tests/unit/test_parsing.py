"""Tests de caractérisation de `auchan_drive.auchan.parsing` : ils figent le comportement ACTUEL
(sur les fixtures anonymisées) avant le déplacement du code."""

import pytest

from auchan_drive.auchan.parsing import (
    image_url,
    media_ids,
    parse_favorites_page,
    parse_loyalty,
    parse_product,
    parse_search,
)
from auchan_drive.domain.errors import SchemaChanged
from auchan_drive.domain.models import Money

PRODUCT_URL = "https://www.auchan.fr/x/pr-C1815434"


def test_parse_search_compte_et_premier_produit(load_fixture):
    produits = parse_search(load_fixture("search_lait.html"))
    assert len(produits) == 43
    assert len({p.product_id for p in produits}) == 43
    p = produits[0]
    assert p.product_id == "fe940762-4d98-46f6-b193-b7e7dd6ba000"
    assert p.offer_id == "03de7d5c-e479-5b05-8e60-2f4035b2636a"
    assert p.seller_id == "e1a0de16-2bb7-4e30-b1df-934257217798"
    assert p.name == "Vita'Vie Lait 12 vitamines"
    assert p.brand == "LACTEL"
    assert p.packaging == "6x1l"
    assert p.price == Money(681, "EUR")
    assert p.unit_price == "1,14€ / l"
    assert p.available is True
    assert p.stock == 26
    assert p.reference == "C1815434"
    assert p.url == "/lactel-vita-vie-lait-12-vitamines/pr-C1815434"
    assert p.image == "https://cdn.auchan.fr/media/S010000000413VVPRIMARY_0x0/B2CD/"


def test_parse_search_dernier_produit(load_fixture):
    p = parse_search(load_fixture("search_lait.html"))[-1]
    assert p.name == "Pains au lait"
    assert p.brand == "AUCHAN"
    assert p.price == Money(127, "EUR")
    assert p.reference == "C1274441"


def test_parse_search_vignette_fantome(load_fixture):
    # caractérisation : comportement actuel, à revoir
    # Une vignette sans nom ni prix est renvoyée comme produit indisponible (la seule de la page).
    produits = parse_search(load_fixture("search_lait.html"))
    indisponibles = [p for p in produits if not p.available]
    assert len(indisponibles) == 1
    assert indisponibles[0].name == ""
    assert indisponibles[0].price is None
    assert indisponibles[0].stock is None


def test_parse_search_page_rayon_apres_redirection(load_fixture):
    produits = parse_search(load_fixture("search_redirect.html"))
    assert len(produits) == 36
    p = produits[0]
    assert p.name == "Lait demi-écrémé stérilisé UHT"
    assert p.brand == "AUCHAN"
    assert p.packaging == "8x1L"
    assert p.price == Money(709, "EUR")
    assert p.reference == "C1171534"
    assert p.stock == 22


def test_parse_search_html_vide():
    assert parse_search("<html></html>") == []


def test_parse_product_identite_et_prix(load_fixture):
    d = parse_product(load_fixture("product.html"), PRODUCT_URL)
    assert d.url == PRODUCT_URL
    assert d.product_id == "fe940762-4d98-46f6-b193-b7e7dd6ba000"
    assert d.offer_id == "03de7d5c-e479-5b05-8e60-2f4035b2636a"
    assert d.seller_id == "e1a0de16-2bb7-4e30-b1df-934257217798"
    assert d.reference == "C1815434"
    assert d.sku == "323486"
    assert d.ean == "3428271240029"
    assert d.name == "Vita'Vie Lait 12 vitamines"
    assert d.brand == "LACTEL"
    assert d.packaging == "6x1l"
    assert d.price == Money(681, "EUR")
    assert d.unit_price == "1,14€ / l"
    assert d.available is True
    assert d.stock == 26
    assert d.rating == 4.5
    assert d.review_count == 85


def test_parse_product_contenu(load_fixture):
    d = parse_product(load_fixture("product.html"), PRODUCT_URL)
    assert d.breadcrumb == [
        "Accueil",
        "Produits laitiers, oeufs, fromages",
        "Laits, boissons végétales, oeufs",
        "Lait demi-écrémé",
        "LACTEL Vita'Vie Lait 12 vitamines 6x1l",
    ]
    assert d.images == ["https://cdn.auchan.fr/media/S010000000413VVPRIMARY_0x0/B2CD/"]
    assert d.description.startswith("Le lait Lactel Vita’Vie est un lait 100% Français")
    assert list(d.sections) == ["Caractéristiques"]
    caracteristiques = d.sections["Caractéristiques"]
    assert caracteristiques["Origine"] == "Lait de France, Produit fabriqué en France | Pays de fabrication : France"
    assert caracteristiques["Teneur en matière grasse"] == "Allégé en matières grasses"


def test_parse_product_nutrition(load_fixture):
    d = parse_product(load_fixture("product.html"), PRODUCT_URL)
    assert len(d.nutrition) == 22
    assert d.nutrition[0] == {"nutriment": "valeur énergétique (kJ)", "pour_100": "173 kJ", "ajr": ""}
    assert {"nutriment": "Glucides", "pour_100": "4,8 g", "ajr": ""} in d.nutrition
    assert d.nutrition[-1] == {"nutriment": "Calcium", "pour_100": "120", "ajr": "15 %"}


def test_parse_favorites_page_rayons(load_fixture):
    rayons = parse_favorites_page(load_fixture("favorites_page.html"))
    assert [(r.name, r.node_id, len(r.products), differe) for r, differe in rayons] == [
        ("Produits laitiers", "n10", 1, False),
        ("Epicerie sucrée", "n12", 0, True),
    ]
    assert rayons[0][0].products[0].product_id == "ad2ff1e7-a6ec-4d3e-b67d-43a4c4ee4e38"


def test_parse_favorites_fragment_produits(load_fixture):
    # Le fragment d'un rayon différé est une suite de vignettes, lue par parse_search.
    produits = parse_search(load_fixture("favorites_fragment.html"))
    assert len(produits) == 3
    assert produits[0].reference == "C1815434"


def test_parse_loyalty_sans_carte_leve_schema_changed(load_fixture):
    # caractérisation : comportement actuel, à revoir
    # Le compte dev n'a pas de carte : au lieu d'un état « sans carte » (balance None),
    # le parsing lève SchemaChanged, avec ou sans la page /fidelite/accueil.
    infos = load_fixture("loyalty_infos.html")
    with pytest.raises(SchemaChanged, match="cagnotte"):
        parse_loyalty(infos)
    with pytest.raises(SchemaChanged, match="cagnotte"):
        parse_loyalty(infos, load_fixture("loyalty_page.html"))


def test_parse_loyalty_avec_carte(load_fixture):
    # Fixtures synthétiques (le compte dev n'a pas de carte).
    loy = parse_loyalty(load_fixture("loyalty_infos_carte.html"))
    assert loy.balance == Money(1250, "EUR")
    assert loy.balance_date == "21/11/2026"
    assert loy.card_number_masked == "…0123"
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
    assert loy.card_number_masked is None


def test_parse_favorites_page_trop_grosse_sans_rayon():
    with pytest.raises(SchemaChanged, match="aucun rayon"):
        parse_favorites_page("<html>" + "x" * 50_001 + "</html>")
    assert parse_favorites_page("<html></html>") == []


def test_image_url():
    assert image_url("abc") == "https://cdn.auchan.fr/media/abc/B2CD/"
    assert image_url("abc", width=800) == (
        "https://cdn.auchan.fr/media/abc/B2CD/?width=800&height=800&fit=pad&quality=90&format=jpg"
    )
    assert image_url("abc", width=10, fmt="rw") == (
        "https://cdn.auchan.fr/media/abc/B2CD/?width=10&height=10&fit=pad&quality=90&format=rw"
    )


def test_media_ids(load_fixture):
    assert media_ids(load_fixture("favorites_fragment.html")) == [
        "S010000000413VVPRIMARY_0x0",
        "A0219911218000027332PRIMARY_0x0",
        "A0219991110000790576PRIMARY_0x0",
    ]
    assert media_ids("") == []
