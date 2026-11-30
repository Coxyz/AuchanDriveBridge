"""Liste « Panier Auchan » : le panier vu comme une liste de tâches.

Une ligne du panier = un élément « <nom> ×<quantité> ». Supprimer ou cocher un élément retire la ligne ; changer le
nombre après « × » change la quantité (0 retire). Pas de création d'élément. Le nom n'est pas modifiable : un résumé
changé sans changer la quantité ne fait aucune requête, la relecture suivante le rétablit.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

from homeassistant.components.todo import TodoItem, TodoItemStatus, TodoListEntity, TodoListEntityFeature
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import UpdateFailed

from .const import DOMAIN, OPT_BLOCKED
from .coordinator import CART_ERROR_KEYS, run
from .core.cart_service import set_quantity
from .core.limits import MAX_QTY_PER_LINE
from .core.models import Cart, CartLine
from .entity import AuchanEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import AuchanConfigEntry, CartCoordinator
    from .core.client import AuchanClient

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0  # les écritures passent déjà par le verrou de l'entrée (`run`)

# Après le nom connu de la ligne : seulement « ×N » (ou « xN », « XN »), espaces permises.
_SUFFIXE = re.compile(r"\s*[×xX]\s*(\d+)\s*")
# Nom modifié par l'utilisateur : seulement « ×N » final (signe Unicode). Un « x » final peut appartenir au nom
# (« Pack œufs x12 » dont le suffixe « ×1 » a été effacé) : ce n'est jamais une quantité.
_QUANTITE_FINALE = re.compile(r"×\s*(\d+)\s*$")

DESCRIPTION = EntityDescription(key="panier", translation_key="panier")


def parse_quantity(summary: str, name: str | None = None) -> int:
    """Quantité demandée dans le résumé ; `ValueError` si elle manque ou n'est pas un entier ≥ 0.

    Le nom d'un produit peut finir par « x12 » (« Œufs frais plein air x12 ») : si le résumé commence par le nom connu
    de la ligne, seul ce qui le suit est lu (« ×1 » effacé → erreur, jamais 12). Sinon, seul « ×N » final (le signe
    « × », pas la lettre x) compte.
    """
    summary = summary or ""
    if name and summary.startswith(name):
        match = _SUFFIXE.fullmatch(summary[len(name) :])
    else:
        match = _QUANTITE_FINALE.search(summary)
    if match is None:
        raise ValueError("quantité illisible")
    return int(match.group(1))


def _nom(line: CartLine) -> str:
    return line.name or "?"  # neutre : pas de texte en dur dans une langue


def _resume(line: CartLine) -> str:
    return f"{_nom(line)} ×{line.desired}"


def _description(line: CartLine) -> str | None:
    parties = [p for p in (line.brand, str(line.unit_price) if line.unit_price else None) if p]
    texte = " · ".join(parties)
    if line.actual < line.desired:  # stock limité : Auchan n'en garde que `actual` (forme neutre, sans langue)
        dispo = f"⚠ {line.actual}/{line.desired}"
        texte = f"{texte} · {dispo}" if texte else dispo
    return texte or None


def _erreur(cle: str, **placeholders: str) -> HomeAssistantError:
    return HomeAssistantError(translation_domain=DOMAIN, translation_key=cle, translation_placeholders=placeholders)


async def async_setup_entry(
    hass: HomeAssistant, entry: AuchanConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([CartTodoList(entry.runtime_data.cart, entry)])


class CartTodoList(AuchanEntity[Cart], TodoListEntity):
    """Le panier : supprimer, cocher, changer la quantité. Chaque écriture est suivie d'une relecture du panier."""

    _attr_supported_features = TodoListEntityFeature.DELETE_TODO_ITEM | TodoListEntityFeature.UPDATE_TODO_ITEM

    def __init__(self, coordinator: CartCoordinator, entry: AuchanConfigEntry) -> None:
        super().__init__(coordinator, entry, DESCRIPTION)
        self._entry = entry

    @property
    def todo_items(self) -> list[TodoItem] | None:
        cart: Cart | None = self.coordinator.data
        if cart is None:
            return None
        return [
            TodoItem(
                uid=line.line_id,
                summary=_resume(line),
                status=TodoItemStatus.NEEDS_ACTION,
                description=_description(line),
            )
            for line in cart.lines
        ]

    def _ligne(self, uid: str | None) -> CartLine | None:
        cart: Cart | None = self.coordinator.data
        if cart is None or uid is None:
            return None
        return next((line for line in cart.lines if line.line_id == uid), None)

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        changements = []
        for uid in uids:
            line = self._ligne(uid)
            if line is None:
                _LOGGER.debug("Élément absent du panier, ignoré")
                continue
            changements.append((line, 0))
        await self._ecrire(changements)

    async def async_update_todo_item(self, item: TodoItem) -> None:
        line = self._ligne(item.uid)
        if line is None:
            _LOGGER.debug("Élément absent du panier, ignoré")
            return
        if item.status == TodoItemStatus.COMPLETED:
            await self._ecrire([(line, 0)])  # cocher = retirer
            return
        try:
            quantite = parse_quantity(item.summary or "", _nom(line))
        except ValueError:
            raise _erreur("quantite_invalide", max=str(MAX_QTY_PER_LINE)) from None
        if quantite > MAX_QTY_PER_LINE:
            raise _erreur("quantite_trop_grande", quantite=str(quantite), max=str(MAX_QTY_PER_LINE))
        if quantite == line.desired:
            # Seul le nom a changé : il n'est pas modifiable, rien à écrire. Relecture quand même : la liste a pu
            # se fier à un panier périmé, et elle rétablit le nom.
            await self._entry.runtime_data.cart.async_request_refresh()
            return
        await self._ecrire([(line, quantite)])

    async def _ecrire(self, changements: list[tuple[CartLine, int]]) -> None:
        """Toutes les écritures dans UN appel `run` (un passage du verrou ; le transport les espace), puis relecture."""
        if not changements:
            return
        hass, entry = self.hass, self._entry
        runtime = entry.runtime_data
        seller_id = runtime.store.seller_id if runtime.store else None  # sinon `set_quantity` lit le drive

        def job(client: AuchanClient) -> None:
            for line, quantite in changements:
                set_quantity(client, line.product_id, line.offer_id, quantite, seller_id=seller_id)

        try:
            await run(hass, entry, job)
        except ConfigEntryAuthFailed:
            entry.async_start_reauth(hass)
            raise _erreur("session_expiree") from None
        except UpdateFailed as err:
            if entry.options.get(OPT_BLOCKED):
                raise _erreur("bloque") from None
            # Une partie des lignes a pu être écrite : la liste suit le panier réel.
            await runtime.cart.async_refresh()
            # Article indisponible, quantité maximale d'Auchan, aucun drive : dit tel quel ; le reste, échec générique.
            raise _erreur(err.translation_key if err.translation_key in CART_ERROR_KEYS else "echec_panier") from None
        # Relecture immédiate, sans l'anti-rebond : à la fin du service, la liste montre déjà le panier écrit.
        await runtime.cart.async_refresh()
