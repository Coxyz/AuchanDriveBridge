"""Entités : capteurs, capteur binaire de session et appareil, à partir des fixtures anonymisées."""

from __future__ import annotations

import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.auchan_drive.const import DOMAIN
from custom_components.auchan_drive.core.errors import DataDomeChallenge, NetworkError
from custom_components.auchan_drive.core.models import StoreContext
from custom_components.auchan_drive.core.parsing import parse_cart, parse_loyalty, parse_next_slot, parse_store

from .test_coordinator import URL_SECRETE, _bloque, _charge_ok

FIXTURES = Path(__file__).parent.parent / "fixtures"


def _lire(nom: str) -> str:
    return (FIXTURES / nom).read_text(encoding="utf-8")


def _avec_fixtures(auchan, *, carte: bool = True, creneau: bool = True) -> None:
    suffixe = "_carte" if carte else ""
    auchan.results["cart"] = parse_cart(json.loads(_lire("cart.json")))
    auchan.results["loyalty"] = parse_loyalty(
        _lire(f"loyalty_infos{suffixe}.html"), _lire(f"loyalty_page{suffixe}.html")
    )
    auchan.results["next_slot"] = parse_next_slot(_lire("slot_fragment.html")) if creneau else None
    auchan.results["store"] = parse_store(json.loads(_lire("journey.json")))


def _entity_id(hass: HomeAssistant, domaine: str, entry, cle: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(domaine, DOMAIN, f"{entry.entry_id}_{cle}")
    assert entity_id is not None, cle
    return entity_id


async def test_valeurs_des_cinq_entites(hass: HomeAssistant, auchan):
    _avec_fixtures(auchan)
    entry = await _charge_ok(hass, auchan)

    cagnotte = hass.states.get(_entity_id(hass, "sensor", entry, "cagnotte"))
    assert Decimal(cagnotte.state) == Decimal("12.50")
    assert cagnotte.attributes["unit_of_measurement"] == "EUR"
    assert cagnotte.attributes["device_class"] == "monetary"
    assert cagnotte.attributes["date_solde"] == "21/11/2026"
    assert cagnotte.attributes["expiration"] == "31/01/28"
    assert cagnotte.attributes["bons_a_activer"] == 3
    assert "card_number_masked" not in cagnotte.attributes
    assert "0123" not in repr(cagnotte.attributes)  # pas même le numéro masqué de la carte

    creneau = hass.states.get(_entity_id(hass, "sensor", entry, "prochain_creneau"))
    assert creneau.state == "Dès Jeudi 26 novembre 17:30"

    total = hass.states.get(_entity_id(hass, "sensor", entry, "total_panier"))
    assert Decimal(total.state) == Decimal("13.30")
    assert total.attributes["unit_of_measurement"] == "EUR"
    assert total.attributes["device_class"] == "monetary"
    assert "state_class" not in total.attributes

    articles = hass.states.get(_entity_id(hass, "sensor", entry, "articles_panier"))
    assert articles.state == "2"  # somme des quantités demandées (1 + 1)

    session = hass.states.get(_entity_id(hass, "binary_sensor", entry, "session"))
    assert session.state == STATE_ON
    assert session.attributes["device_class"] == "connectivity"


async def test_articles_somme_des_quantites(hass: HomeAssistant, auchan):
    _avec_fixtures(auchan)
    cart = auchan.results["cart"]
    cart.lines[0] = type(cart.lines[0])(**{**cart.lines[0].__dict__, "desired": 4, "actual": 4})
    entry = await _charge_ok(hass, auchan)

    assert hass.states.get(_entity_id(hass, "sensor", entry, "articles_panier")).state == "5"


async def test_cagnotte_sans_carte(hass: HomeAssistant, auchan):
    _avec_fixtures(auchan, carte=False)
    entry = await _charge_ok(hass, auchan)

    assert hass.states.get(_entity_id(hass, "sensor", entry, "cagnotte")).state == STATE_UNKNOWN


async def test_aucun_creneau(hass: HomeAssistant, auchan):
    _avec_fixtures(auchan, creneau=False)
    entry = await _charge_ok(hass, auchan)

    assert hass.states.get(_entity_id(hass, "sensor", entry, "prochain_creneau")).state == STATE_UNKNOWN


async def test_total_inconnu_si_panier_sans_total(hass: HomeAssistant, auchan):
    _avec_fixtures(auchan)
    auchan.results["cart"].total = None
    entry = await _charge_ok(hass, auchan)

    assert hass.states.get(_entity_id(hass, "sensor", entry, "total_panier")).state == STATE_UNKNOWN


async def test_session_hors_ligne_si_bloque(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)
    session = _entity_id(hass, "binary_sensor", entry, "session")
    assert hass.states.get(session).state == STATE_ON

    await _bloque(hass, auchan, entry)

    assert hass.states.get(session).state == STATE_OFF
    # Les capteurs de données deviennent indisponibles ; seul « Session » reste lisible pour dire pourquoi.
    assert hass.states.get(_entity_id(hass, "sensor", entry, "total_panier")).state == STATE_UNAVAILABLE


async def test_session_hors_ligne_si_lecture_du_panier_echoue(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)
    session = _entity_id(hass, "binary_sensor", entry, "session")

    auchan.errors["cart"] = NetworkError("réseau indisponible")
    await entry.runtime_data.cart.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(session).state == STATE_OFF

    del auchan.errors["cart"]
    await entry.runtime_data.cart.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(session).state == STATE_ON


async def test_session_est_une_entite_de_diagnostic(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)

    registre = er.async_get(hass).async_get(_entity_id(hass, "binary_sensor", entry, "session"))

    assert registre.entity_category is EntityCategory.DIAGNOSTIC


async def test_appareil_nomme_d_apres_le_drive(hass: HomeAssistant, auchan):
    auchan.results["store"] = StoreContext("vendeur", "123", "Tolbiac", ["PICK_UP"], "1 rue de l'Exemple, 75000 Paris")
    entry = await _charge_ok(hass, auchan)

    appareil = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, entry.entry_id), entry.entry_id)

    assert appareil.name == "Auchan Drive Tolbiac"
    assert appareil.manufacturer == "Auchan"
    assert appareil.entry_type is dr.DeviceEntryType.SERVICE
    # Toutes les entités sont rattachées à cet appareil, et l'adresse n'apparaît nulle part.
    assert "rue de l'Exemple" not in repr(appareil)
    for etat in hass.states.async_all():
        assert "rue de l'Exemple" not in repr(etat)


