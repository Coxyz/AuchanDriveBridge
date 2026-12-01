"""Listes de courses du compte : index, produits d'une liste (fixtures anonymisées) et `ListsApi` (respx)."""

import urllib.parse

import pytest
import respx

from custom_components.auchan_drive.core.errors import ApiError, NotAuthenticated, SchemaChanged
from custom_components.auchan_drive.core.models import Money, ShoppingList
from custom_components.auchan_drive.core.parsing.lists import parse_list_products, parse_lists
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
