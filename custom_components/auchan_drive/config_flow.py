"""Écran de configuration : connexion par adresse collée, et ré-authentification par le même parcours.

1. Écran d'accueil (`user`, ou `reauth_confirm` quand HA lance seul la ré-authentification) : AUCUNE requête. La
   ré-auth tourne en tâche de fond et HA ne montre son invite que si ce premier pas rend un formulaire ; et un lien
   obtenu trop tôt aurait vieilli avant le clic.
2. À la validation : session HTTP neuve, lien de connexion Auchan (`start_login`), formulaire de collage (`paste`).
   L'utilisateur ouvre le lien dans SON navigateur, se connecte, puis colle l'adresse de la page Auchan où il arrive
   (elle porte le code de connexion, valable moins d'une minute).
3. HA rejoue ce retour avec la même session (`finish_login`) et garde ses cookies.

Après une erreur, un NOUVEAU lien est proposé (nouvelle session, même rythme de requêtes) ; s'il ne peut pas être
obtenu, l'écran d'accueil revient avec l'erreur. Le flux ne reste jamais bloqué. DataDome l'arrête sans autre requête.
L'adresse collée, le code et les données du compte ne sont jamais journalisés ni stockés : l'entrée ne contient que
les cookies, le User-Agent et un pseudonyme du compte (`unique_id`, SHA-256 tronqué).

Réglages (options) : liste de courses HA (entité `todo`, facultative ; elle doit savoir supprimer et modifier ses
articles), source des favoris (« Mes produits préférés » d'Auchan, automatique, ou une des listes du compte, lues à
l'ouverture ; « Favoris » proposée d'office au premier réglage), envoi automatique des nouveaux articles qui n'ont
qu'un produit possible (`envoi_auto`, désactivé par défaut). Un changement recharge l'entrée.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from functools import partial
from typing import Any

import probatio
from homeassistant.components.todo import TodoListEntityFeature
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import ATTR_SUPPORTED_FEATURES, STATE_UNAVAILABLE
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .const import (
    CONF_COOKIES,
    CONF_USER_AGENT,
    DOMAIN,
    FAVORIS_AUTO,
    OPT_ENVOI_AUTO,
    OPT_FAVORITES_LIST,
    OPT_SHOPPING_LIST,
)
from .coordinator import shared_pacer
from .core.auth import LoginError, LoginStart, account_fingerprint, finish_login, start_login
from .core.errors import DataDomeChallenge, NetworkError
from .core.transport import DEFAULT_UA, HttpTransport
from .errors import executer

_LOGGER = logging.getLogger(__name__)

CONF_URL = "url"
TITLE = "Auchan Drive"
STEP_PASTE = "paste"
# Nom de la liste Auchan proposée d'office comme liste des favoris.
NOM_FAVORIS = "favoris"

PASTE_SCHEMA = probatio.Schema({probatio.Required(CONF_URL): TextSelector()})


class _StartFailed(Exception):
    """Impossible d'obtenir un lien de connexion ; `reason` = clé d'erreur ou d'abandon."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class AuchanDriveConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ajout d'un compte Auchan Drive (et ré-authentification)."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> AuchanDriveOptionsFlow:
        return AuchanDriveOptionsFlow()

    def __init__(self) -> None:
        self._transport: HttpTransport | None = None
        self._start: LoginStart | None = None
        self._intro_step = "user"

    # ---------- écrans d'accueil (sans requête) ----------

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ajout : explication, puis lien de connexion à la validation."""
        return await self._async_step_intro("user", user_input)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Session perdue : même parcours, sur le même compte."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ré-authentification : invite sans requête, lien de connexion à la validation."""
        return await self._async_step_intro("reauth_confirm", user_input)

    async def _async_step_intro(self, step_id: str, user_input: dict[str, Any] | None) -> ConfigFlowResult:
        self._intro_step = step_id
        if user_input is None:
            return self.async_show_form(step_id=step_id)
        return await self._async_show_new_link({})

    # ---------- collage de l'adresse ----------

    async def async_step_paste(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Adresse collée → fin de connexion ; après une erreur, nouveau lien."""
        if user_input is None or self._transport is None or self._start is None:
            return await self._async_show_new_link({})
        errors: dict[str, str] = {}
        try:
            info = await self.hass.async_add_executor_job(
                finish_login, self._transport, self._start, user_input[CONF_URL]
            )
        except LoginError as err:
            errors["base"] = err.reason
        except DataDomeChallenge:
            # Règle anti-bot : plus aucune requête, pas même un nouveau lien.
            return await self._async_abort_closing("blocked")
        except NetworkError:
            errors["base"] = "cannot_connect"
        except Exception as err:  # jamais de trace : elle pourrait citer l'adresse collée
            _LOGGER.error("Connexion à Auchan impossible (%s)", type(err).__name__)
            errors["base"] = "unknown"
        else:
            return await self._async_logged_in(info)
        # Le code et le `state` de ce lien ne serviront plus : nouvelle session, nouveau lien.
        return await self._async_show_new_link(errors)

    async def _async_show_new_link(self, errors: dict[str, str]) -> ConfigFlowResult:
        """Nouveau lien et formulaire de collage ; sans lien, retour à l'accueil avec l'erreur."""
        try:
            await self._async_new_login()
        except _StartFailed as err:
            if err.reason == "blocked":
                return self.async_abort(reason="blocked")
            return self.async_show_form(step_id=self._intro_step, errors={"base": err.reason})
        assert self._start is not None
        return self.async_show_form(
            step_id=STEP_PASTE,
            data_schema=PASTE_SCHEMA,
            errors=errors,
            description_placeholders={"url": self._start.authorize_url},
        )

    async def _async_logged_in(self, info: dict) -> ConfigFlowResult:
        """Connexion réussie : seule l'empreinte du compte sort de `info` (données personnelles)."""
        assert self._transport is not None
        try:
            unique_id = account_fingerprint(info)
            cookies = await self.hass.async_add_executor_job(self._transport.export_cookies)
        except Exception as err:  # jamais de trace : elle pourrait citer un cookie
            _LOGGER.error("Session Auchan illisible après la connexion (%s)", type(err).__name__)
            return await self._async_abort_closing("unknown")
        data = {CONF_COOKIES: cookies, CONF_USER_AGENT: DEFAULT_UA}
        await self.async_set_unique_id(unique_id)
        if self.source == SOURCE_REAUTH:
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data_updates=data)
        # Même compte ajouté de nouveau : pas de doublon, mais ses cookies neufs remplacent les anciens (entrée
        # rechargée par HA si elle est chargée ou en attente de nouvel essai).
        self._abort_if_unique_id_configured(updates=data)
        return self.async_create_entry(title=TITLE, data=data)

    # ---------- session de connexion ----------

    async def _async_new_login(self) -> None:
        """Ferme la session en cours, en ouvre une neuve (Pacer partagé) et obtient un lien ; `_StartFailed` sinon."""
        await self._async_close_transport()
        try:
            transport = await self.hass.async_add_executor_job(
                # Pacer du domaine : même rythme et même verrou que l'entrée (aucune requête simultanée).
                partial(HttpTransport, user_agent=DEFAULT_UA, pacer=shared_pacer(self.hass))
            )
            self._transport = transport
            self._start = await self.hass.async_add_executor_job(start_login, transport)
        except DataDomeChallenge:
            reason = "blocked"
        except NetworkError:
            reason = "cannot_connect"
        except Exception as err:
            _LOGGER.error("Lien de connexion Auchan indisponible (%s)", type(err).__name__)
            reason = "unknown"
        else:
            return
        await self._async_close_transport()
        raise _StartFailed(reason)

    async def _async_close_transport(self) -> None:
        transport, self._transport, self._start = self._transport, None, None
        if transport is not None:
            await self.hass.async_add_executor_job(transport.close)

    async def _async_abort_closing(self, reason: str) -> ConfigFlowResult:
        await self._async_close_transport()
        return self.async_abort(reason=reason)

    @callback
    def async_remove(self) -> None:
        """Flux terminé (entrée créée, abandon, fenêtre fermée) : la session de connexion est fermée."""
        transport, self._transport, self._start = self._transport, None, None
        if transport is not None:
            self.hass.async_add_executor_job(transport.close)


