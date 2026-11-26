"""Tests de `CartApi` (sous-API panier de l'adaptateur), HTTP simulé par respx."""

import json

from auchan_drive.auchan.cart import CartItemUpdate
from auchan_drive.auchan.parsing import parse_cart
from tests.fakes import json_response, make_http_client

LAIT_ID = "fe940762-4d98-46f6-b193-b7e7dd6ba000"
LAIT_OFFER_ID = "03de7d5c-e479-5b05-8e60-2f4035b2636a"
UHT_ID = "2195be55-0125-4266-9da4-360388afa760"
UHT_OFFER_ID = "b132c8db-1f19-56d3-95ef-a9fb559cc7b8"
UHT_LINE_ID = "9684ccb4-a557-420b-bb93-2df1a51b9b46"
SELLER_ID = "e1a0de16-2bb7-4e30-b1df-934257217798"


def test_update_envoie_plusieurs_items(tmp_path, mock_site, load_fixture):
    panier = parse_cart(json.loads(load_fixture("cart.json")))
    update = mock_site.post("/cart/update").mock(return_value=json_response(load_fixture("cart.json")))
    client = make_http_client(tmp_path)

    nouveau = client.cart.update(
        panier,
        [
            CartItemUpdate(LAIT_ID, LAIT_OFFER_ID, 2, None),
            CartItemUpdate(UHT_ID, UHT_OFFER_ID, 0, UHT_LINE_ID),
        ],
        SELLER_ID,
    )

    assert update.call_count == 1
    corps = json.loads(update.calls.last.request.content)
    assert corps["cartId"] == panier.cart_id
    assert corps["items"] == [
        {
            "productId": LAIT_ID,
            "offerId": LAIT_OFFER_ID,
            "sellerType": "GROCERY",
            "desiredQuantity": 2,
            "desiredType": "DEFAULT",
            "sellerId": SELLER_ID,
        },
        {
            "productId": UHT_ID,
            "offerId": UHT_OFFER_ID,
            "sellerType": "GROCERY",
            "desiredQuantity": 0,
            "desiredType": "DEFAULT",
            "sellerId": SELLER_ID,
            "id": UHT_LINE_ID,
        },
    ]
    assert nouveau.cart_id == panier.cart_id
    assert client.cart.last_raw == json.loads(load_fixture("cart.json"))


def test_update_sans_item_n_envoie_rien(tmp_path, mock_site, load_fixture):
    panier = parse_cart(json.loads(load_fixture("cart.json")))
    client = make_http_client(tmp_path)

    assert client.cart.update(panier, [], SELLER_ID) is panier
    assert mock_site.calls.call_count == 0
    assert client.transport.request_count == 0


def test_get_garde_la_reponse_brute(tmp_path, mock_site, load_fixture):
    mock_site.get("/auth/user-info").respond(200, json=json.loads(load_fixture("user_info.json")))
    mock_site.get("/cart").mock(return_value=json_response(load_fixture("cart.json")))
    client = make_http_client(tmp_path)

    assert client.cart.last_raw is None
    panier = client.cart.get()

    assert len(panier.lines) == 2
    assert client.cart.last_raw == json.loads(load_fixture("cart.json"))
