"""Coordinateurs : un client Auchan par entrée, un verrou, entretien de session et blocage DataDome.

Tout appel vers Auchan passe par `run()` : verrou `asyncio` de l'entrée (jamais deux requêtes en même temps, le
rythme 0,8–1,5 s reste dans le transport), refus sans requête si l'entrée est bloquée par DataDome, client synchrone
dans l'exécuteur, puis cookies renouvelés réécrits dans l'entrée (seulement s'ils ont changé).

Rien de ce qu'Auchan renvoie (corps, lien du challenge DataDome, cookies, données du compte) ne sort d'ici : les
messages d'erreur sont des clés de traduction (`exceptions.*`) et les journaux ne citent que le type de l'exception.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CART_INTERVAL,
    CONF_COOKIES,
    DOMAIN,
    FAVORIS_AUTO,
    FAVORITES_AUTO_INTERVAL,
    FAVORITES_INTERVAL,
    ISSUE_DATADOME,
    KEEPALIVE_INTERVAL,
    KEEPALIVE_MIN_REMAINING,
    LOYALTY_INTERVAL,
    OPT_BLOCKED,
    SLOT_INTERVAL,
)
from .core.errors import (
    ApiError,
    CartChanged,
    DataDomeChallenge,
    NetworkError,
    NoStoreSelected,
    NotAuthenticated,
    SchemaChanged,
)
from .core.models import Cart, Loyalty, NextSlot, Product, StoreContext
from .core.transport import Pacer

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from .core.client import AuchanClient
    from .memoire import Memoire

_LOGGER = logging.getLogger(__name__)

# Codes métier d'Auchan (`ApiError.code`) → clé de traduction (`exceptions.*`).
_ARTICLE_INDISPONIBLE = "article_indisponible"
_CART_ERROR_KEYS = {
    "99001": _ARTICLE_INDISPONIBLE,
    "99002": _ARTICLE_INDISPONIBLE,
    "99003": _ARTICLE_INDISPONIBLE,
    "99004": _ARTICLE_INDISPONIBLE,
    "99005": _ARTICLE_INDISPONIBLE,
    "99007": _ARTICLE_INDISPONIBLE,
    "99006": "quantite_max_auchan",
}
# Erreurs d'écriture du panier à montrer telles quelles à l'utilisateur (la liste reprend ces clés).
CART_ERROR_KEYS: frozenset[str] = frozenset({*_CART_ERROR_KEYS.values(), "aucun_drive", "panier_modifie"})


def _failed(key: str) -> UpdateFailed:
    """Échec traduit (`exceptions.<key>`) : rien de la réponse d'Auchan ni de l'exception d'origine."""
    return UpdateFailed(translation_domain=DOMAIN, translation_key=key)


def _auth_failed() -> ConfigEntryAuthFailed:
    return ConfigEntryAuthFailed(translation_domain=DOMAIN, translation_key="session_expiree")


@dataclass
class AuchanRuntime:
    """Rangé dans `entry.runtime_data` : un client, un verrou, les coordinateurs et la mémoire de l'entrée."""

    client: AuchanClient
    lock: asyncio.Lock
    cart: CartCoordinator
    loyalty: LoyaltyCoordinator
    slot: SlotCoordinator
    memoire: Memoire
    # Favoris (produits de la liste Auchan réglée dans les options, ou « Mes produits préférés ») ; None sans réglage.
    favorites: FavoritesCoordinator | None = None
    # Drive du compte, lu une fois au chargement (nom de l'appareil) ; None s'il n'a pas pu être lu.
    store: StoreContext | None = None
    # Dernier entretien de session réussi (`time.monotonic()`), None tant qu'il n'y en a pas eu.
    last_keep_alive: float | None = None
    # Session refusée par Auchan : plus aucune requête jusqu'au rechargement de l'entrée (après la ré-auth).
    auth_failed: bool = False
    # Cache de l'action « rechercher » : texte normalisé → (`time.monotonic()` de la lecture, réponse). Vidé au
    # déchargement ; jamais écrit sur disque.
    recherches: dict[str, tuple[float, dict[str, Any]]] = field(default_factory=dict)
    # Instants (`time.monotonic()`) des recherches envoyées à Auchan dans la dernière minute (le cache ne compte pas).
    recherches_envoyees: list[float] = field(default_factory=list)
    # Cache de l'action « detail » : product_id → (`time.monotonic()` de la lecture, réponse). Vidé au déchargement ;
    # jamais écrit sur disque.
    fiches: dict[str, tuple[float, dict[str, Any]]] = field(default_factory=dict)
    # Vrai pendant une écriture du panier par HA (`regler_quantite`, `envoyer`, liste « Panier Auchan ») et pour la
    # mise à jour du panier qui la suit : un panier vidé par HA n'est pas une commande passée sur le site. Compteur :
    # deux écritures simultanées (deux actions) ne s'effacent pas l'une l'autre.
    ecritures_ha: int = 0
    # Suivi de la liste de courses (`suivi.py`, action `envoyer`) : un passage à la fois, dans l'ordre.
    suivi_verrou: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Envoi automatique (`envoi_auto.py`) : un passage à la fois ; chaque envoi passe ensuite par `run()` (verrou).
    envoi_auto_verrou: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def coordinators(self) -> tuple[DataUpdateCoordinator[Any], ...]:
        favoris = (self.favorites,) if self.favorites is not None else ()
        return (self.cart, self.loyalty, self.slot, *favoris)

    @property
    def ecriture_ha(self) -> bool:
        """Une écriture du panier par HA est en cours (ou sa mise à jour du panier)."""
        return self.ecritures_ha > 0

    @property
    def favoris(self) -> list[Product]:
        """Derniers favoris lus (gardés si une relecture échoue) ; vide sans liste réglée ou jamais lue."""
        if self.favorites is None or self.favorites.data is None:
            return []
        return self.favorites.data

    @property
    def ajout_favori(self) -> bool:
        """Une liste du compte sert de favoris : on peut y ajouter un produit (pas en mode automatique ni sans
        réglage)."""
        return self.favorites is not None and not self.favorites.automatique