async def test_appareil_sans_nom_de_drive(hass: HomeAssistant, auchan):
    auchan.results["store"] = None
    entry = await _charge_ok(hass, auchan)

    appareil = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, entry.entry_id), entry.entry_id)

    assert appareil.name == "Auchan Drive"


async def test_drive_lu_une_seule_fois_au_chargement(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)

    # Après le panier, avant la fidélité ; jamais relu ensuite.
    assert auchan.calls == ["keep_alive", "cart", "store", "loyalty", "next_slot"]
    await entry.runtime_data.cart.async_refresh()
    assert auchan.calls.count("store") == 1


@pytest.mark.parametrize(("appel", "coordinateur"), [("loyalty", "loyalty"), ("next_slot", "slot")])
async def test_session_hors_ligne_si_blocage_vient_d_un_autre_coordinateur(
    hass: HomeAssistant, auchan, appel, coordinateur
):
    entry = await _charge_ok(hass, auchan)
    session = _entity_id(hass, "binary_sensor", entry, "session")
    assert hass.states.get(session).state == STATE_ON

    auchan.errors[appel] = DataDomeChallenge(403, URL_SECRETE)
    await getattr(entry.runtime_data, coordinateur).async_refresh()
    await hass.async_block_till_done()

    assert entry.options["blocked"]
    assert hass.states.get(session).state == STATE_OFF


async def test_lignes_du_panier_en_attribut(hass: HomeAssistant, auchan):
    _avec_fixtures(auchan)
    cart = auchan.results["cart"]
    cart.lines[1] = replace(cart.lines[1], desired=4, actual=2, packaging="6x1l", image=None)
    entry = await _charge_ok(hass, auchan)

    articles = hass.states.get(_entity_id(hass, "sensor", entry, "articles_panier"))

    # Ordre du panier ; prix en euros ; image réduite (vignette) ; stock limité : `quantite_disponible` < `quantite`.
    assert articles.attributes["lignes"] == [
        {
            "line_id": "87290e7e-aa53-4ac8-b7c5-38bfd145c29a",
            "product_id": "fe940762-4d98-46f6-b193-b7e7dd6ba000",
            "offer_id": "03de7d5c-e479-5b05-8e60-2f4035b2636a",
            "nom": "Vita'Vie Lait 12 vitamines",
            "marque": "LACTEL",
            "conditionnement": None,
            "quantite": 1,
            "quantite_disponible": 1,
            "prix_unitaire": 6.81,
            "prix_total": 5.71,
            "image": "https://cdn.auchan.fr/media/S010000000413VVPRIMARY_0x0/B2CD/?width=160&format=jpg",
            "favori": False,  # aucune liste de favoris réglée
        },
        {
            "line_id": "9684ccb4-a557-420b-bb93-2df1a51b9b46",
            "product_id": "2195be55-0125-4266-9da4-360388afa760",
            "offer_id": "b132c8db-1f19-56d3-95ef-a9fb559cc7b8",
            "nom": "Lait demi-écrémé UHT",
            "marque": "LACTEL",
            "conditionnement": "6x1l",
            "quantite": 4,
            "quantite_disponible": 2,
            "prix_unitaire": 7.59,
            "prix_total": 7.59,
            "image": None,
            "favori": False,
        },
    ]


async def test_lignes_vides_si_panier_vide(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)

    assert hass.states.get(_entity_id(hass, "sensor", entry, "articles_panier")).attributes["lignes"] == []


async def test_lignes_exclues_de_l_enregistreur(hass: HomeAssistant, auchan):
    _avec_fixtures(auchan)
    entry = await _charge_ok(hass, auchan)

    # L'enregistreur retire de chaque état les attributs listés dans `state_info["unrecorded_attributes"]`.
    articles = hass.states.get(_entity_id(hass, "sensor", entry, "articles_panier"))
    assert "lignes" in articles.state_info["unrecorded_attributes"]
    # Les autres capteurs gardent leurs attributs enregistrés (la cagnotte n'a pas de `lignes`).
    cagnotte = hass.states.get(_entity_id(hass, "sensor", entry, "cagnotte"))
    assert "date_solde" not in cagnotte.state_info["unrecorded_attributes"]
