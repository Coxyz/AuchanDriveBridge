"""Diagnostics : options de l'entrée et état des coordinateurs, sans cookies, agent utilisateur ni données du compte."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.diagnostics import async_redact_data

from .const import CONF_COOKIES, CONF_USER_AGENT, FAVORIS_AUTO, OPT_FAVORITES_LIST, OPT_SHOPPING_LIST

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import AuchanConfigEntry

TO_REDACT = {CONF_COOKIES, CONF_USER_AGENT}
# Identifiant d'une liste du compte et nom de la liste de courses de la maison : masqués aussi.
OPTIONS_TO_REDACT = {OPT_FAVORITES_LIST, OPT_SHOPPING_LIST}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: AuchanConfigEntry) -> dict[str, Any]:
    # Entrée non chargée (bloquée au démarrage, en erreur…) : pas de `runtime_data`, pas de coordinateurs.
    runtime = getattr(entry, "runtime_data", None)
    coordinateurs: dict[str, Any] = {}
    paires = (("panier", runtime.cart), ("fidelite", runtime.loyalty), ("creneau", runtime.slot)) if runtime else ()
    if runtime is not None and runtime.favorites is not None:
        paires = (*paires, ("favoris", runtime.favorites))
    for nom, coordinator in paires:
        coordinateurs[nom] = {
            "derniere_lecture_reussie": coordinator.last_update_success,
            "intervalle": str(coordinator.update_interval) if coordinator.update_interval else None,
            "donnees_presentes": coordinator.data is not None,
            # Le type seulement : le message pourrait citer une réponse d'Auchan.
            "derniere_erreur": type(coordinator.last_exception).__name__ if coordinator.last_exception else None,
        }
    # Source des favoris : « automatique » (« Mes produits préférés »), « liste » (liste du compte) ou None.
    reglage = entry.options.get(OPT_FAVORITES_LIST)
    source = None if not reglage else "automatique" if reglage == FAVORIS_AUTO else "liste"
    return {
        "etat": entry.state.value,
        "source_favoris": source,
        "entree": async_redact_data(dict(entry.data), TO_REDACT),
        "options": async_redact_data(dict(entry.options), OPTIONS_TO_REDACT),
        "coordinateurs": coordinateurs,
    }
