"""Intégration Home Assistant non officielle pour Auchan Drive."""

from __future__ import annotations

import logging
from functools import partial
from typing import TYPE_CHECKING

from homeassistant.helpers import config_validation as cv

from .const import CONF_COOKIES, CONF_USER_AGENT, DOMAIN, OPT_BLOCKED
from .core.client import AuchanClient
from .core.transport import DEFAULT_UA, HttpTransport

# Ce paquet (l'intégration) importe Home Assistant. Invariant : aucun module de `core/` n'importe Home Assistant ;
# `core` s'importe seul, comme paquet racine (tests/core/test_sans_home_assistant.py).
if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.typing import ConfigType

    from .coordinator import AuchanConfigEntry

_LOGGER = logging.getLogger(__name__)

# Noms de plateformes (valeurs de `Platform`) ; `todo` = la liste « Panier Auchan ».
PLATFORMS: list[str] = ["sensor", "binary_sensor", "todo"]


# Configuration par l'interface seulement : une section YAML `auchan_drive:` est signalée par HA.
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Actions du domaine (`rechercher`, `regler_quantite`) : enregistrées une fois, valables pour chaque entrée."""
    from .services import async_setup_services

    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: AuchanConfigEntry) -> bool:
    """Crée le client (dans l'exécuteur), les trois coordinateurs, et les lit une première fois, un par un."""
    import asyncio

    from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady
    from homeassistant.helpers.update_coordinator import UpdateFailed

    from .coordinator import (
        AuchanRuntime,
        CartCoordinator,
        LoyaltyCoordinator,
        SlotCoordinator,
        async_create_datadome_issue,
        run,
        shared_pacer,
    )

    if entry.options.get(OPT_BLOCKED):
        # Bloqué par DataDome (avant un redémarrage, par exemple) : aucune requête, pas de nouvel essai automatique.
        async_create_datadome_issue(hass, entry)
        raise ConfigEntryError(translation_domain=DOMAIN, translation_key="blocked")

    transport = await hass.async_add_executor_job(
        partial(
            HttpTransport,
            cookies=entry.data[CONF_COOKIES],
            user_agent=entry.data.get(CONF_USER_AGENT, DEFAULT_UA),
            pacer=shared_pacer(hass),  # même rythme et même verrou que les flux de connexion
        )
    )
    runtime = AuchanRuntime(
        client=AuchanClient(transport),
        lock=asyncio.Lock(),
        cart=CartCoordinator(hass, entry),
        loyalty=LoyaltyCoordinator(hass, entry),
        slot=SlotCoordinator(hass, entry),
    )
    entry.runtime_data = runtime
    loaded = False
    try:
        # L'un après l'autre (pas de `gather`) : les requêtes restent espacées, le panier (et l'entretien) d'abord.
        await runtime.cart.async_config_entry_first_refresh()
        # Le drive donne son nom à l'appareil : lu une seule fois ici. S'il échoue (réseau), l'appareil s'appelle
        # « Auchan Drive » ; une erreur de session, elle, remonte (nouvelle connexion).
        try:
            runtime.store = await run(hass, entry, lambda client: client.account.store())
        except UpdateFailed:
            _LOGGER.debug("Drive illisible : nom d'appareil par défaut")
        await runtime.loyalty.async_config_entry_first_refresh()
        await runtime.slot.async_config_entry_first_refresh()
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        loaded = True
    except ConfigEntryNotReady:
        if entry.options.get(OPT_BLOCKED):
            # DataDome pendant la première lecture : erreur définitive, un nouvel essai toucherait Auchan.
            raise ConfigEntryError(translation_domain=DOMAIN, translation_key="blocked") from None
        raise
    finally:
        # Toute sortie sans succès, annulation comprise : le client est fermé. Sans le verrou, volontairement :
        # une annulation a déjà libéré `runtime.lock` alors que la requête de l'exécuteur continue (un thread ne
        # s'annule pas), donc le reprendre n'attendrait rien ; `close()` ferme la session HTTP, et la requête
        # en cours échoue ou finit sans effet (l'entrée n'est pas chargée).
        if not loaded:
            await hass.async_add_executor_job(transport.close)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AuchanConfigEntry) -> bool:
    """Décharge les plateformes, vide le cache de recherche, puis ferme le client (dans l'exécuteur).

    Le client n'est fermé qu'une fois la requête en cours terminée.
    """
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        runtime = entry.runtime_data
        runtime.recherches.clear()
        async with runtime.lock:
            await hass.async_add_executor_job(runtime.client.transport.close)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: AuchanConfigEntry) -> None:
    """Retire le problème à réparer « Auchan bloque » de l'entrée supprimée."""
    from homeassistant.helpers import issue_registry as ir

    from .coordinator import issue_id

    ir.async_delete_issue(hass, DOMAIN, issue_id(entry))
