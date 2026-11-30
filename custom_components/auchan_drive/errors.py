"""Erreurs montrées à l'utilisateur par la liste « Panier Auchan » et les actions : un seul traducteur.

`run()` (coordinateurs) lève `ConfigEntryAuthFailed` ou `UpdateFailed` (clés de traduction) ; une action ou une
écriture de la liste doit lever une `HomeAssistantError` traduite, lancer la ré-authentification si la session est
perdue et dire « bloqué » si DataDome a arrêté l'entrée. Aucun texte d'Auchan n'y entre : seulement des clés.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError, ServiceValidationError
from homeassistant.helpers.update_coordinator import UpdateFailed

from .const import DOMAIN, OPT_BLOCKED
from .coordinator import CART_ERROR_KEYS, run

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import AuchanConfigEntry
    from .core.client import AuchanClient


def erreur(cle: str, **placeholders: str) -> HomeAssistantError:
    """Erreur traduite (`exceptions.<cle>`)."""
    return HomeAssistantError(translation_domain=DOMAIN, translation_key=cle, translation_placeholders=placeholders)


def erreur_de_saisie(cle: str, **placeholders: str) -> ServiceValidationError:
    """Saisie refusée avant toute requête (`exceptions.<cle>`) : HA la montre sans la journaliser comme une panne."""
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=cle, translation_placeholders=placeholders)


def verifier_disponible(hass: HomeAssistant, entry: AuchanConfigEntry) -> None:
    """Refus sans requête, comme `run()` : entrée bloquée → `bloque` ; session perdue → ré-auth, `session_expiree`.

    Pour un chemin qui peut répondre sans passer par `run()` (cache de recherche).
    """
    if entry.options.get(OPT_BLOCKED):
        raise erreur("bloque")
    if entry.runtime_data.auth_failed:
        entry.async_start_reauth(hass)
        raise erreur("session_expiree")


async def executer[T](
    hass: HomeAssistant,
    entry: AuchanConfigEntry,
    fn: Callable[[AuchanClient], T],
    *,
    echec: str,
    relire_panier: bool = False,
) -> T:
    """`run(hass, entry, fn)` avec les erreurs traduites pour l'utilisateur.

    Session perdue → ré-authentification lancée, `session_expiree` ; entrée bloquée par DataDome → `bloque` ;
    article indisponible, quantité maximale d'Auchan, aucun drive → dits tels quels ; le reste → `echec` (clé
    générique de l'appelant). `relire_panier` : après un échec, le panier est relu (une écriture a pu passer en
    partie), sauf si la session est perdue ou l'entrée bloquée (aucune requête ne partirait).
    """
    try:
        return await run(hass, entry, fn)
    except ConfigEntryAuthFailed:
        entry.async_start_reauth(hass)
        raise erreur("session_expiree") from None
    except UpdateFailed as err:
        if entry.options.get(OPT_BLOCKED):
            raise erreur("bloque") from None
        if relire_panier:
            await entry.runtime_data.cart.async_refresh()
        raise erreur(err.translation_key if err.translation_key in CART_ERROR_KEYS else echec) from None