class AuchanDriveOptionsFlow(OptionsFlowWithReload):
    """Réglages : liste de courses HA et liste Auchan des favoris ; HA recharge l'entrée s'ils changent."""

    def __init__(self) -> None:
        self._listes: list[SelectOptionDict] = []

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self.config_entry
        if user_input is not None:
            if (liste := user_input.get(OPT_SHOPPING_LIST)) and not self._liste_modifiable(liste):
                return self._formulaire(user_input, {OPT_SHOPPING_LIST: "liste_non_modifiable"})
            # Les autres options (blocage DataDome) sont gardées ; un champ vidé retire le réglage.
            reglages = (OPT_SHOPPING_LIST, OPT_FAVORITES_LIST, OPT_ENVOI_AUTO)
            options = {k: v for k, v in entry.options.items() if k not in reglages}
            for cle in (OPT_SHOPPING_LIST, OPT_FAVORITES_LIST):
                if user_input.get(cle):
                    options[cle] = user_input[cle]
            # Envoi automatique : la clé n'est posée que s'il est activé (absente = désactivé).
            if user_input.get(OPT_ENVOI_AUTO):
                options[OPT_ENVOI_AUTO] = True
            return self.async_create_entry(data=options)

        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="entree_non_chargee")
        try:
            listes = await executer(self.hass, entry, lambda client: client.lists.lists(), echec="listes_illisibles")
        except HomeAssistantError as err:
            cle = err.translation_key
            return self.async_abort(reason=cle if cle in ("bloque", "session_expiree") else "listes_illisibles")
        # « Mes produits préférés » (automatique) en tête, puis les listes du compte. Le libellé du choix automatique
        # vient des traductions (`selector.liste_favoris.options`) ; celui-ci ne sert que sans traduction.
        self._listes = [
            SelectOptionDict(value=FAVORIS_AUTO, label="Mes produits préférés (automatique)"),
            *(SelectOptionDict(value=liste.list_id, label=liste.name) for liste in listes),
        ]

        # Réglage repris (choix automatique, ou liste qui existe encore sur le compte) ; sinon, au premier réglage
        # seulement (pas de liste de courses encore), celle nommée « Favoris » : des favoris retirés exprès ne
        # reviennent pas d'office.
        ids = {FAVORIS_AUTO, *(liste.list_id for liste in listes)}
        favoris = entry.options.get(OPT_FAVORITES_LIST)
        if favoris not in ids:
            favoris = None
            if OPT_SHOPPING_LIST not in entry.options:
                favoris = next(
                    (liste.list_id for liste in listes if liste.name.strip().casefold() == NOM_FAVORIS), None
                )
        return self._formulaire(
            {
                OPT_SHOPPING_LIST: entry.options.get(OPT_SHOPPING_LIST),
                OPT_FAVORITES_LIST: favoris,
                OPT_ENVOI_AUTO: bool(entry.options.get(OPT_ENVOI_AUTO)),
            }
        )

    def _liste_modifiable(self, entity_id: str) -> bool:
        """La liste de courses doit savoir supprimer et modifier ses articles (suivi, commande passée).

        Entité absente ou indisponible : acceptée (ses fonctions ne sont pas connues ; l'intégration le supporte).
        """
        etat = self.hass.states.get(entity_id)
        if etat is None or etat.state == STATE_UNAVAILABLE:
            return True
        fonctions = etat.attributes.get(ATTR_SUPPORTED_FEATURES) or 0
        requises = TodoListEntityFeature.DELETE_TODO_ITEM | TodoListEntityFeature.UPDATE_TODO_ITEM
        return fonctions & requises == requises

    def _formulaire(self, suggestions: Mapping[str, Any], errors: dict[str, str] | None = None) -> ConfigFlowResult:
        schema = probatio.Schema(
            {
                probatio.Optional(OPT_SHOPPING_LIST): EntitySelector(EntitySelectorConfig(domain="todo")),
                probatio.Optional(OPT_FAVORITES_LIST): SelectSelector(
                    SelectSelectorConfig(
                        options=self._listes, mode=SelectSelectorMode.DROPDOWN, translation_key=OPT_FAVORITES_LIST
                    )
                ),
                probatio.Optional(OPT_ENVOI_AUTO): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema, {k: v for k, v in suggestions.items() if v is not None}
            ),
            errors=errors,
        )
