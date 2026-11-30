"""Tests de caractérisation de la façade `AuchanClient`, de `cart_service.set_quantity` et du transport HTTP
(réponses simulées par respx)."""

import json

import pytest
import respx

from custom_components.auchan_drive.core.cart_service import set_quantity
from custom_components.auchan_drive.core.errors import (
    ApiError,
    AuchanError,
    DataDomeChallenge,
    NotAuthenticated,
)
from custom_components.auchan_drive.core.transport import BASE_URL, DEFAULT_UA, get_page
from tests.fakes import CAPTCHA_URL, json_response, make_http_client

BASE = BASE_URL
UHT_ID = "2195be55-0125-4266-9da4-360388afa760"
UHT_OFFER_ID = "6e1dd3c0-06c1-5a1a-8fb7-1b2c5ff0f6c8"  # offre factice : le client ne la valide pas
UHT_LINE_ID = "9684ccb4-a557-420b-bb93-2df1a51b9b46"
SELLER_ID = "e1a0de16-2bb7-4e30-b1df-934257217798"


# ---------- panier ----------


def test_set_quantity_envoie_l_id_de_ligne(mock_site, load_fixture):
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))
    mock_site.get("/cart").mock(return_value=json_response(load_fixture("cart.json")))
    mock_site.get("/journey").mock(return_value=json_response(load_fixture("journey.json")))
    update = mock_site.post("/cart/update").mock(return_value=json_response(load_fixture("cart.json")))

    resultat = set_quantity(make_http_client(), UHT_ID, UHT_OFFER_ID, 3)

    corps = json.loads(update.calls.last.request.content)
    assert corps["cartId"] == "00000000-0000-4000-8000-000000000001"
    assert corps["items"] == [
        {
            "productId": UHT_ID,
            "offerId": UHT_OFFER_ID,
            "sellerType": "GROCERY",
            "desiredQuantity": 3,
            "desiredType": "DEFAULT",
            "sellerId": SELLER_ID,
            "id": UHT_LINE_ID,
        }
    ]
    assert corps["mbaAvailabilityNeeded"] is True  # pas de cookie lark-reservation
    assert update.calls.last.request.headers["content-type"] == "application/json"
    assert resultat.requested == 3
    assert resultat.line.line_id == UHT_LINE_ID


def test_set_quantity_ligne_absente_n_envoie_pas_d_id(mock_site, load_fixture):
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))
    mock_site.get("/cart").mock(return_value=json_response(load_fixture("cart_empty.json")))
    mock_site.get("/journey").mock(return_value=json_response(load_fixture("journey.json")))
    update = mock_site.post("/cart/update").mock(return_value=json_response(load_fixture("cart_empty.json")))

    set_quantity(make_http_client(), UHT_ID, UHT_OFFER_ID, 1)

    item = json.loads(update.calls.last.request.content)["items"][0]
    assert "id" not in item
    assert item["desiredQuantity"] == 1


def test_set_quantity_retrait_d_une_ligne_absente_ne_poste_rien(mock_site, load_fixture):
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))
    mock_site.get("/cart").mock(return_value=json_response(load_fixture("cart_empty.json")))

    resultat = set_quantity(make_http_client(), UHT_ID, UHT_OFFER_ID, 0)

    assert resultat.requested == 0
    assert resultat.line is None


def test_set_quantity_refuse_au_dela_de_12(mock_site):
    client = make_http_client()

    with pytest.raises(AuchanError, match="quantité 13 > 12"):
        set_quantity(client, UHT_ID, UHT_OFFER_ID, 13)

    assert mock_site.calls.call_count == 0


def test_set_quantity_refuse_une_quantite_negative_sans_requete(mock_site):
    with pytest.raises(AuchanError, match="quantité négative"):
        set_quantity(make_http_client(), UHT_ID, UHT_OFFER_ID, -1)
    assert mock_site.calls.call_count == 0


def test_set_quantity_vendeur_connu_ne_lit_pas_le_drive(mock_site, load_fixture):
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))
    mock_site.get("/cart").mock(return_value=json_response(load_fixture("cart.json")))
    update = mock_site.post("/cart/update").mock(return_value=json_response(load_fixture("cart.json")))

    set_quantity(make_http_client(), UHT_ID, UHT_OFFER_ID, 0, seller_id="vendeur-connu")

    item = json.loads(update.calls.last.request.content)["items"][0]
    assert item["sellerId"] == "vendeur-connu"
    assert item["desiredQuantity"] == 0 and item["id"] == UHT_LINE_ID  # retrait : id de la ligne
    assert "/journey" not in [c.request.url.path for c in mock_site.calls]


