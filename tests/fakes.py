"""Doublures de test : client HTTP aux cookies en mémoire, site simulé par respx, panier en mémoire."""

from __future__ import annotations

import httpx
import pytest
import respx

from custom_components.auchan_drive.core.cart import CartItemUpdate
from custom_components.auchan_drive.core.client import AuchanClient
from custom_components.auchan_drive.core.errors import ApiError
from custom_components.auchan_drive.core.models import Cart, CartLine, Money, StoreContext
from custom_components.auchan_drive.core.transport import BASE_URL, HttpTransport

CAPTCHA_URL = "https://geo.captcha-delivery.com/captcha/?initialCid=FAUX&cid=FAUX&hash=FAUX&t=fe"


@pytest.fixture
def mock_site():
    """Routeur respx : toute requête non déclarée échoue, et toute route déclarée doit servir.

    Enregistrée comme fixture par `tests/conftest.py`.
    """
    with respx.mock(base_url=BASE_URL, assert_all_called=True, assert_all_mocked=True) as router:
        yield router


def json_response(text: str) -> httpx.Response:
    """Réponse 200 JSON dont le corps est le texte tel quel (fixture lue sur disque)."""
    return httpx.Response(200, text=text, headers={"content-type": "application/json"})


class FakeCartApi:
    """Panier en mémoire qui imite `CartApi` (quantités cibles, 0 = retirer).

    - `stock` : quantité réellement servie au plus, par produit (`actual` plafonné, `desired` gardé) ;
    - une mise à jour d'une ligne existante sans son `line_id` lève `ApiError` (comme le site, HTTP 500).
    """

    def __init__(
        self, lines: list[CartLine] | None = None, *, unit_cents: int = 100, stock: dict[str, int] | None = None
    ):
        self.lines = list(lines or [])
        self.version = 1
        self.unit_cents = unit_cents
        self.stock = stock or {}
        self.get_calls = 0
        self.update_calls: list[list[CartItemUpdate]] = []
        self.seller_ids: list[str] = []

    def _cart(self) -> Cart:
        total = sum(line.total.amount for line in self.lines if line.total is not None)
        return Cart("fake-cart", self.version, list(self.lines), Money(total))

    def get(self) -> Cart:
        self.get_calls += 1
        return self._cart()

    def update(self, cart: Cart, items: list[CartItemUpdate], seller_id: str) -> Cart:
        if not items:
            return cart
        self.update_calls.append(list(items))
        self.seller_ids.append(seller_id)
        for item in items:
            existing = next((ln for ln in self.lines if ln.product_id == item.product_id), None)
            if existing is not None and item.line_id != existing.line_id:
                raise ApiError(500, "/cart/update", '{"message":"id de ligne manquant"}')
            self.lines = [ln for ln in self.lines if ln.product_id != item.product_id]
            if item.quantity == 0:
                continue
            actual = min(item.quantity, self.stock.get(item.product_id, item.quantity))
            self.lines.append(
                CartLine(
                    line_id=existing.line_id if existing is not None else f"ligne-{item.product_id}-v{self.version}",
                    product_id=item.product_id,
                    offer_id=item.offer_id,
                    name=item.product_id,
                    brand=None,
                    ean=None,
                    desired=item.quantity,
                    actual=actual,
                    max_qty=None,
                    unit_price=Money(self.unit_cents),
                    total=Money(self.unit_cents * actual),
                )
            )
        self.version += 1
        return self._cart()


class FakeAccountApi:
    def __init__(self, store: StoreContext | None):
        self._store = store
        self.store_calls = 0

    def store(self) -> StoreContext | None:
        self.store_calls += 1
        return self._store


FAKE_STORE = StoreContext("vendeur-test", "0000", "Drive de test", ["PICK_UP"], "")


class FakeAuchanClient:
    """`AuchanClient` en mémoire : `.cart` et `.account` seulement."""

    def __init__(self, cart: FakeCartApi | None = None, store: StoreContext | None = FAKE_STORE):
        self.cart = cart or FakeCartApi()
        self.account = FakeAccountApi(store)


def make_http_client(cookies: list[dict] | None = None) -> AuchanClient:
    """`AuchanClient` sur un `HttpTransport` aux cookies en mémoire.

    Le délai entre requêtes est supprimé par la fixture automatique de `tests/conftest.py`.
    """
    return AuchanClient(HttpTransport(cookies))
