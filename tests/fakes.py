"""Doublures de test : client HTTP sur un profil temporaire, site simulé par respx."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
import respx

from auchan_drive import config
from auchan_drive.auchan.cart import CartItemUpdate
from auchan_drive.auchan.client import AuchanClient
from auchan_drive.auchan.transport import HttpTransport
from auchan_drive.domain.errors import ApiError, NotAuthenticated
from auchan_drive.domain.models import Cart, CartLine, FavoriteShelf, Money, Product, StoreContext

CAPTCHA_URL = "https://geo.captcha-delivery.com/captcha/?initialCid=FAUX&cid=FAUX&hash=FAUX&t=fe"


@pytest.fixture
def mock_site():
    """Routeur respx : toute requête non déclarée échoue, et toute route déclarée doit servir.

    Enregistrée comme fixture par `tests/conftest.py`.
    """
    with respx.mock(base_url=config.BASE_URL, assert_all_called=True, assert_all_mocked=True) as router:
        yield router


def json_response(text: str) -> httpx.Response:
    """Réponse 200 JSON dont le corps est le texte tel quel (fixture lue sur disque)."""
    return httpx.Response(200, text=text, headers={"content-type": "application/json"})


class FakeCartApi:
    """Panier en mémoire qui imite `CartApi` (quantités cibles, 0 = retirer).

    - `stock` : quantité réellement servie au plus, par produit (`actual` plafonné, `desired` gardé) ;
    - `fail_batch` : un appel à plusieurs items lève `ApiError` ; `partial_batch` = nombre d'items du lot
      appliqués avant l'erreur (0 : rien), `on_batch_fail(fake)` est appelé juste avant de lever ;
    - `fail_products` : un appel qui contient ce produit lève `ApiError` avec ce code Auchan, ou une
      panne serveur sans code (HTTP 503) si la valeur est None ;
    - `expire_on_update` : la prochaine écriture lève `NotAuthenticated` (session expirée en cours de tâche) ;
      `expire_forever` : toutes les écritures la lèvent ;
    - `update_error` : exception levée par toute écriture (ex. `ApiError(403)`, `NetworkError`).
    """

    def __init__(
        self,
        lines: list[CartLine] | None = None,
        *,
        unit_cents: int = 100,
        stock: dict[str, int] | None = None,
        fail_batch: bool = False,
        partial_batch: int = 0,
        on_batch_fail: Callable[[FakeCartApi], None] | None = None,
        fail_products: dict[str, str | None] | None = None,
    ):
        self.lines = list(lines or [])
        self.version = 1
        self.unit_cents = unit_cents
        self.stock = stock or {}
        self.fail_batch = fail_batch
        self.partial_batch = partial_batch
        self.on_batch_fail = on_batch_fail
        self.fail_products = fail_products or {}
        self.expire_on_update = False
        self.expire_forever = False
        self.update_error: Exception | None = None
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
        if self.expire_on_update or self.expire_forever:
            self.expire_on_update = False
            raise NotAuthenticated("/cart/update : connexion requise (HTTP 401)")
        if self.update_error is not None:
            raise self.update_error
        self.update_calls.append(list(items))
        self.seller_ids.append(seller_id)
        if self.fail_batch and len(items) > 1:
            self._apply(items[: self.partial_batch])
            if self.on_batch_fail is not None:
                self.on_batch_fail(self)
            raise ApiError(500, "/cart/update", '{"message":"lot refusé"}')
        for item in items:
            if item.product_id in self.fail_products:
                code = self.fail_products[item.product_id]
                if code is None:
                    raise ApiError(503, "/cart/update", "Service Unavailable")
                raise ApiError(400, "/cart/update", f'{{"code":"{code}"}}')
        self._apply(items)
        return self._cart()

    def _apply(self, items: list[CartItemUpdate]) -> None:
        if not items:
            return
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


class FakeAccountApi:
    def __init__(self, store: StoreContext | None):
        self._store = store
        self.store_calls = 0

    def store(self) -> StoreContext | None:
        self.store_calls += 1
        return self._store


FAKE_STORE = StoreContext("vendeur-test", "0000", "Drive de test", ["PICK_UP"], "")


def fake_product(
    product_id: str, name: str, *, price: int | None = 199, available: bool = True, reference: str | None = None
) -> Product:
    return Product(
        product_id=product_id,
        offer_id=f"o-{product_id}",
        seller_id="vendeur-test",
        name=name,
        brand=None,
        packaging=None,
        price=Money(price) if price is not None else None,
        unit_price=None,
        available=available,
        stock=None,
        reference=reference if reference is not None else f"C{product_id}",
        url=None,
    )


class FakeCatalogApi:
    """Recherche et favoris en mémoire ; compte les appels."""

    def __init__(self, results: list[Product] | None = None, favorites: list[FavoriteShelf] | None = None):
        self.results = list(results or [])
        self._favorites = list(favorites or [])
        self.search_calls: list[str] = []
        self.favorites_calls = 0

    def search(self, text: str) -> list[Product]:
        self.search_calls.append(text)
        return list(self.results)

    def favorites(self) -> list[FavoriteShelf]:
        self.favorites_calls += 1
        return list(self._favorites)


class FakeSessionApi:
    """`ensure()` réussit si `authenticated`, sinon lève `NotAuthenticated` ; `error` : levée à la place."""

    def __init__(self, authenticated: bool = True):
        self.authenticated = authenticated
        self.error: Exception | None = None
        self.ensure_calls = 0

    def ensure(self, require_auth: bool = True) -> dict:
        self.ensure_calls += 1
        if self.error is not None:
            raise self.error
        if not self.authenticated and require_auth:
            raise NotAuthenticated("Session expirée (faux client)")
        return {"authenticated": self.authenticated}

    def is_authenticated(self) -> bool:
        return self.authenticated


class FakeTransport:
    """Fichier de cookies simulé : `changed=True` = un autre processus l'a réécrit."""

    def __init__(self):
        self.changed = False
        self.interrupted = threading.Event()
        self.reload_calls = 0
        self.reloads = 0
        self.saves = 0

    def reload_if_changed(self) -> bool:
        self.reload_calls += 1
        if self.changed:
            self.changed = False
            self.reloads += 1
            return True
        return False

    def save(self) -> None:
        self.saves += 1

    def interrupt(self) -> None:
        self.interrupted.set()


class FakeAuchanClient:
    """`AuchanClient` en mémoire : `.cart`, `.account`, `.catalog`, `.session`, `.transport`."""

    def __init__(
        self,
        cart: FakeCartApi | None = None,
        store: StoreContext | None = FAKE_STORE,
        *,
        catalog: FakeCatalogApi | None = None,
        session: FakeSessionApi | None = None,
        transport: FakeTransport | None = None,
    ):
        self.cart = cart or FakeCartApi()
        self.account = FakeAccountApi(store)
        self.catalog = catalog or FakeCatalogApi()
        self.session = session or FakeSessionApi()
        self.transport = transport or FakeTransport()


def make_http_client(tmp_path: Path, name: str = "test", *, avec_meta: bool = False) -> AuchanClient:
    """`AuchanClient` sur un `HttpTransport` dont le profil vit dans `tmp_path`.

    `avec_meta=True` crée le fichier `<profil>.browser.json` (profil « déjà connecté »).
    Le délai entre requêtes est supprimé par la fixture automatique de `tests/conftest.py`.
    """
    profile = config.Profile(name, root=tmp_path)
    if avec_meta:
        profile.meta_file.write_text("{}", encoding="utf-8")
    return AuchanClient(HttpTransport(profile))
