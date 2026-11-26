"""Tests de caractérisation de `AuchanClient` et du transport HTTP (réponses simulées par respx)."""

import json

import httpx
import pytest
import respx

from auchan_drive import config
from auchan_drive.domain.errors import ApiError, AuchanError, DataDomeChallenge, NotAuthenticated, SchemaChanged
from tests.fakes import make_http_client

BASE = config.BASE_URL
UHT_ID = "2195be55-0125-4266-9da4-360388afa760"
UHT_OFFER_ID = "6e1dd3c0-06c1-5a1a-8fb7-1b2c5ff0f6c8"  # offre factice : le client ne la valide pas
UHT_LINE_ID = "9684ccb4-a557-420b-bb93-2df1a51b9b46"
SELLER_ID = "e1a0de16-2bb7-4e30-b1df-934257217798"
CAPTCHA_URL = "https://geo.captcha-delivery.com/captcha/?initialCid=FAUX&cid=FAUX&hash=FAUX&t=fe"


@pytest.fixture
def mock_site():
    """Routeur respx : toute requête non déclarée échoue, et toute route déclarée doit servir."""
    with respx.mock(base_url=BASE, assert_all_called=True, assert_all_mocked=True) as router:
        yield router


def _postmessage(authenticated: bool) -> str:
    """Page renvoyée par /auth/silent-check-sso : le résultat du SSO passe par postMessage."""
    return (
        "<html><body><script>parent.postMessage("
        f'{{"authenticated":{str(authenticated).lower()},"source":"silent-check-sso"}}, "{BASE}");'
        "</script></body></html>"
    )


def _json_response(text: str) -> httpx.Response:
    return httpx.Response(200, text=text, headers={"content-type": "application/json"})


# ---------- recherche ----------


def test_search_suit_les_301(tmp_path, mock_site, load_fixture):
    mock_site.get("/recherche", params={"text": "lait"}).respond(
        301, headers={"location": "/lait-demi-ecreme/ca-n01010101"}
    )
    page = mock_site.get("/lait-demi-ecreme/ca-n01010101").respond(200, text=load_fixture("search_redirect.html"))

    produits = make_http_client(tmp_path).search("lait")

    assert page.called
    assert len(produits) == 36
    premier = produits[0]
    assert premier.reference == "C1171534"
    assert premier.name == "Lait demi-écrémé stérilisé UHT"
    assert premier.offer_id == "b54cea3d-e9a0-525a-b2a6-f09029b7fa42"


def test_search_erreur_http_leve_api_error(tmp_path, mock_site):
    mock_site.get("/recherche").respond(500, text="boom")
    with pytest.raises(ApiError) as exc:
        make_http_client(tmp_path).search("lait")
    assert exc.value.status == 500
    assert exc.value.path == "/recherche"


# ---------- panier ----------


def test_set_quantity_envoie_l_id_de_ligne(tmp_path, mock_site, load_fixture):
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))
    mock_site.get("/cart").mock(return_value=_json_response(load_fixture("cart.json")))
    mock_site.get("/journey").mock(return_value=_json_response(load_fixture("journey.json")))
    update = mock_site.post("/cart/update").mock(return_value=_json_response(load_fixture("cart.json")))

    resultat = make_http_client(tmp_path).set_quantity(UHT_ID, UHT_OFFER_ID, 3)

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


def test_set_quantity_ligne_absente_n_envoie_pas_d_id(tmp_path, mock_site, load_fixture):
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))
    mock_site.get("/cart").mock(return_value=_json_response(load_fixture("cart_empty.json")))
    mock_site.get("/journey").mock(return_value=_json_response(load_fixture("journey.json")))
    update = mock_site.post("/cart/update").mock(return_value=_json_response(load_fixture("cart_empty.json")))

    make_http_client(tmp_path).set_quantity(UHT_ID, UHT_OFFER_ID, 1)

    item = json.loads(update.calls.last.request.content)["items"][0]
    assert "id" not in item
    assert item["desiredQuantity"] == 1


