"""Tests de `auchan_drive.auchan.parsing` sur les fixtures anonymisées (caractérisation figée en
Tâche 3, sauf la vignette fantôme et la fidélité sans carte, corrigées en Tâche 6)."""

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
    assert len(produits) == 42  # 43 vignettes distinctes, moins la vignette fantôme
    assert len({p.product_id for p in produits}) == 42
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


def test_parse_search_ignore_la_vignette_fantome(load_fixture):
    # La page contient une vignette sans nom ni prix (la seule indisponible) : elle n'est pas un produit.
    produits = parse_search(load_fixture("search_lait.html"))
    assert all(p.name for p in produits)
    assert "01f1e29d-56c2-1511-bf63-24654a7a99f5" not in {p.product_id for p in produits}
    assert [p for p in produits if not p.available] == []


def _vignette(product_id: str | None, nom: str) -> str:
    data_id = f' data-id="{product_id}"' if product_id else ""
    return (
        f'<article itemtype="http://schema.org/Product"{data_id}>'
        f'<div class="product-thumbnail__description">{nom}</div></article>'
    )


def test_parse_search_ignore_les_vignettes_sans_id_ou_sans_nom():
    html = _vignette(None, "Sans id") + _vignette("a", "") + _vignette("b", "Lait") + _vignette("a", "Lait bis")
    assert [(p.product_id, p.name) for p in parse_search(html)] == [("b", "Lait"), ("a", "Lait bis")]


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


def test_parse_loyalty_sans_carte(load_fixture):
    # Le compte dev n'a pas de carte : état « sans carte » (balance None), avec ou sans la page.
    infos = load_fixture("loyalty_infos.html")
    for loy in (parse_loyalty(infos), parse_loyalty(infos, load_fixture("loyalty_page.html"))):
        assert loy.balance is None
        assert loy.balance_date is None
        assert loy.card_number_masked is None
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


@pytest.mark.parametrize("html", ["<html></html>", "<html>" + "x" * 50_001 + "</html>"])
def test_parse_favorites_page_sans_rayon_ni_etat_vide(html):
    # Ni rayon ni marqueur de l'état vide : la page a changé (ou ce n'est pas la bonne), jamais « aucun favori ».
    with pytest.raises(SchemaChanged, match="aucun rayon"):
        parse_favorites_page(html)


def test_parse_favorites_page_vide_compte_sans_commande(load_fixture):
    # Page minimale reconstituée d'après la page réelle du compte `dev` (27/11/2026), voir fixtures/README.md.
    assert parse_favorites_page(load_fixture("favorites_empty.html")) == []


@pytest.mark.parametrize(
    "marqueur",
    ["Commencer mes achats", "Ils s'ajoutent automatiquement au fur et à mesure de vos commandes."],
)
def test_parse_favorites_page_vide_un_seul_marqueur_suffit(marqueur):
    html = f"<div class='wishlist'><main class='wishlist__content'><p>{marqueur}</p></main></div>"
    assert parse_favorites_page(html) == []


def test_parse_favorites_page_contenu_sans_marqueur_signale_un_changement():
    html = "<div class='wishlist'><main class='wishlist__content'><p>Nouveau texte</p></main></div>"
    with pytest.raises(SchemaChanged, match="aucun rayon"):
        parse_favorites_page(html)


def test_parse_favorites_page_rayon_differe_hors_conteneur_signale_un_changement(load_fixture):
    # Un `.js-favoriteLazy` sans conteneur de rayon, même avec le texte de l'état vide : structure changée.
    html = load_fixture("favorites_empty.html").replace(
        "</main>", "<div class='js-favoriteLazy' data-category-id='n12'></div></main>"
    )
    with pytest.raises(SchemaChanged, match="aucun rayon"):
        parse_favorites_page(html)


def test_parse_favorites_page_tuiles_hors_rayon_signale_un_changement(load_fixture):
    # Des vignettes produit sans conteneur de rayon : la structure a changé, pas « aucun favori ».
    html = load_fixture("favorites_empty.html").replace("</main>", load_fixture("search_lait.html") + "</main>")
    with pytest.raises(SchemaChanged, match="aucun rayon"):
        parse_favorites_page(html)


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
