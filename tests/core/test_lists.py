"""Listes de courses du compte : index, produits d'une liste (fixtures anonymisées) et `ListsApi` (respx)."""

import re
import urllib.parse

import pytest
import respx

from custom_components.auchan_drive.core.errors import ApiError, NotAuthenticated, SchemaChanged
from custom_components.auchan_drive.core.models import Money, ShoppingList
from custom_components.auchan_drive.core.parsing.lists import (
    parse_frequent_fragment,
    parse_frequent_page,
    parse_list_products,
    parse_lists,
)
from tests.fakes import make_http_client

LISTE = "00000000-0000-4000-8000-000000000001"


def test_lists_index(mock_site, load_fixture):
    mock_site.get("/client/mes-listes-de-courses").respond(200, text=load_fixture("list_index.html"))

    assert make_http_client().lists.lists() == [ShoppingList(list_id=LISTE, name="Favoris")]


def test_list_products(mock_site, load_fixture):
    mock_site.get(f"/client/mes-listes-de-courses/{LISTE}").respond(200, text=load_fixture("list_favoris.html"))

    produits = make_http_client().lists.products(LISTE)

    assert len(produits) == 9
    assert len({p.product_id for p in produits}) == 9
    p = produits[0]
    assert p.product_id == "f71f5e6a-8ecd-4323-8c79-677b450d73e4"
    assert p.offer_id == "a5e6fbfc-1393-56ab-9de1-621cbd70ccb5"
    assert p.brand == "COCA-COLA ZÉRO"
    assert p.name == "Boisson gazeuse aux extraits végétaux sans sucres boîtes slim"
    assert p.packaging == "20x33cl"
    assert p.price == Money(999, "EUR")
    assert p.reference == "C1394055"
    # La vignette commence par un pictogramme (PICTOSTEP…) : seule l'image PRIMARY est la photo.
    assert p.image == "https://cdn.auchan.fr/media/P02000000000ZXOPRIMARY_0x0/B2CD/"
    assert all(q.image and "PRIMARY" in q.image for q in produits)
    assert all(q.offer_id for q in produits)


def test_list_products_seulement_les_vignettes_de_la_liste():
    html = (
        '<main class="wishlist__content">'
        '<article itemtype="http://schema.org/Product" data-id="a" data-list="shopping_list_detail">'
        '<p class="product-thumbnail__description">Lait</p></article>'
        '<article itemtype="http://schema.org/Product" data-id="b" data-list="suggestions">'
        '<p class="product-thumbnail__description">Suggestion</p></article>'
        "</main>"
    )
    assert [p.product_id for p in parse_list_products(html)] == ["a"]


def test_list_vide_reconnue():
    assert parse_list_products('<main class="wishlist__content"><div></div></main>') == []


def test_list_page_inconnue_leve_schema_changed():
    with pytest.raises(SchemaChanged):
        parse_list_products("<html><body>autre chose</body></html>")
    with pytest.raises(SchemaChanged):
        parse_lists("<html><body>autre chose</body></html>")


def test_lists_index_sans_liste():
    html = '<div class="shoppingList"><div class="shoppingList__lists" id="shoppingLists"></div></div>'
    assert parse_lists(html) == []


def test_list_redirige_vers_connexion(mock_site):
    mock_site.get("/client/mes-listes-de-courses").respond(302, headers={"location": "https://compte.auchan.fr/login"})
    with respx.mock(assert_all_called=True, assert_all_mocked=True) as hors_site:
        hors_site.get("https://compte.auchan.fr/login").respond(200, text="<html>connexion</html>")
        with pytest.raises(NotAuthenticated):
            make_http_client().lists.lists()


PRODUIT = "11111111-2222-3333-4444-555555555555"


def test_ajouter_un_produit_a_une_liste(mock_site):
    route = mock_site.post("/wishlist/ajax/list-add-item/").respond(200, json={"ok": True})

    assert make_http_client().lists.add_product(LISTE, PRODUIT) is None

    requete = route.calls.last.request
    # Envoi du formulaire `formAddToList` du site, en AJAX.
    assert requete.headers["content-type"] == "application/x-www-form-urlencoded"
    assert requete.headers["x-requested-with"] == "XMLHttpRequest"
    assert urllib.parse.parse_qs(requete.content.decode()) == {"productId": [PRODUIT], "wishlistId": [LISTE]}