type AuchanConfigEntry = ConfigEntry[AuchanRuntime]


@asynccontextmanager
async def ecriture_ha(runtime: AuchanRuntime) -> AsyncIterator[None]:
    """Écriture du panier par HA : `runtime.ecriture_ha` vrai pendant l'écriture et la mise à jour qui la suit.

    Le bloc écrit (et relit après un échec), puis donne le panier écrit au coordinateur : ces mises à jour sont
    marquées, le suivi n'y voit pas de commande.
    """
    runtime.ecritures_ha += 1
    try:
        yield
    finally:
        runtime.ecritures_ha -= 1


def shared_pacer(hass: HomeAssistant) -> Pacer:
    """Le `Pacer` du domaine, créé au besoin : partagé par les transports des entrées et des flux de connexion.

    Son verrou et son délai valent pour toutes les requêtes de l'intégration vers Auchan : un flux de
    ré-authentification n'envoie jamais en même temps qu'une lecture en cours, ni sans le délai.
    """
    data = hass.data.setdefault(DOMAIN, {})
    pacer = data.get("pacer")
    if pacer is None:
        pacer = data["pacer"] = Pacer()
    return pacer


def issue_id(entry: ConfigEntry) -> str:
    return f"{ISSUE_DATADOME}_{entry.entry_id}"


def async_create_datadome_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Problème à réparer « Auchan bloque » ; remplace l'existant s'il y en a un. Aucune donnée d'Auchan dedans."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id(entry),
        is_fixable=True,
        severity=ir.IssueSeverity.ERROR,
        translation_key=ISSUE_DATADOME,
        data={"entry_id": entry.entry_id},
    )


async def run[T](hass: HomeAssistant, entry: AuchanConfigEntry, fn: Callable[[AuchanClient], T]) -> T:
    """Exécute `fn(client)` dans l'exécuteur, sous le verrou de l'entrée ; erreurs traduites pour HA.

    `NotAuthenticated` → interrogations arrêtées, tout appel suivant refusé sans requête, `ConfigEntryAuthFailed` ;
    `DataDomeChallenge` → entrée bloquée, problème à réparer, interrogations arrêtées, `UpdateFailed` ; autres
    erreurs → `UpdateFailed` (texte fixe).
    """
    runtime = entry.runtime_data
    async with runtime.lock:
        if entry.options.get(OPT_BLOCKED):
            raise _failed("blocked")
        if runtime.auth_failed:
            raise _auth_failed()
        client = runtime.client
        # Cookies de l'entrée avant la requête : si quelqu'un (la ré-auth) les remplace entre-temps, ceux du
        # transport (l'ancienne session) ne doivent pas les écraser.
        cookies_before = entry.data.get(CONF_COOKIES)

        def job() -> tuple[T, list[dict]]:
            try:
                result = fn(client)
            except NotAuthenticated:
                # Jeton expiré entre deux entretiens : UN entretien (qui lève NotAuthenticated si la session est
                # vraiment perdue), puis l'appel rejoué. Les écritures du panier sont des quantités cibles : les
                # rejouer est sans risque.
                _keep_alive(runtime, client)
                result = fn(client)
            return result, client.transport.export_cookies()

        try:
            result, cookies = await hass.async_add_executor_job(job)
        except NotAuthenticated:
            _async_auth_failed(entry)
            raise _auth_failed() from None
        except DataDomeChallenge:
            # Jamais `.url` : le lien du challenge porte l'identifiant DataDome du client.
            _async_block(hass, entry)
            raise _failed("blocked") from None
        except NetworkError:
            raise _failed("injoignable") from None
        except ApiError as err:
            raise _failed(_CART_ERROR_KEYS.get(err.code or "", "erreur_auchan")) from None
        except SchemaChanged:
            raise _failed("reponse_inattendue") from None
        except NoStoreSelected:
            raise _failed("aucun_drive") from None
        except CartChanged:
            raise _failed("panier_modifie") from None
        except Exception as err:  # jamais de trace : elle pourrait citer une réponse ou un cookie
            _LOGGER.error("Lecture d'Auchan impossible (%s)", type(err).__name__)
            raise _failed("erreur_inattendue") from None

        # Une entrée rechargée ou déchargée pendant la requête a un autre runtime : ses cookies sont périmés. Des
        # cookies de l'entrée remplacés pendant la requête (ré-auth) sont plus récents que ceux du transport.
        if (
            entry.runtime_data is runtime
            and entry.data.get(CONF_COOKIES) is cookies_before
            and cookies != cookies_before
        ):
            hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_COOKIES: cookies})
        return result


