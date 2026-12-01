"""Historique des commandes (fixtures anonymisées) et `OrdersApi` (respx) ; anonymat des nouvelles fixtures."""

import re
from datetime import date

import pytest
import respx

from custom_components.auchan_drive.core.errors import NotAuthenticated
from custom_components.auchan_drive.core.models import OrderHistory, OrderSummary
from custom_components.auchan_drive.core.parsing.orders import parse_orders
from tests.fakes import make_http_client


def test_orders_vide(mock_site, load_fixture):
    mock_site.get("/client/mes-commandes", params={"days": "10"}).respond(200, text=load_fixture("orders_vide.html"))

    assert make_http_client().orders.recent() == OrderHistory(orders=[], unknown=False)


def test_orders_liste(mock_site, load_fixture):
    route = mock_site.get("/client/mes-commandes", params={"days": "30"}).respond(
        200, text=load_fixture("orders_liste.html")
    )

    historique = make_http_client().orders.recent(days=30)

    assert route.called
    assert historique.unknown is False
    assert historique.orders == [
        OrderSummary(order_id="AROM-000000001", state="Retirée", date=date(2026, 1, 1)),
        OrderSummary(order_id="AROM-000000002", state="Annulée", date=date(2026, 1, 1)),
        OrderSummary(order_id="AROM-000000003", state="Retirée", date=date(2026, 1, 1)),
    ]


def _commande(reference: str) -> str:
    return (
        '<section class="t-orders"><ul><li class="t-orders__item" '
        'data-fetch="/customer/async/orders/details/AROM-7/7/false">'
        f'<div class="p-order__reference">{reference}</div></li></ul></section>'
    )


@pytest.mark.parametrize(
    ("reference", "attendue"),
    [
        ("Commande n° 000000007 du 1 janvier 2026", date(2026, 1, 1)),
        ("Commande n° 7 du 1er février 2026", date(2026, 2, 1)),
        ("Commande n° 7 du 15 fevrier 2026", date(2026, 2, 15)),
        ("Commande n° 7 du 31 AOÛT 2025", date(2025, 8, 31)),
        ("Commande n° 7 du 3 décembre 2026", date(2026, 12, 3)),
        ("Commande n° 7 du 31 février 2026", None),  # date impossible
        ("Commande n° 7 du 3 brumaire 2026", None),  # mois inconnu
        ("Commande n° 7", None),
    ],
)
def test_orders_date_de_la_reference(reference, attendue):
    (commande,) = parse_orders(_commande(reference)).orders
    assert commande.date == attendue


def test_orders_id_lu_dans_le_lien_sans_data_fetch():
    html = (
        '<section class="t-orders"><ul><li class="t-orders__item">'
        '<a href="/client/mes-commandes/AROM-42/7">Voir</a></li></ul></section>'
    )
    assert parse_orders(html) == OrderHistory([OrderSummary("AROM-42", None)])


def test_orders_page_inconnue_unknown(mock_site):
    mock_site.get("/client/mes-commandes").respond(200, text="<html><body>maintenance</body></html>")

    assert make_http_client().orders.recent() == OrderHistory([], unknown=True)


def test_orders_section_sans_commande_ni_marqueur_vide_unknown():
    assert parse_orders('<section class="t-orders"><ul></ul></section>') == OrderHistory([], unknown=True)


def test_orders_redirige_vers_connexion(mock_site):
    mock_site.get("/client/mes-commandes").respond(302, headers={"location": "https://compte.auchan.fr/login"})
    with respx.mock(assert_all_called=True, assert_all_mocked=True) as hors_site:
        hors_site.get("https://compte.auchan.fr/login").respond(200, text="<html>connexion</html>")
        with pytest.raises(NotAuthenticated):
            make_http_client().orders.recent()


@pytest.mark.parametrize("fichier", ["list_index.html", "list_favoris.html", "orders_vide.html", "orders_liste.html"])
def test_fixtures_listes_et_commandes_anonymisees(load_fixture, fichier):
    html = load_fixture(fichier)
    # Drive de l'en-tête et lieu de retrait : jamais ceux du compte.
    entete = re.findall(r'class="context-header__pos"[^>]*>([^<]*)<', html)
    assert entete and all(nom.strip() == "Auchan Drive Exemple" for nom in entete)
    lieux = re.findall(r'class="a-pointOfService__place"[^>]*>([^<]*)<', html)
    assert all(lieu.strip() in ("", "Auchan Drive Exemple") for lieu in lieux)
    # Prénom de l'en-tête (bouton « compte ») : retiré des pages réduites.
    assert "a-headerMenuBtn" not in html
    # Aucune adresse e-mail, aucune clé de suivi.
    assert not re.search(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", html)
    assert "apiKey" not in html
    # Numéros de commande factices seulement (AROM-00000000<n>), montants et dates neutralisés.
    assert set(re.findall(r"AROM-\d+", html)) <= {"AROM-000000001", "AROM-000000002", "AROM-000000003"}
    if fichier.startswith("orders_"):
        assert set(re.findall(r"\d+,\d\d\s*€", html)) <= {"0,00 €"}
        assert set(re.findall(r"\d{2}/\d{2}/\d{4}", html)) <= {"01/01/2026"}
    # Identifiant de liste factice.
    ids = set(re.findall(r'data-list-id="([^"]*)"', html))
    assert ids <= {"00000000-0000-4000-8000-000000000001"}