def test_ajouter_un_produit_reponse_html_toleree(mock_site):
    # Format de la réponse inconnu : tout 2xx est un succès, corps HTML ou vide compris.
    mock_site.post("/wishlist/ajax/list-add-item/").respond(200, text="<div>Ajouté à la liste</div>")

    make_http_client().lists.add_product(LISTE, PRODUIT)


def test_ajouter_un_produit_redirection_non_comptee_comme_succes(mock_site):
    mock_site.post("/wishlist/ajax/list-add-item/").respond(302, headers={"location": "/"})

    with pytest.raises(SchemaChanged):
        make_http_client().lists.add_product(LISTE, PRODUIT)


def test_ajouter_un_produit_session_perdue(mock_site):
    mock_site.post("/wishlist/ajax/list-add-item/").respond(401, json={"message": "connexion requise"})

    with pytest.raises(NotAuthenticated):
        make_http_client().lists.add_product(LISTE, PRODUIT)


def test_ajouter_un_produit_erreur_du_site(mock_site):
    mock_site.post("/wishlist/ajax/list-add-item/").respond(500, text="<html>erreur</html>")

    with pytest.raises(ApiError) as info:
        make_http_client().lists.add_product(LISTE, PRODUIT)
    assert info.value.status == 500


def test_list_produits_redirige_vers_connexion(mock_site):
    mock_site.get(f"/client/mes-listes-de-courses/{LISTE}").respond(
        302, headers={"location": "https://compte.auchan.fr/login"}
    )
    with respx.mock(assert_all_called=True, assert_all_mocked=True) as hors_site:
        hors_site.get("https://compte.auchan.fr/login").respond(200, text="<html>connexion</html>")
        with pytest.raises(NotAuthenticated):
            make_http_client().lists.products(LISTE)


# --- « Mes produits préférés » (automatique, fixtures synthétiques) --------------------------------------------------

P0 = "f71f5e6a-8ecd-4323-8c79-677b450d73e4"  # vignettes de list_favoris.html
P1 = "01f44581-52d2-4206-99eb-b35eb6b28a4c"
P2 = "253b8485-2938-49c0-bca3-b31f08d4243f"
P3 = "1e52de00-1231-4544-833c-d06a5c88f64c"
ZERO = "00000000-0000-0000-0000-000000000000"
CONTEXTES = f"GROCERY--{ZERO}__PICK_UP,ONLINE,STORE--{ZERO}__PICK_UP__SELF"


def test_frequent_page_produits_categories_et_contextes(load_fixture):
    produits, categories, contextes = parse_frequent_page(load_fixture("frequent_page.html"))

    # Seules les vignettes `frequent_products` : la suggestion sans `data-list` est ignorée.
    assert [p.product_id for p in produits] == [P0, P1]
    assert produits[0].offer_id == "a5e6fbfc-1393-56ab-9de1-621cbd70ccb5"
    assert categories == ["n06", "n1203"]
    assert contextes == CONTEXTES


def test_frequent_page_vide(load_fixture):
    assert parse_frequent_page(load_fixture("frequent_vide.html")) == ([], [], CONTEXTES)


def test_frequent_page_inconnue_leve_schema_changed():
    with pytest.raises(SchemaChanged):
        parse_frequent_page("<html><body>autre chose</body></html>")


def test_frequent_fragment(load_fixture):
    assert [p.product_id for p in parse_frequent_fragment(load_fixture("frequent_category.html"))] == [P2, P3, P0]


def test_frequent_fragment_sans_produit():
    assert parse_frequent_fragment("<div></div>") == []


def test_frequent_products_page_puis_categories(mock_site, load_fixture):
    mock_site.get("/client/mes-produits-preferes").respond(200, text=load_fixture("frequent_page.html"))
    n06 = mock_site.get("/wishlist/ajax/category/n06").respond(200, text=load_fixture("frequent_category.html"))
    n1203 = mock_site.get("/wishlist/ajax/category/n1203").respond(
        200,
        text=(
            '<article itemtype="http://schema.org/Product" data-id="p-n1203" data-list="frequent_products">'
            '<p class="product-thumbnail__description">Pain</p></article>'
        ),
    )

    produits = make_http_client().lists.frequent_products()

    # Page d'abord, puis chaque catégorie dans l'ordre de la page ; doublons écartés (premier gardé).
    assert [p.product_id for p in produits] == [P0, P1, P2, P3, "p-n1203"]
    chemins = [c.request.url.path for c in mock_site.calls]
    assert chemins == ["/client/mes-produits-preferes", "/wishlist/ajax/category/n06", "/wishlist/ajax/category/n1203"]
    for route in (n06, n1203):
        requete = route.calls.last.request
        assert requete.headers["accept"] == "application/crest"
        assert requete.headers["x-crest-renderer"] == "wishlist-renderer"
        assert requete.headers["x-requested-with"] == "XMLHttpRequest"
        assert urllib.parse.parse_qs(requete.url.query.decode()) == {"activeContexts": [CONTEXTES], "newFav": ["true"]}


