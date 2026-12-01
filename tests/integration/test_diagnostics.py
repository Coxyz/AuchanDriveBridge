"""Diagnostics : ni cookies, ni agent utilisateur, ni données du compte."""

from __future__ import annotations

import json

from homeassistant import config_entries
from homeassistant.core import HomeAssistant

from custom_components.auchan_drive.diagnostics import async_get_config_entry_diagnostics

from .test_coordinator import COOKIES, _bloque, _charge, _charge_ok, _entree
from .test_sensors import _avec_fixtures


async def test_diagnostics_sans_cookies_ni_donnees_perso(hass: HomeAssistant, auchan):
    _avec_fixtures(auchan)
    entry = await _charge_ok(hass, auchan)

    diag = await async_get_config_entry_diagnostics(hass, entry)
    texte = json.dumps(diag, default=str)

    for cookie in COOKIES:
        assert cookie["value"] not in texte
    assert "rcw_id" not in texte
    assert "Mozilla" not in texte  # agent utilisateur
    assert "rue de l'Exemple" not in texte
    assert "0123" not in texte  # numéro de carte
    assert "Exemple" not in texte  # nom du drive, produits : rien du compte
    assert diag["entree"]["cookies"] == "**REDACTED**"
    assert diag["entree"]["user_agent"] == "**REDACTED**"
    assert diag["options"] == {}
    assert set(diag["coordinateurs"]) == {"panier", "fidelite", "creneau"}
    assert diag["coordinateurs"]["panier"]["derniere_lecture_reussie"] is True
    assert diag["coordinateurs"]["panier"]["donnees_presentes"] is True


async def test_diagnostics_etat_bloque(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)
    await _bloque(hass, auchan, entry)

    diag = await async_get_config_entry_diagnostics(hass, entry)
    texte = json.dumps(diag, default=str)

    assert diag["options"]["blocked"]
    assert diag["coordinateurs"]["panier"]["derniere_lecture_reussie"] is False
    assert diag["coordinateurs"]["panier"]["derniere_erreur"] == "UpdateFailed"
    assert diag["coordinateurs"]["panier"]["intervalle"] is None
    assert "secret" not in texte  # le lien du challenge DataDome


async def test_diagnostics_entree_non_chargee(hass: HomeAssistant, auchan):
    """Entrée bloquée dès le démarrage (jamais chargée, pas de `runtime_data`) : diagnostics quand même."""
    entry = _entree(hass, options={"blocked": "2026-11-30T10:00:00+00:00"})
    await _charge(hass, entry)
    assert entry.state is config_entries.ConfigEntryState.SETUP_ERROR

    diag = await async_get_config_entry_diagnostics(hass, entry)

    assert diag["etat"] == "setup_error"
    assert diag["options"]["blocked"]
    assert diag["coordinateurs"] == {}
    assert diag["entree"]["cookies"] == "**REDACTED**"


async def test_diagnostics_reglages_masques(hass: HomeAssistant, auchan):
    entry = _entree(hass, options={"liste_courses": "todo.courses_maison", "liste_favoris": "id-de-liste-du-compte"})
    await _charge(hass, entry)

    diag = await async_get_config_entry_diagnostics(hass, entry)
    texte = json.dumps(diag, default=str)

    assert "courses_maison" not in texte
    assert "id-de-liste-du-compte" not in texte
    assert diag["options"] == {"liste_courses": "**REDACTED**", "liste_favoris": "**REDACTED**"}
    assert set(diag["coordinateurs"]) == {"panier", "fidelite", "creneau", "favoris"}
