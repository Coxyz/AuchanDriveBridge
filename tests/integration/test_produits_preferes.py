"""« Mes produits préférés » d'Auchan (automatique) comme source de favoris : réglage, coordinateur, `ajouter_favori`
refusé, attribut `ajout_favori` du capteur « Articles dans le panier », diagnostics."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.auchan_drive.const import (
    DOMAIN,
    FAVORIS_AUTO,
    FAVORITES_AUTO_INTERVAL,
    FAVORITES_INTERVAL,
    OPT_FAVORITES_LIST,
    OPT_SHOPPING_LIST,
)
from custom_components.auchan_drive.core.models import ShoppingList
from custom_components.auchan_drive.core.parsing.lists import parse_list_products
from custom_components.auchan_drive.diagnostics import async_get_config_entry_diagnostics

from .test_coordinator import _charge, _charge_ok, _entree
from .test_options import _champ, _suggestion

FIXTURES = Path(__file__).parent.parent / "fixtures"
RACINE = Path(__file__).parent.parent.parent / "custom_components" / DOMAIN
FAVORIS = "00000000-0000-4000-8000-000000000001"
APERO = "00000000-0000-4000-8000-000000000002"
AUTRE_PRODUIT = "fe940762-4d98-46f6-b193-b7e7dd6ba000"  # hors de list_favoris.html


def _favoris() -> list:
    return parse_list_products((FIXTURES / "list_favoris.html").read_text(encoding="utf-8"))


async def _charge_auto(hass: HomeAssistant, auchan, **options):
    auchan.results["frequent_products"] = _favoris()
    entry = _entree(hass, options={OPT_FAVORITES_LIST: FAVORIS_AUTO, **options})
    await _charge(hass, entry)
    assert entry.state is config_entries.ConfigEntryState.LOADED
    return entry


def _articles(hass: HomeAssistant, entry):
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_articles_panier")
    return hass.states.get(entity_id)


# --- réglage ---------------------------------------------------------------------------------------------------------


def test_valeur_automatique_distincte_d_un_identifiant_de_liste():
    # Les identifiants de liste sont des UUID : la valeur choisie ne peut pas en être un.
    assert FAVORIS_AUTO == "produits_preferes"
    assert FAVORITES_AUTO_INTERVAL.total_seconds() == 6 * 3600


async def test_choix_automatique_en_tete_du_selecteur(hass: HomeAssistant, auchan):
    auchan.results["lists"] = [ShoppingList(APERO, "Apéro"), ShoppingList(FAVORIS, "Favoris")]
    entry = await _charge_ok(hass, auchan)

    result = await hass.config_entries.options.async_init(entry.entry_id)

    selecteur = result["data_schema"].schema[_champ(result, OPT_FAVORITES_LIST)]
    options = selecteur.config["options"]
    assert options[0]["value"] == FAVORIS_AUTO
    assert [o["value"] for o in options[1:]] == [APERO, FAVORIS]
    assert selecteur.config["translation_key"] == OPT_FAVORITES_LIST
    # Premier réglage : la liste « Favoris » reste proposée d'office.
    assert _suggestion(result, OPT_FAVORITES_LIST) == FAVORIS


async def test_choix_automatique_enregistre_et_repris(hass: HomeAssistant, auchan):
    auchan.results["lists"] = [ShoppingList(FAVORIS, "Favoris")]
    entry = await _charge_ok(hass, auchan)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {OPT_SHOPPING_LIST: "todo.courses", OPT_FAVORITES_LIST: FAVORIS_AUTO}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {OPT_SHOPPING_LIST: "todo.courses", OPT_FAVORITES_LIST: FAVORIS_AUTO}
    # Rouvert : le choix automatique est repris, même s'il n'est pas une liste du compte.
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert _suggestion(result, OPT_FAVORITES_LIST) == FAVORIS_AUTO


@pytest.mark.parametrize("fichier", ["strings.json", "translations/fr.json", "translations/en.json"])
def test_traductions(fichier):
    traductions = json.loads((RACINE / fichier).read_text(encoding="utf-8"))

    assert traductions["selector"][OPT_FAVORITES_LIST]["options"][FAVORIS_AUTO]
    assert traductions["exceptions"]["favoris_automatiques"]["message"]


# --- coordinateur ----------------------------------------------------------------------------------------------------


async def test_coordinateur_automatique(hass: HomeAssistant, auchan):
    entry = await _charge_auto(hass, auchan)

    assert "frequent_products" in auchan.calls
    assert "list_products" not in auchan.calls
    favorites = entry.runtime_data.favorites
    assert favorites.update_interval == FAVORITES_AUTO_INTERVAL
    assert {p.product_id for p in entry.runtime_data.favoris} == {p.product_id for p in _favoris()}


async def test_coordinateur_liste_inchange(hass: HomeAssistant, auchan):
    entry = _entree(hass, options={OPT_FAVORITES_LIST: FAVORIS})
    await _charge(hass, entry)

    assert "frequent_products" not in auchan.calls
    assert auchan.args["list_products"] == (FAVORIS,)
    assert entry.runtime_data.favorites.update_interval == FAVORITES_INTERVAL


# --- ajouter_favori --------------------------------------------------------------------------------------------------


async def test_ajouter_favori_refuse_en_mode_automatique(hass: HomeAssistant, auchan):
    await _charge_auto(hass, auchan)
    avant = list(auchan.calls)

    with pytest.raises(ServiceValidationError) as info:
        await hass.services.async_call(DOMAIN, "ajouter_favori", {"product_id": AUTRE_PRODUIT}, blocking=True)

    assert info.value.translation_key == "favoris_automatiques"
    assert auchan.calls == avant


# --- attribut `ajout_favori` -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(("options", "attendu"), [({}, False), ({OPT_FAVORITES_LIST: FAVORIS}, True)])
async def test_ajout_favori_selon_la_liste(hass: HomeAssistant, auchan, options, attendu):
    entry = _entree(hass, options=options)
    await _charge(hass, entry)

    assert _articles(hass, entry).attributes["ajout_favori"] is attendu


async def test_ajout_favori_faux_en_mode_automatique(hass: HomeAssistant, auchan):
    entry = await _charge_auto(hass, auchan)

    etat = _articles(hass, entry)
    assert etat.attributes["ajout_favori"] is False
    assert "ajout_favori" in etat.state_info["unrecorded_attributes"]


# --- diagnostics -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("options", "source"),
    [({}, None), ({OPT_FAVORITES_LIST: FAVORIS}, "liste"), ({OPT_FAVORITES_LIST: FAVORIS_AUTO}, "automatique")],
)
async def test_diagnostics_source_des_favoris(hass: HomeAssistant, auchan, options, source):
    entry = _entree(hass, options=options)
    await _charge(hass, entry)

    diag = await async_get_config_entry_diagnostics(hass, entry)

    assert diag["source_favoris"] == source
    assert FAVORIS not in json.dumps(diag, default=str)
