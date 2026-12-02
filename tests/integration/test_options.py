"""Réglages de l'entrée (OptionsFlow) : liste de courses HA et liste Auchan des favoris ; coordinateur des favoris."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from homeassistant import config_entries
from homeassistant.components.todo import TodoListEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.auchan_drive.const import (
    FAVORITES_INTERVAL,
    OPT_ENVOI_AUTO,
    OPT_FAVORITES_LIST,
    OPT_SHOPPING_LIST,
)
from custom_components.auchan_drive.core.errors import NetworkError, NotAuthenticated
from custom_components.auchan_drive.core.models import ShoppingList

from .test_coordinator import _charge, _charge_ok, _entree

FAVORIS = "00000000-0000-4000-8000-000000000001"
APERO = "00000000-0000-4000-8000-000000000002"


def _champ(result, nom: str):
    """Marqueur du champ `nom` dans le formulaire (None s'il n'y est pas)."""
    return next((cle for cle in result["data_schema"].schema if str(cle) == nom), None)


def _suggestion(result, nom: str):
    cle = _champ(result, nom)
    return (cle.description or {}).get("suggested_value") if cle is not None else None


async def test_formulaire_favoris_par_defaut(hass: HomeAssistant, auchan):
    auchan.results["lists"] = [ShoppingList(APERO, "Apéro"), ShoppingList(FAVORIS, "Favoris")]
    entry = await _charge_ok(hass, auchan)

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
    assert auchan.calls[-1] == "lists"  # listes du compte lues pour le sélecteur
    assert _suggestion(result, OPT_FAVORITES_LIST) == FAVORIS  # « Favoris » proposée d'office
    assert _suggestion(result, OPT_SHOPPING_LIST) is None
    selecteur = _champ(result, OPT_FAVORITES_LIST)
    options = result["data_schema"].schema[selecteur].config["options"]
    assert {"value": FAVORIS, "label": "Favoris"} in options
    assert {"value": APERO, "label": "Apéro"} in options


async def test_formulaire_sans_liste_favoris(hass: HomeAssistant, auchan):
    auchan.results["lists"] = [ShoppingList(APERO, "Apéro")]
    entry = await _charge_ok(hass, auchan)

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert _suggestion(result, OPT_FAVORITES_LIST) is None


async def test_favoris_proposes_seulement_au_premier_reglage(hass: HomeAssistant, auchan):
    # Liste de courses déjà réglée, favoris retirés exprès : « Favoris » n'est plus proposée d'office.
    auchan.results["lists"] = [ShoppingList(APERO, "Apéro"), ShoppingList(FAVORIS, "Favoris")]
    entry = _entree(hass, options={OPT_SHOPPING_LIST: "todo.courses"})
    await _charge(hass, entry)

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert _suggestion(result, OPT_FAVORITES_LIST) is None
    assert _suggestion(result, OPT_SHOPPING_LIST) == "todo.courses"


@pytest.mark.parametrize(
    "fonctions",
    [
        0,
        TodoListEntityFeature.UPDATE_TODO_ITEM,
        TodoListEntityFeature.DELETE_TODO_ITEM,
    ],
)
async def test_liste_de_courses_non_modifiable_refusee(hass: HomeAssistant, auchan, fonctions):
    auchan.results["lists"] = [ShoppingList(FAVORIS, "Favoris")]
    entry = await _charge_ok(hass, auchan)
    hass.states.async_set("todo.lecture_seule", "2", {"supported_features": fonctions})

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {OPT_SHOPPING_LIST: "todo.lecture_seule", OPT_FAVORITES_LIST: FAVORIS}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {OPT_SHOPPING_LIST: "liste_non_modifiable"}
    assert _suggestion(result, OPT_SHOPPING_LIST) == "todo.lecture_seule"
    assert entry.options == {}

    # Une liste qui sait supprimer et modifier ses articles est acceptée.
    hass.states.async_set(
        "todo.courses",
        "0",
        {"supported_features": TodoListEntityFeature.DELETE_TODO_ITEM | TodoListEntityFeature.UPDATE_TODO_ITEM},
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {OPT_SHOPPING_LIST: "todo.courses", OPT_FAVORITES_LIST: FAVORIS}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_formulaire_reprend_les_reglages(hass: HomeAssistant, auchan):
    auchan.results["lists"] = [ShoppingList(APERO, "Apéro"), ShoppingList(FAVORIS, "Favoris")]
    entry = _entree(hass, options={OPT_SHOPPING_LIST: "todo.courses", OPT_FAVORITES_LIST: APERO})
    await _charge(hass, entry)

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert _suggestion(result, OPT_FAVORITES_LIST) == APERO
    assert _suggestion(result, OPT_SHOPPING_LIST) == "todo.courses"


async def test_enregistrement_recharge_l_entree(hass: HomeAssistant, auchan):
    auchan.results["lists"] = [ShoppingList(FAVORIS, "Favoris")]
    entry = await _charge_ok(hass, auchan)
    ancien = entry.runtime_data

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {OPT_SHOPPING_LIST: "todo.courses", OPT_FAVORITES_LIST: FAVORIS}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {OPT_SHOPPING_LIST: "todo.courses", OPT_FAVORITES_LIST: FAVORIS}
    assert entry.state is config_entries.ConfigEntryState.LOADED
    assert entry.runtime_data is not ancien  # rechargée
    # Au rechargement, les favoris de la liste choisie sont lus (après le créneau).
    # Favoris lus en dernier, puis la base de l'historique des commandes (liste de courses réglée).
    assert auchan.calls[-3:] == ["next_slot", "list_products", "orders"]
    assert auchan.args["list_products"] == (FAVORIS,)
    assert entry.runtime_data.favorites is not None
    assert entry.runtime_data.favorites.update_interval == FAVORITES_INTERVAL


async def test_reglages_effaces(hass: HomeAssistant, auchan):
    auchan.results["lists"] = [ShoppingList(FAVORIS, "Favoris")]
    entry = _entree(hass, options={OPT_SHOPPING_LIST: "todo.courses", OPT_FAVORITES_LIST: FAVORIS})
    await _charge(hass, entry)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()

    assert entry.options == {}
    assert entry.runtime_data.favorites is None


async def test_sans_changement_pas_de_rechargement(hass: HomeAssistant, auchan):
    auchan.results["lists"] = [ShoppingList(FAVORIS, "Favoris")]
    entry = _entree(hass, options={OPT_FAVORITES_LIST: FAVORIS})
    await _charge(hass, entry)
    ancien = entry.runtime_data

    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(result["flow_id"], {OPT_FAVORITES_LIST: FAVORIS})
    await hass.async_block_till_done()

    assert entry.runtime_data is ancien


@pytest.mark.parametrize(
    ("erreur", "raison"), [(NetworkError("réseau"), "listes_illisibles"), (NotAuthenticated("x"), "session_expiree")]
)
async def test_listes_illisibles(hass: HomeAssistant, auchan, erreur, raison):
    entry = await _charge_ok(hass, auchan)
    auchan.errors["lists"] = erreur

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == raison


async def test_entree_non_chargee(hass: HomeAssistant, auchan):
    auchan.errors["cart"] = NetworkError("réseau")
    entry = _entree(hass)
    await _charge(hass, entry)
    assert entry.state is config_entries.ConfigEntryState.SETUP_RETRY
    avant = list(auchan.calls)

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "entree_non_chargee"
    assert auchan.calls == avant


# --- coordinateur des favoris ---------------------------------------------------------------------------------------


async def test_sans_liste_favoris_aucune_lecture(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)

    assert "list_products" not in auchan.calls
    assert entry.runtime_data.favorites is None


async def test_favoris_illisibles_au_chargement_entree_chargee(hass: HomeAssistant, auchan):
    auchan.errors["list_products"] = NetworkError("réseau")
    entry = _entree(hass, options={OPT_FAVORITES_LIST: FAVORIS})
    await _charge(hass, entry)

    assert entry.state is config_entries.ConfigEntryState.LOADED
    assert entry.runtime_data.favorites.last_update_success is False


async def test_favoris_session_perdue_au_chargement(hass: HomeAssistant, auchan):
    auchan.errors["list_products"] = NotAuthenticated("x")
    entry = _entree(hass, options={OPT_FAVORITES_LIST: FAVORIS})
    await _charge(hass, entry)

    assert entry.state is config_entries.ConfigEntryState.SETUP_ERROR  # ré-authentification demandée


# --- traductions ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("fichier", ["strings.json", "translations/fr.json", "translations/en.json"])
def test_traductions_des_reglages(fichier):
    racine = Path(__file__).parent.parent.parent / "custom_components" / "auchan_drive"
    traductions = json.loads((racine / fichier).read_text(encoding="utf-8"))

    etape = traductions["options"]["step"]["init"]
    assert (
        set(etape["data"]) == set(etape["data_description"]) == {OPT_SHOPPING_LIST, OPT_FAVORITES_LIST, OPT_ENVOI_AUTO}
    )
    assert {"entree_non_chargee", "listes_illisibles", "session_expiree", "bloque"} <= set(
        traductions["options"]["abort"]
    )
    assert traductions["options"]["error"]["liste_non_modifiable"]
    assert "listes_illisibles" in traductions["exceptions"]
    assert traductions["entity"]["sensor"]["correspondances"]["name"]