def test_set_quantity_sans_drive_choisi(mock_site, load_fixture):
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))
    mock_site.get("/cart").mock(return_value=json_response(load_fixture("cart_empty.json")))
    mock_site.get("/journey").respond(200, json={"activeContexts": []})
    with pytest.raises(AuchanError, match="aucun drive"):
        set_quantity(make_http_client(), UHT_ID, UHT_OFFER_ID, 1)


def test_cart_anonyme_envoie_le_cart_id_et_pose_le_cookie(mock_site, load_fixture):
    mock_site.get("/auth/user-info").respond(200, json={"authenticated": False})
    cart = mock_site.get("/cart").mock(return_value=json_response(load_fixture("cart.json")))
    client = make_http_client()

    resultat = client.cart.get()

    # Anonyme : le cookie lark-cart n'existe pas encore, il est posé d'après la réponse (comportement du JS du site).
    assert "cartId" not in dict(cart.calls.last.request.url.params)
    assert client.transport.get_cookie("lark-cart") == resultat.cart_id


# ---------- session ----------


def test_user_info_401_leve_not_authenticated(mock_site):
    mock_site.get("/auth/user-info").respond(401)
    with pytest.raises(NotAuthenticated, match="HTTP 401"):
        make_http_client().session.user_info()


# ---------- DataDome ----------


def test_403_datadome_leve_datadome_challenge(mock_site):
    mock_site.get("/auth/user-info").respond(
        403,
        headers={"x-dd-b": "1", "content-type": "application/json"},
        json={"url": CAPTCHA_URL},
    )
    with pytest.raises(DataDomeChallenge) as exc:
        make_http_client().session.user_info()
    assert exc.value.status == 403
    assert exc.value.url == CAPTCHA_URL
    assert "captcha" not in str(exc.value)  # le lien porte l'identifiant DataDome : jamais dans le message


def test_429_datadome_avec_page_html_extrait_le_lien_captcha(mock_site):
    page = f'<html><script>var dd={{}}</script><iframe src="{CAPTCHA_URL}"></iframe></html>'
    mock_site.get("/cart").respond(429, text=page)
    with pytest.raises(DataDomeChallenge) as exc:
        make_http_client().transport.request("GET", "/cart")
    assert exc.value.status == 429
    assert exc.value.url == CAPTCHA_URL


def test_403_sans_marque_datadome_reste_une_erreur_api(mock_site):
    mock_site.get("/auth/user-info").respond(403, text="interdit")
    with pytest.raises(ApiError) as exc:
        make_http_client().session.user_info()
    assert exc.value.status == 403


def test_en_tete_x_datadome_protected_n_est_pas_un_blocage(mock_site):
    mock_site.get("/auth/user-info").respond(200, headers={"x-datadome": "protected"}, json={"authenticated": False})
    assert make_http_client().session.user_info() == {"authenticated": False}


# ---------- transport : en-têtes et cookies ----------


def test_requete_json_envoie_les_en_tetes_ajax(mock_site):
    route = mock_site.get("/auth/user-info").respond(200, json={"authenticated": False})
    make_http_client().session.user_info()
    en_tetes = route.calls.last.request.headers
    assert en_tetes["accept"] == "application/json"
    assert en_tetes["x-requested-with"] == "XMLHttpRequest"
    assert en_tetes["user-agent"] == DEFAULT_UA
    assert en_tetes["accept-language"].startswith("fr-FR")


def test_cookies_envoyes_puis_exportes(mock_site):
    cookie = {"name": "connect.sid", "value": "FAUX-SID", "domain": ".auchan.fr", "path": "/", "expires": 4102444800}
    route = mock_site.get("/auth/user-info").respond(200, json={"authenticated": False})
    client = make_http_client([cookie])

    client.session.user_info()
    client.transport.set_cookie("lark-cart", "abc")

    assert "connect.sid=FAUX-SID" in route.calls.last.request.headers["cookie"]
    exportes = {c["name"]: c["value"] for c in client.transport.export_cookies()}
    assert exportes == {"connect.sid": "FAUX-SID", "lark-cart": "abc"}
    client.transport.close()


def test_page_redirigee_vers_un_hote_voisin_est_hors_site(mock_site):
    # « https://www.auchan.fr.example.com » commence par « https://www.auchan.fr » : seul l'hôte exact compte.
    mock_site.get("/fidelite/accueil").respond(302, headers={"location": "https://www.auchan.fr.example.com/x"})
    with respx.mock(assert_all_called=True, assert_all_mocked=True) as hors_site:
        hors_site.get("https://www.auchan.fr.example.com/x").respond(200, text="<html>ailleurs</html>")
        with pytest.raises(NotAuthenticated):
            get_page(make_http_client().transport, "/fidelite/accueil")
