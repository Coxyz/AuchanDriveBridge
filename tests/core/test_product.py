"""Fiche produit : parsing de la page (`parse_product`), de la vignette (`parse_product_reference`), et requêtes de
`CatalogApi.product_reference` / `CatalogApi.detail` (respx)."""

import re

import pytest
import respx

from custom_components.auchan_drive.core.errors import ApiError, NotAuthenticated, SchemaChanged
from custom_components.auchan_drive.core.models import Money, NutritionRow, ProductFeature, ProductSection
from custom_components.auchan_drive.core.parsing.product import parse_product, parse_product_reference
from tests.fakes import make_http_client

PRODUIT = "9b713c15-0ae9-40de-b915-9d30e1345874"
URL = "https://www.auchan.fr/prix-bas-filets-de-poulet-blanc/pr-C1163407"


# --- parsing de la page ---------------------------------------------------------------------------------------------


def test_parse_product_tous_les_champs(load_fixture):
    fiche = parse_product(load_fixture("product_page.html"), url=URL)

    assert fiche.product_id == PRODUIT
    assert fiche.reference == "C1163407"
    assert fiche.name == "Filets de poulet blanc"
    assert fiche.brand == "PRIX BAS"
    assert fiche.packaging == "600g"
    assert fiche.price == Money(689)
    assert fiche.unit_price == "11,48€ / kg"
    assert fiche.images == ("https://cdn.auchan.fr/media/A0220130528000646937PRIMARY_0x0/B2CD/",)
    assert fiche.nutriscore == "A"
    assert fiche.rating == 3.8
    assert fiche.reviews == 297
    assert fiche.description == (
        "Peu calorique, le filet de poulet est aussi naturellement riche en protéines de bonne qualité"
        " et pauvre en gras."
    )
    assert fiche.ean == "3254566469376"
    assert fiche.url == URL


def test_parse_product_sections_sans_contact_ni_valeurs_nutritionnelles(load_fixture):
    fiche = parse_product(load_fixture("product_page.html"), url=URL)

    assert fiche.sections == (
        ProductSection("Ingrédients", (ProductFeature(None, "100% POULET"),)),
        ProductSection(
            "Informations pratiques",
            (
                ProductFeature("Mode d'emploi", "A CONSOMMER CUIT A CŒUR"),
                ProductFeature("Conditions particulières de conservation", "A CONSERVER ENTRE 0°C ET +4°C"),
            ),
        ),
        ProductSection(
            "Origine",
            (ProductFeature("Origine", "France"), ProductFeature("Pays de fabrication", "France")),
        ),
        ProductSection(
            "Nom et nature du produit",
            (
                ProductFeature("Dénomination légale de vente", "FILETS DE POULET AUCHAN PRIX BAS PF600G SAT"),
                ProductFeature("Origine animale", "Volaille"),
            ),
        ),
    )


def test_parse_product_valeurs_nutritionnelles(load_fixture):
    fiche = parse_product(load_fixture("product_page.html"), url=URL)

    assert fiche.nutrition is not None
    assert fiche.nutrition.base == "100 g"
    assert fiche.nutrition.rows == (
        NutritionRow("valeur énergétique (kJ)", "422 kJ"),
        NutritionRow("valeur énergétique (kcal)", "100 kcal"),
        NutritionRow("Matières grasses", "1 g"),
        NutritionRow("dont Acides gras saturés", "0,3 g"),
        NutritionRow("Glucides", "0 g"),
        NutritionRow("dont Sucres", "0 g"),
        NutritionRow("Protéines", "22,8 g"),
        NutritionRow("Sel", "0,12 g"),
    )


def test_parse_product_reference_lue_dans_la_page_si_l_adresse_n_en_a_pas(load_fixture):
    fiche = parse_product(load_fixture("product_page.html"), url="https://www.auchan.fr/autre")
    assert fiche.reference == "C1163407"  # bouton « Partager » (`data-product-url`)