def _keep_alive(runtime: AuchanRuntime, client: AuchanClient) -> None:
    """Entretien de session (dans l'exécuteur) : jeton renouvelé s'il expire avant le prochain entretien possible."""
    client.session.keep_alive(min_remaining=int(KEEPALIVE_MIN_REMAINING.total_seconds()))
    runtime.last_keep_alive = time.monotonic()


def _async_auth_failed(entry: AuchanConfigEntry) -> None:
    """Session refusée : plus aucune interrogation ni requête jusqu'au rechargement (la ré-auth recharge l'entrée).

    HA n'arrête que le coordinateur qui a échoué : les autres, et la liste, continueraient sur une session morte.
    """
    runtime = entry.runtime_data
    runtime.auth_failed = True
    for coordinator in runtime.coordinators:
        coordinator.update_interval = None
    for coordinator in runtime.coordinators:
        coordinator.async_update_listeners()


def _async_block(hass: HomeAssistant, entry: AuchanConfigEntry) -> None:
    """DataDome : état bloqué gardé dans les options, problème à réparer, plus aucune interrogation."""
    _LOGGER.warning("Auchan (DataDome) bloque les requêtes : interrogations arrêtées jusqu'à la réparation")
    hass.config_entries.async_update_entry(entry, options={**entry.options, OPT_BLOCKED: dt_util.utcnow().isoformat()})
    async_create_datadome_issue(hass, entry)
    for coordinator in entry.runtime_data.coordinators:
        coordinator.update_interval = None
    # Seul le coordinateur qui a reçu le 403 notifie ses auditeurs : les autres (et l'entité « Session », qui
    # écoute le panier) doivent relire l'état bloqué des options.
    for coordinator in entry.runtime_data.coordinators:
        coordinator.async_update_listeners()


class _AuchanCoordinator[T](DataUpdateCoordinator[T]):
    config_entry: AuchanConfigEntry

    def __init__(self, hass: HomeAssistant, entry: AuchanConfigEntry, name: str, interval) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=f"{DOMAIN}_{name}", update_interval=interval)


class CartCoordinator(_AuchanCoordinator[Cart]):
    """Panier ; entretien de session juste avant, au plus une fois par `KEEPALIVE_INTERVAL`."""

    def __init__(self, hass: HomeAssistant, entry: AuchanConfigEntry) -> None:
        super().__init__(hass, entry, "cart", CART_INTERVAL)

    async def _async_update_data(self) -> Cart:
        runtime = self.config_entry.runtime_data

        def read(client: AuchanClient) -> Cart:
            last = runtime.last_keep_alive
            if last is None or time.monotonic() - last >= KEEPALIVE_INTERVAL.total_seconds():
                _keep_alive(runtime, client)
            return client.cart.get()

        return await run(self.hass, self.config_entry, read)


class LoyaltyCoordinator(_AuchanCoordinator[Loyalty]):
    """Cagnotte, bons et défis."""

    def __init__(self, hass: HomeAssistant, entry: AuchanConfigEntry) -> None:
        super().__init__(hass, entry, "loyalty", LOYALTY_INTERVAL)

    async def _async_update_data(self) -> Loyalty:
        return await run(self.hass, self.config_entry, lambda client: client.account.loyalty(full=True))


class SlotCoordinator(_AuchanCoordinator[NextSlot | None]):
    """Prochain créneau annoncé (lecture seule) ; `None` = aucun créneau."""

    def __init__(self, hass: HomeAssistant, entry: AuchanConfigEntry) -> None:
        super().__init__(hass, entry, "slot", SLOT_INTERVAL)

    async def _async_update_data(self) -> NextSlot | None:
        return await run(self.hass, self.config_entry, lambda client: client.account.next_slot())


class FavoritesCoordinator(_AuchanCoordinator[list[Product]]):
    """Favoris : produits de la liste Auchan réglée dans les options (`list_id`), relus toutes les heures, ou
    « Mes produits préférés » d'Auchan (`list_id` = `FAVORIS_AUTO`), relus toutes les 6 heures."""

    def __init__(self, hass: HomeAssistant, entry: AuchanConfigEntry, list_id: str) -> None:
        auto = list_id == FAVORIS_AUTO
        super().__init__(hass, entry, "favorites", FAVORITES_AUTO_INTERVAL if auto else FAVORITES_INTERVAL)
        self.list_id = list_id
        self.automatique = auto

    async def _async_update_data(self) -> list[Product]:
        if self.automatique:
            return await run(self.hass, self.config_entry, lambda client: client.lists.frequent_products())
        list_id = self.list_id
        return await run(self.hass, self.config_entry, lambda client: client.lists.products(list_id))
