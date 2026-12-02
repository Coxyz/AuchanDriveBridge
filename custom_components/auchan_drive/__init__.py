"""Intégration Home Assistant non officielle pour Auchan Drive."""

from __future__ import annotations

import logging
from functools import partial
from typing import TYPE_CHECKING

from homeassistant.helpers import config_validation as cv

from .const import (
    CONF_COOKIES,
    CONF_USER_AGENT,
    DOMAIN,
    OPT_BLOCKED,
    OPT_ENVOI_AUTO,
    OPT_FAVORITES_LIST,
    OPT_SHOPPING_LIST,
)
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
    """Actions du domaine (`rechercher`, `regler_quantite`, `envoyer`, `ajouter_favori`) : enregistrées une fois,
    pour chaque entrée."""
    from .services import async_setup_services

    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: AuchanConfigEntry) -> bool:
    """Crée le client (dans l'exécuteur), les coordinateurs, lit la mémoire, puis Auchan une première fois, un par un.

    Les favoris (si une liste est réglée) sont lus en dernier ; leur échec n'empêche pas le chargement (la liste
    a pu disparaître du compte), sauf session perdue ou blocage DataDome.
    """
    import asyncio

    from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError, ConfigEntryNotReady
    from homeassistant.helpers.update_coordinator import UpdateFailed

    from .coordinator import (
        AuchanRuntime,
        CartCoordinator,
        FavoritesCoordinator,
        LoyaltyCoordinator,
        SlotCoordinator,
        async_create_datadome_issue,
        run,
        shared_pacer,
    )
    from .envoi_auto import async_suivre_envoi_auto, oublier_la_base
    from .memoire import Memoire
    from .suivi import async_suivre, preparer_au_chargement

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
        memoire=Memoire(hass, entry.entry_id),
    )
    if list_id := entry.options.get(OPT_FAVORITES_LIST):
        runtime.favorites = FavoritesCoordinator(hass, entry, list_id)
    entry.runtime_data = runtime
    loaded = False
    try:
        await runtime.memoire.async_load()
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
        if runtime.favorites is not None:
            await runtime.favorites.async_refresh()
            if entry.options.get(OPT_BLOCKED):
                raise ConfigEntryError(translation_domain=DOMAIN, translation_key="blocked")
            if runtime.auth_failed:
                raise ConfigEntryAuthFailed(translation_domain=DOMAIN, translation_key="session_expiree")
            # Un auditeur permanent : les favoris sont relus toutes les heures même sans entité qui les écoute
            # (l'action `rechercher` s'en sert).
            entry.async_on_unload(runtime.favorites.async_add_listener(lambda: None))
        # Dernier panier vu non vide et panier lu vide, avec la même liste de courses : commande passée pendant une
        # session perdue, un arrêt ou un rechargement ? Attente posée AVANT la lecture de la base, sinon la commande
        # y entrerait. Sans liste, ou avec une autre liste, l'état du panier et l'attente sont oubliés.
        if preparer_au_chargement(runtime.memoire, entry.options.get(OPT_SHOPPING_LIST), runtime.cart.data):
            runtime.memoire.async_save()
        if entry.options.get(OPT_SHOPPING_LIST):
            # Attente d'une commande en cours : c'est la détection (fenêtre de date) qui lira l'historique.
            if runtime.memoire.attente_commande is None:
                await _async_lire_la_base_des_commandes(hass, entry)
            # Suivi de la liste de courses et détection des commandes, à chaque mise à jour du panier.
            entry.async_on_unload(async_suivre(hass, entry))
        if entry.options.get(OPT_SHOPPING_LIST) and entry.options.get(OPT_ENVOI_AUTO):
            # Envoi automatique des nouveaux articles `favori` ; premier passage (base ou articles ajoutés pendant
            # l'arrêt) en tâche de fond.
            entry.async_on_unload(async_suivre_envoi_auto(hass, entry))
        elif oublier_la_base(runtime.memoire):
            runtime.memoire.async_save()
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


async def _async_lire_la_base_des_commandes(hass: HomeAssistant, entry: AuchanConfigEntry) -> None:
    """Commandes déjà passées (`commandes_vues`), relues à chaque chargement et fusionnées : une commande passée
    pendant l'arrêt de HA entre dans la base et ne videra jamais la liste. Historique illisible : base inchangée, le
    chargement continue ; session perdue (`ConfigEntryAuthFailed` de `run`) ou blocage DataDome : le chargement
    échoue, comme pour les favoris."""
    from homeassistant.exceptions import ConfigEntryError
    from homeassistant.helpers.update_coordinator import UpdateFailed

    from .coordinator import run
    from .suivi import fusionner_commandes

    runtime = entry.runtime_data
    try:
        historique = await run(hass, entry, lambda client: client.orders.recent())
    except UpdateFailed:
        if entry.options.get(OPT_BLOCKED):
            raise ConfigEntryError(translation_domain=DOMAIN, translation_key="blocked") from None
        _LOGGER.debug("Historique des commandes illisible : base des commandes non lue")
        return
    if historique.unknown:
        _LOGGER.debug("Historique des commandes non reconnu : base des commandes non lue")
        return
    if fusionner_commandes(runtime.memoire, [o.order_id for o in historique.orders]):
        runtime.memoire.async_save()


async def async_unload_entry(hass: HomeAssistant, entry: AuchanConfigEntry) -> bool:
    """Décharge les plateformes, vide les caches (recherches, fiches), ferme le client (exécuteur), puis la mémoire.

    Le client n'est fermé qu'une fois la requête en cours terminée.
    """
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        runtime = entry.runtime_data
        runtime.recherches.clear()
        runtime.fiches.clear()
        async with runtime.lock:
            await hass.async_add_executor_job(runtime.client.transport.close)
        # Après la dernière requête, et une fois le suivi en cours fini : mémoire écrite tout de suite (l'entrée
        # rechargée relit le disque), puis fermée (l'ancienne instance n'écrit plus rien).
        async with runtime.suivi_verrou:
            await runtime.memoire.async_fermer()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: AuchanConfigEntry) -> None:
    """Retire le problème à réparer « Auchan bloque » et la mémoire (liens, souvenirs) de l'entrée supprimée."""
    from homeassistant.helpers import issue_registry as ir

    from .coordinator import issue_id
    from .memoire import async_supprimer

    ir.async_delete_issue(hass, DOMAIN, issue_id(entry))
    await async_supprimer(hass, entry.entry_id)