def test_set_quantity_retrait_d_une_ligne_absente_ne_poste_rien(tmp_path, mock_site, load_fixture):
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))
    mock_site.get("/cart").mock(return_value=_json_response(load_fixture("cart_empty.json")))

    resultat = make_http_client(tmp_path).set_quantity(UHT_ID, UHT_OFFER_ID, 0)

    assert resultat.requested == 0
    assert resultat.line is None


def test_set_quantity_refuse_au_dela_de_12(tmp_path, mock_site):
    client = make_http_client(tmp_path)

    with pytest.raises(AuchanError, match="quantité 13 > 12"):
        client.set_quantity(UHT_ID, UHT_OFFER_ID, 13)

    assert mock_site.calls.call_count == 0
    assert client.t.request_count == 0


def test_set_quantity_refuse_une_quantite_negative_sans_requete(tmp_path, mock_site):
    with pytest.raises(AuchanError, match="quantité négative"):
        make_http_client(tmp_path).set_quantity(UHT_ID, UHT_OFFER_ID, -1)
    assert mock_site.calls.call_count == 0


def test_cart_anonyme_envoie_le_cart_id_et_pose_le_cookie(tmp_path, mock_site, load_fixture):
    mock_site.get("/auth/user-info").respond(200, json={"authenticated": False})
    cart = mock_site.get("/cart").mock(return_value=_json_response(load_fixture("cart.json")))
    client = make_http_client(tmp_path)

    resultat = client.cart()

    # Anonyme : le cookie lark-cart n'existe pas encore, il est posé d'après la réponse (comportement du JS du site).
    assert "cartId" not in dict(cart.calls.last.request.url.params)
    assert client.t.get_cookie("lark-cart") == resultat.cart_id


# ---------- session ----------


def test_ensure_session_deja_connecte(tmp_path, mock_site, load_fixture):
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))
    info = make_http_client(tmp_path).ensure_session()
    assert info["authenticated"] is True


def test_ensure_session_renouvelle_via_le_sso_silencieux(tmp_path, mock_site, load_fixture):
    connecte = json.loads(load_fixture("user_info.json"))
    mock_site.get("/auth/user-info").mock(
        side_effect=[
            httpx.Response(200, json={"authenticated": False}),
            httpx.Response(200, json=connecte),
        ]
    )
    sso = mock_site.get("/auth/silent-check-sso").respond(200, text=_postmessage(True))

    info = make_http_client(tmp_path).ensure_session()

    assert sso.called
    assert info["authenticated"] is True


def test_ensure_session_renouvelle_puis_echoue(tmp_path):
    """Chaîne réelle du SSO silencieux : site → Keycloak (prompt=none) → retour au site avec une erreur."""
    keycloak = "https://compte.auchan.fr/auth/realms/auchan/protocol/openid-connect/auth"
    with respx.mock(assert_all_called=True, assert_all_mocked=True) as router:
        router.get(f"{BASE}/auth/user-info").respond(200, json={"authenticated": False})
        router.get(f"{BASE}/auth/silent-check-sso").respond(302, headers={"location": f"{keycloak}?prompt=none"})
        router.get(keycloak).respond(302, headers={"location": f"{BASE}/auth/silent-callback?error=login_required"})
        router.get(f"{BASE}/auth/silent-callback").respond(200, text=_postmessage(False))

        with pytest.raises(NotAuthenticated, match="renouvellement silencieux refusé"):
            make_http_client(tmp_path).ensure_session()

        assert router.calls.call_count == 4  # user-info, sso, Keycloak, retour : pas de seconde lecture de user-info


def test_ensure_session_sso_reussi_mais_toujours_anonyme(tmp_path, mock_site):
    mock_site.get("/auth/user-info").respond(200, json={"authenticated": False})
    mock_site.get("/auth/silent-check-sso").respond(200, text=_postmessage(True))

    with pytest.raises(NotAuthenticated):
        make_http_client(tmp_path).ensure_session()


def test_ensure_session_sans_exiger_la_connexion(tmp_path, mock_site):
    mock_site.get("/auth/user-info").respond(200, json={"authenticated": False})
    info = make_http_client(tmp_path).ensure_session(require_auth=False)
    assert info == {"authenticated": False}