def test_frequent_products_page_vide_aucune_categorie(mock_site, load_fixture):
    mock_site.get("/client/mes-produits-preferes").respond(200, text=load_fixture("frequent_vide.html"))

    assert make_http_client().lists.frequent_products() == []
    assert len(mock_site.calls) == 1


def test_frequent_products_categories_sans_contextes(mock_site, load_fixture):
    page = load_fixture("frequent_page.html").replace("data-x-cms-active-contexts", "data-autre")
    mock_site.get("/client/mes-produits-preferes").respond(200, text=page)

    with pytest.raises(SchemaChanged):
        make_http_client().lists.frequent_products()
    assert len(mock_site.calls) == 1


def test_frequent_products_page_inconnue(mock_site):
    mock_site.get("/client/mes-produits-preferes").respond(200, text="<html><body>autre chose</body></html>")

    with pytest.raises(SchemaChanged):
        make_http_client().lists.frequent_products()


@pytest.mark.parametrize(("statut", "erreur"), [(401, NotAuthenticated), (400, ApiError), (500, ApiError)])
def test_frequent_products_erreur_d_une_categorie(mock_site, load_fixture, statut, erreur):
    mock_site.get("/client/mes-produits-preferes").respond(200, text=load_fixture("frequent_page.html"))
    mock_site.get("/wishlist/ajax/category/n06").respond(statut, text="Bad request")

    with pytest.raises(erreur):
        make_http_client().lists.frequent_products()
    assert len(mock_site.calls) == 2  # rien après la catégorie en erreur


def test_frequent_products_categorie_encodee_dans_le_chemin(mock_site, load_fixture):
    page = load_fixture("frequent_page.html").replace('data-category-id="n06"', 'data-category-id="../x?y"')
    mock_site.get("/client/mes-produits-preferes").respond(200, text=page)
    route = mock_site.get(url__regex=r"/wishlist/ajax/category/\.\.%2Fx%3Fy\?").respond(200, text="<div></div>")
    mock_site.get("/wishlist/ajax/category/n1203").respond(200, text="<div></div>")

    assert [p.product_id for p in make_http_client().lists.frequent_products()] == [P0, P1]
    assert route.called


def test_frequent_products_redirige_vers_connexion(mock_site):
    mock_site.get("/client/mes-produits-preferes").respond(302, headers={"location": "https://compte.auchan.fr/login"})
    with respx.mock(assert_all_called=True, assert_all_mocked=True) as hors_site:
        hors_site.get("https://compte.auchan.fr/login").respond(200, text="<html>connexion</html>")
        with pytest.raises(NotAuthenticated):
            make_http_client().lists.frequent_products()


@pytest.mark.parametrize("fichier", ["frequent_page.html", "frequent_category.html", "frequent_vide.html"])
def test_fixtures_produits_preferes_synthetiques(load_fixture, fichier):
    html = load_fixture(fichier)
    assert "SYNTHÉTIQUE" in html
    # Drive de l'en-tête (pages) : jamais celui du compte.
    entete = re.findall(r'class="context-header__pos"[^>]*>([^<]*)<', html)
    assert all(nom.strip() == "Auchan Drive Exemple" for nom in entete)
    assert bool(entete) is fichier.endswith(("_page.html", "_vide.html"))
    # Contextes du drive : identifiants nuls seulement.
    for contextes in re.findall(r'data-x-cms-active-contexts="([^"]*)"', html):
        assert contextes == CONTEXTES
    assert "a-headerMenuBtn" not in html
    assert not re.search(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", html)
    assert "apiKey" not in html
    # Produits du catalogue public, repris de list_favoris.html (compte `dev`).
    favoris = set(re.findall(r'data-id="([^"]*)"', load_fixture("list_favoris.html")))
    assert set(re.findall(r'data-id="([^"]*)"', html)) <= favoris
