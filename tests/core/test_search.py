"""Recherche de produits : parsing des vignettes (fixtures anonymisées) et `CatalogApi.search` (respx)."""

import re

import pytest
import respx

from custom_components.auchan_drive.core.errors import ApiError, NotAuthenticated, SchemaChanged
from custom_components.auchan_drive.core.models import Money
from custom_components.auchan_drive.core.parsing import parse_search
from tests.fakes import make_http_client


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
    produits = parse_search(load_fixture("search_lait.html"))
    assert all(p.name for p in produits)
    assert "01f1e29d-56c2-1511-bf63-24654a7a99f5" not in {p.product_id for p in produits}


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


def test_parse_search_page_de_recherche_sans_resultat(load_fixture):
    # Page complète (plus de 50 000 caractères) de la recherche, sans aucune vignette : pas une erreur.
    html = load_fixture("search_vide.html")
    assert len(html) > 50_000
    assert parse_search(html) == []


def test_parse_search_html_sans_marqueur_de_recherche_leve_schema_changed():
    with pytest.raises(SchemaChanged):
        parse_search("<html><body>" + "x" * 60_000 + "</body></html>")


def test_parse_search_petite_page_sans_marqueur_leve_schema_changed():
    with pytest.raises(SchemaChanged):
        parse_search("<html></html>")


def test_rechercher_suit_les_301(mock_site, load_fixture):
    mock_site.get("/recherche", params={"text": "lait"}).respond(
        301, headers={"location": "/lait-demi-ecreme/ca-n01010101"}
    )
    page = mock_site.get("/lait-demi-ecreme/ca-n01010101").respond(200, text=load_fixture("search_redirect.html"))

    produits = make_http_client().catalog.search("lait")

    assert page.called
    assert len(produits) == 36
    premier = produits[0]
    assert premier.reference == "C1171534"
    assert premier.name == "Lait demi-écrémé stérilisé UHT"
    assert premier.offer_id == "b54cea3d-e9a0-525a-b2a6-f09029b7fa42"


def test_rechercher_erreur_http_leve_api_error(mock_site):
    mock_site.get("/recherche").respond(500, text="boom")
    with pytest.raises(ApiError) as exc:
        make_http_client().catalog.search("lait")
    assert exc.value.status == 500
    assert exc.value.path == "/recherche"


def test_rechercher_404_leve_api_error(mock_site):
    mock_site.get("/recherche").respond(404, text="introuvable")
    with pytest.raises(ApiError) as exc:
        make_http_client().catalog.search("lait")
    assert exc.value.status == 404


def test_rechercher_401_leve_not_authenticated(mock_site):
    mock_site.get("/recherche").respond(401, text="")
    with pytest.raises(NotAuthenticated):
        make_http_client().catalog.search("lait")


def test_rechercher_redirige_vers_la_connexion_leve_not_authenticated(mock_site):
    mock_site.get("/recherche").respond(302, headers={"location": "https://compte.auchan.fr/login"})
    with respx.mock(assert_all_called=True, assert_all_mocked=True) as hors_site:
        hors_site.get("https://compte.auchan.fr/login").respond(200, text="<html>connexion</html>")
        with pytest.raises(NotAuthenticated):
            make_http_client().catalog.search("lait")


def test_rechercher_hote_voisin_n_est_pas_auchan(mock_site):
    # « https://www.auchan.fr.example.com » commence par « https://www.auchan.fr » : seul l'hôte exact compte.
    mock_site.get("/recherche").respond(302, headers={"location": "https://www.auchan.fr.example.com/recherche"})
    with respx.mock(assert_all_called=True, assert_all_mocked=True) as hors_site:
        hors_site.get("https://www.auchan.fr.example.com/recherche").respond(200, text="<html>ailleurs</html>")
        with pytest.raises(NotAuthenticated):
            make_http_client().catalog.search("lait")


def test_rechercher_redirigee_vers_une_fiche_produit_rend_une_liste_vide(mock_site):
    # Une référence exacte (« C1815434 ») mène droit à la fiche produit : aucune vignette, mais pas une erreur.
    mock_site.get("/recherche", params={"text": "C1815434"}).respond(
        301, headers={"location": "/lactel-vita-vie-lait-12-vitamines/pr-C1815434"}
    )
    fiche = mock_site.get("/lactel-vita-vie-lait-12-vitamines/pr-C1815434").respond(
        200, text="<html><body>fiche produit</body></html>"
    )

    assert make_http_client().catalog.search("C1815434") == []
    assert fiche.called


@pytest.mark.parametrize("fichier", ["search_lait.html", "search_redirect.html", "search_vide.html"])
def test_fixtures_de_recherche_anonymisees(load_fixture, fichier):
    html = load_fixture(fichier)
    # Clé `apiKey` de suivi du site : toujours remplacée par FAUX.
    cles = re.findall(r"""apiKey["']?\s*[:=]\s*["']([^"']*)["']""", html)
    assert cles and set(cles) == {"FAUX"}
    # Drive de l'en-tête : jamais celui du compte.
    entete = re.findall(r'class="context-header__pos"[^>]*>([^<]*)<', html)
    assert all(nom.strip() == "Auchan Drive Exemple" for nom in entete)


def test_rechercher_prend_la_photo_du_produit_pas_un_pictogramme(load_fixture):
    # La vignette du site commence souvent par des pictogrammes (labels, origine) : seule l'image PRIMARY est la photo.
    for name in ("search_lait.html", "search_redirect.html"):
        produits = parse_search(load_fixture(name))
        assert produits
        for p in produits:
            assert p.image is None or "PRIMARY" in p.image, (p.name, p.image)
        assert sum(p.image is not None for p in produits) == len(produits)