def test_refresh_session_reponse_inattendue_leve_schema_changed(tmp_path, mock_site):
    mock_site.get("/auth/silent-check-sso").respond(200, text="<html>rien d'utile</html>")
    with pytest.raises(SchemaChanged, match="réponse inattendue"):
        make_http_client(tmp_path).refresh_session()


def test_user_info_401_leve_not_authenticated(tmp_path, mock_site):
    mock_site.get("/auth/user-info").respond(401)
    with pytest.raises(NotAuthenticated, match="HTTP 401"):
        make_http_client(tmp_path).user_info()


# ---------- DataDome ----------


def test_403_datadome_leve_datadome_challenge(tmp_path, mock_site):
    mock_site.get("/auth/user-info").respond(
        403,
        headers={"x-dd-b": "1", "content-type": "application/json"},
        json={"url": CAPTCHA_URL},
    )
    with pytest.raises(DataDomeChallenge) as exc:
        make_http_client(tmp_path).user_info()
    assert exc.value.status == 403
    assert exc.value.url == CAPTCHA_URL
    assert CAPTCHA_URL in str(exc.value)


def test_429_datadome_avec_page_html_extrait_le_lien_captcha(tmp_path, mock_site):
    page = f'<html><script>var dd={{}}</script><iframe src="{CAPTCHA_URL}"></iframe></html>'
    mock_site.get("/cart").respond(429, text=page)
    with pytest.raises(DataDomeChallenge) as exc:
        make_http_client(tmp_path).t.request("GET", "/cart")
    assert exc.value.status == 429
    assert exc.value.url == CAPTCHA_URL


def test_403_sans_marque_datadome_reste_une_erreur_api(tmp_path, mock_site):
    mock_site.get("/auth/user-info").respond(403, text="interdit")
    with pytest.raises(ApiError) as exc:
        make_http_client(tmp_path).user_info()
    assert exc.value.status == 403


def test_en_tete_x_datadome_protected_n_est_pas_un_blocage(tmp_path, mock_site):
    mock_site.get("/auth/user-info").respond(200, headers={"x-datadome": "protected"}, json={"authenticated": False})
    assert make_http_client(tmp_path).user_info() == {"authenticated": False}


# ---------- transport : en-têtes et cookies ----------


def test_requete_json_envoie_les_en_tetes_ajax(tmp_path, mock_site):
    route = mock_site.get("/auth/user-info").respond(200, json={"authenticated": False})
    make_http_client(tmp_path).user_info()
    en_tetes = route.calls.last.request.headers
    assert en_tetes["accept"] == "application/json"
    assert en_tetes["x-requested-with"] == "XMLHttpRequest"
    assert en_tetes["user-agent"] == config.DEFAULT_UA
    assert en_tetes["accept-language"].startswith("fr-FR")


def test_cookies_du_profil_charges_puis_sauvegardes(tmp_path, mock_site):
    stockage = tmp_path / "test.storage.json"
    stockage.write_text(
        json.dumps(
            {
                "cookies": [
                    {
                        "name": "connect.sid",
                        "value": "FAUX-SID",
                        "domain": ".auchan.fr",
                        "path": "/",
                        "expires": 4102444800,
                        "httpOnly": True,
                        "secure": True,
                    }
                ],
                "origins": [],
            }
        ),
        encoding="utf-8",
    )
    route = mock_site.get("/auth/user-info").respond(200, json={"authenticated": False})
    client = make_http_client(tmp_path)

    client.user_info()
    client.t.set_cookie("lark-cart", "abc")
    client.t.close()

    assert "connect.sid=FAUX-SID" in route.calls.last.request.headers["cookie"]
    enregistres = {c["name"]: c["value"] for c in json.loads(stockage.read_text(encoding="utf-8"))["cookies"]}
    assert enregistres == {"connect.sid": "FAUX-SID", "lark-cart": "abc"}
    assert oct(stockage.stat().st_mode & 0o777) == "0o600"
