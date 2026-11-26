"""Doublures de l'API : passerelle réelle sur un faux client Auchan et une base temporaire."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest
from fastapi.testclient import TestClient

from auchan_drive.api.app import create_app
from auchan_drive.config import ApiSettings
from auchan_drive.domain.errors import NotFound
from auchan_drive.domain.models import (
    CartLine,
    FavoriteShelf,
    Loyalty,
    Money,
    NextSlot,
    ProductDetails,
)
from auchan_drive.storage.db import Database
from auchan_drive.worker import AuchanGateway
from tests.fakes import FakeAccountApi, FakeAuchanClient, FakeCartApi, FakeCatalogApi, fake_product

JETON = "j" * 40
AUTRE_JETON = "k" * 40
AUTH = {"Authorization": f"Bearer {JETON}"}


def fake_details(ref: str = "C123") -> ProductDetails:
    return ProductDetails(
        product_id="p-123",
        reference=ref,
        sku="sku-1",
        ean="3000000000000",
        url=f"/lait-demi-ecreme/pr-{ref}",
        name="Lait demi-écrémé",
        brand="Marque",
        packaging="1 L",
        price=Money(105),
        unit_price="1,05 € / L",
        available=True,
        stock=12,
        offer_id="o-123",
        seller_id="vendeur-test",
        rating=4.5,
        review_count=10,
        breadcrumb=["Crèmerie", "Lait"],
        images=["https://cdn.auchan.fr/media/X/B2CD/"],
        description="Du lait.",
        sections={"Caractéristiques": {"Origine": "France"}},
        nutrition=[{"nutriment": "Glucides", "pour_100": "4,8 g", "ajr": ""}],
    )


class ApiCatalog(FakeCatalogApi):
    """Ajoute la fiche produit et une erreur levée à la demande par la recherche."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.details: dict[str, ProductDetails] = {"C123": fake_details()}
        self.error: Exception | None = None
        self.product_calls: list[str] = []

    def search(self, text):
        if self.error is not None:
            raise self.error
        return super().search(text)

    def product(self, ref: str) -> ProductDetails:
        self.product_calls.append(ref)
        if self.error is not None:
            raise self.error
        if ref not in self.details:
            raise NotFound(f"produit introuvable : {ref}")
        return self.details[ref]


class ApiAccount(FakeAccountApi):
    def __init__(self):
        super().__init__(None)
        self.loyalty_calls = 0
        self.slot_calls = 0
        self.slot: NextSlot | None = NextSlot("Dès demain 10h", "2026-11-27T10:00")

    def loyalty(self, full: bool = True) -> Loyalty:
        self.loyalty_calls += 1
        return Loyalty(
            balance=Money(1234),
            balance_date="au 21/11/2026",
            expires="Jusqu'au 31/01/28",
            card_number_masked="•••• 1234",
            vouchers_to_activate=2,
            vouchers_savings=Money(300),
            challenges_balance=None,
            challenges_progress="0 / 10",
            challenges_until=None,
        )

    def next_slot(self) -> NextSlot | None:
        self.slot_calls += 1
        return self.slot


def ligne(product_id: str, qty: int, cents: int) -> CartLine:
    return CartLine(
        line_id=f"l-{product_id}",
        product_id=product_id,
        offer_id=f"o-{product_id}",
        name=f"Produit {product_id}",
        brand=None,
        ean=None,
        desired=qty,
        actual=qty,
        max_qty=None,
        unit_price=Money(cents),
        total=Money(cents * qty),
    )


@dataclass
class Horloge:
    t: float = 1000.0

    def __call__(self) -> float:
        return self.t


@dataclass
class Env:
    client: TestClient
    fake: FakeAuchanClient
    gateway: AuchanGateway
    horloge: Horloge
    app: object = field(repr=False)


@pytest.fixture
def env(tmp_path):
    favoris = [FavoriteShelf("Crèmerie", "n12", [fake_product("p1", "Lait")])]
    fake = FakeAuchanClient(
        cart=FakeCartApi([ligne("p1", 2, 105)]),
        catalog=ApiCatalog([fake_product("p1", "Lait", price=105)], favoris),
    )
    fake.account = ApiAccount()
    db = Database(tmp_path / "test.db")
    gw = AuchanGateway(lambda: fake, db, max_cart_cents=30000, poll_interval=0.05)
    horloge = Horloge()
    app = create_app(ApiSettings(tokens=(JETON, AUTRE_JETON)), gw, clock=horloge)
    with TestClient(app) as client:
        yield Env(client, fake, gw, horloge, app)
    db.close()