def test_parse_product_parties_absentes():
    html = '<div class="product__wrapper"><div class="offer-selector__name--large"><h1>Sel fin</h1></div></div>'

    fiche = parse_product(html, url="https://www.auchan.fr/sel-fin/pr-C1")

    assert fiche.name == "Sel fin"
    assert fiche.reference == "C1"
    assert fiche.product_id is None
    assert fiche.brand is None
    assert fiche.packaging is None
    assert fiche.price is None
    assert fiche.unit_price is None
    assert fiche.images == ()
    assert fiche.nutriscore is None
    assert fiche.rating is None
    assert fiche.reviews is None
    assert fiche.description is None
    assert fiche.sections == ()
    assert fiche.nutrition is None
    assert fiche.ean is None


def test_parse_product_valeurs_illisibles():
    html = (
        '<div class="product__wrapper"><h1>X</h1>'
        '<div class="offer-selector__rating"><meta itemprop="ratingValue" content="bof"/>'
        '<span itemprop="reviewCount">(aucun)</span></div>'
        '<div class="product-nutriscore"><img alt="Nutriscore inconnu"/></div>'
        '<meta itemprop="price" content="gratuit"/></div>'
    )

    fiche = parse_product(html, url=URL)

    assert fiche.rating is None
    assert fiche.reviews is None
    assert fiche.nutriscore is None
    assert fiche.price is None


def test_parse_product_libelle_repete_dans_la_valeur_retire():
    html = (
        '<div class="product__wrapper"><h1>Yaourt</h1><section class="product-description">'
        '<div class="product-description__block"><h2 class="product-description__title">Caractéristiques</h2>'
        '<div class="product-description__feature-wrapper"><h5 class="product-description__feature-title">Ingrédients'
        '</h5><div class="product-description__feature-values">Ingrédients : Ingrédients : lait, ferments</div></div>'
        '<div class="product-description__feature-wrapper"><div><h3 class="product-description__feature-title">Origine'
        '</h3><div class="product-description__feature-group-wrapper"><span class="product-description__feature-label">'
        'Pays</span><div class="product-description__feature-values">Pays : France</div></div></div></div>'
        '<div class="product-description__feature-wrapper"><h3 class="product-description__feature-title">Contact</h3>'
        '<div class="product-description__feature-values">ne pas montrer</div></div>'
        "</div></section></div>"
    )

    fiche = parse_product(html, url=URL)

    assert fiche.sections == (
        ProductSection("Ingrédients", (ProductFeature(None, "lait, ferments"),)),
        ProductSection("Origine", (ProductFeature("Pays", "France"),)),
    )


def test_parse_product_page_inconnue_leve_schema_changed():
    with pytest.raises(SchemaChanged):
        parse_product("<html><body>autre chose</body></html>", url=URL)


# --- parsing de la vignette -----------------------------------------------------------------------------------------


def test_parse_product_reference_de_la_vignette(load_fixture):
    assert parse_product_reference(load_fixture("product_fragment.html")) == "C1163407"


def test_parse_product_reference_sans_lien():
    assert parse_product_reference('<article data-id="x"><a href="/ailleurs">x</a></article>') is None


# --- requêtes ------------------------------------------------------------------------------------------------------


def test_product_reference_demande_le_fragment(mock_site, load_fixture):
    route = mock_site.get(f"/product/{PRODUIT}", params={"productWrapperMode": "COLUMN"}).respond(
        200, text=load_fixture("product_fragment.html")
    )

    assert make_http_client().catalog.product_reference(PRODUIT) == "C1163407"

    entetes = route.calls.last.request.headers
    assert entetes["accept"] == "application/crest"
    assert entetes["x-crest-renderer"] == "product-renderer"
    assert entetes["x-requested-with"] == "XMLHttpRequest"


def test_product_reference_identifiant_encode(mock_site):
    route = mock_site.get(url__regex=r"/product/a%2Fb\?").respond(200, text="<article></article>")

    assert make_http_client().catalog.product_reference("a/b") is None
    assert route.called


def test_product_reference_401(mock_site):
    mock_site.get(f"/product/{PRODUIT}").respond(401, text="")
    with pytest.raises(NotAuthenticated):
        make_http_client().catalog.product_reference(PRODUIT)


def test_product_reference_404(mock_site):
    mock_site.get(f"/product/{PRODUIT}").respond(404, text="introuvable")
    with pytest.raises(ApiError) as exc:
        make_http_client().catalog.product_reference(PRODUIT)
    assert exc.value.status == 404


def test_product_reference_redirection_leve_schema_changed(mock_site):
    mock_site.get(f"/product/{PRODUIT}").respond(302, headers={"location": "https://compte.auchan.fr/login"})
    with pytest.raises(SchemaChanged):
        make_http_client().catalog.product_reference(PRODUIT)


def test_detail_suit_la_redirection(mock_site, load_fixture):
    mock_site.get("/pr-C1163407").respond(301, headers={"location": "/prix-bas-filets-de-poulet-blanc/pr-C1163407?x=1"})
    page = mock_site.get("/prix-bas-filets-de-poulet-blanc/pr-C1163407").respond(
        200, text=load_fixture("product_page.html")
    )

    fiche = make_http_client().catalog.detail("C1163407")

    assert page.called
    assert fiche.name == "Filets de poulet blanc"
    assert fiche.url == URL  # adresse finale, sans chaîne de requête
    assert page.calls.last.request.headers["accept"].startswith("text/html")


@pytest.mark.parametrize("reference", ["", "c1163407", "C", "C12/../x", "1163407", "C1 ", "C" + "1" * 30])
def test_detail_reference_invalide_sans_requete(mock_site, reference):
    with pytest.raises(ValueError):
        make_http_client().catalog.detail(reference)


def test_detail_401(mock_site):
    mock_site.get("/pr-C1163407").respond(401, text="")
    with pytest.raises(NotAuthenticated):
        make_http_client().catalog.detail("C1163407")


def test_detail_404(mock_site):
    mock_site.get("/pr-C1163407").respond(404, text="introuvable")
    with pytest.raises(ApiError) as exc:
        make_http_client().catalog.detail("C1163407")
    assert exc.value.status == 404


def test_detail_redirige_vers_la_connexion(mock_site):
    mock_site.get("/pr-C1163407").respond(302, headers={"location": "https://compte.auchan.fr/login"})
    with respx.mock(assert_all_called=True, assert_all_mocked=True) as hors_site:
        hors_site.get("https://compte.auchan.fr/login").respond(200, text="<html>connexion</html>")
        with pytest.raises(NotAuthenticated):
            make_http_client().catalog.detail("C1163407")


def test_detail_page_inconnue(mock_site):
    mock_site.get("/pr-C1163407").respond(200, text="<html><body>maintenance</body></html>")
    with pytest.raises(SchemaChanged):
        make_http_client().catalog.detail("C1163407")


# --- fixtures -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("fichier", ["product_page.html", "product_fragment.html"])
def test_fixtures_fiche_produit_anonymisees(load_fixture, fichier):
    html = load_fixture(fichier)
    # Aucune adresse e-mail, sauf l'adresse neutre qui remplace celle du service consommateurs d'Auchan.
    assert set(re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", html)) <= {"service-client@exemple.invalid"}
    assert "apiKey" not in html
    # Ni en-tête du site (drive, prénom du bouton du compte), ni numéro de carte.
    assert "context-header" not in html
    assert "header__account" not in html
    # (les identifiants d'images du CDN, « A0220130528000646937PRIMARY », sont des données du catalogue)
    sans_images = re.sub(r"cdn\.auchan\.fr/media/\w+/", "", html)
    assert not re.search(r"(?<!\d)\d{16,19}(?!\d)", sans_images)
    # Téléphone du service consommateurs neutralisé.
    assert not re.search(r"0[1-9](?:\.\d\d){4}", html)
