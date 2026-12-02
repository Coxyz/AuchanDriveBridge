"""Capteurs : cagnotte, prochain créneau, total et nombre d'articles du panier (avec le détail des lignes), et
correspondances de la liste de courses HA avec les favoris Auchan."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorEntityDescription
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event

from .const import OPT_SHOPPING_LIST
from .core.models import Cart, CartLine, Loyalty, Money, NextSlot
from .correspondances import calculer
from .entity import AuchanEntity
from .formats import prix, vignette
from .suivi import async_lire_liste

if TYPE_CHECKING:
    from homeassistant.core import Event, EventStateChangedData, HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import AuchanConfigEntry, AuchanRuntime

PARALLEL_UPDATES = 0  # lecture dans les coordinateurs : jamais de requête propre à une entité


def _euros(money: Money | None) -> Decimal | None:
    """Montant en euros, à 2 décimales, depuis les centimes d'Auchan."""
    if money is None:
        return None
    return (Decimal(money.amount) / 100).quantize(Decimal("0.01"))


def _attributs_cagnotte(loyalty: Loyalty) -> dict[str, Any] | None:
    # Jamais le numéro de carte, même masqué.
    return {
        "date_solde": loyalty.balance_date,
        "expiration": loyalty.expires,
        "bons_a_activer": loyalty.vouchers_to_activate,
    }


def _ligne(line: CartLine, favoris: frozenset[str]) -> dict[str, Any]:
    return {
        "line_id": line.line_id,
        "product_id": line.product_id,
        "offer_id": line.offer_id,
        "nom": line.name,
        "marque": line.brand,
        "conditionnement": line.packaging,
        "quantite": line.desired,
        # Quantité qu'Auchan garde (stock limité : inférieure à `quantite`). Nom distinct du booléen `disponible`
        # de `rechercher`.
        "quantite_disponible": line.actual,
        "prix_unitaire": prix(line.unit_price),
        "prix_total": prix(line.total),
        "image": vignette(line.image),
        # Produit dans la liste Auchan des favoris (derniers favoris lus) ; faux sans liste réglée ou favoris inconnus.
        "favori": line.product_id in favoris,
    }


def _attributs_panier(cart: Cart, runtime: AuchanRuntime) -> dict[str, Any]:
    """Détail du panier, dans son ordre : de quoi dessiner une carte (vignette, nom, quantité, prix, favori)."""
    favoris = frozenset(p.product_id for p in runtime.favoris)
    return {
        "lignes": [_ligne(line, favoris) for line in cart.lines],
        # Une liste du compte sert de favoris : la carte peut proposer « ajouter aux favoris » (faux sans réglage
        # et avec « Mes produits préférés », qu'Auchan tient lui-même).
        "ajout_favori": runtime.ajout_favori,
    }


@dataclass(frozen=True, kw_only=True)
class AuchanSensorDescription(SensorEntityDescription):
    source: str  # coordinateur lu : « cart », « loyalty » ou « slot »
    value_fn: Callable[[Any], Any]
    # Attributs, d'après les données du coordinateur et le runtime de l'entrée (favoris).
    attrs_fn: Callable[[Any, AuchanRuntime], dict[str, Any] | None] | None = None
    # Attributs recalculés aussi quand les favoris changent (sans requête).
    suit_les_favoris: bool = False


SENSORS: tuple[AuchanSensorDescription, ...] = (
    AuchanSensorDescription(
        key="cagnotte",
        translation_key="cagnotte",
        source="loyalty",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="EUR",
        suggested_display_precision=2,
        # Sans carte de fidélité : pas de solde, l'état est « inconnu ».
        value_fn=lambda loyalty: _euros(loyalty.balance),
        attrs_fn=lambda loyalty, _runtime: _attributs_cagnotte(loyalty),
    ),
    AuchanSensorDescription(
        key="prochain_creneau",
        translation_key="prochain_creneau",
        source="slot",
        # Aucun créneau annoncé : `None`.
        value_fn=lambda slot: slot.text if isinstance(slot, NextSlot) else None,
    ),
    AuchanSensorDescription(
        key="total_panier",
        translation_key="total_panier",
        source="cart",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="EUR",
        suggested_display_precision=2,
        value_fn=lambda cart: _euros(cart.total),
    ),
    AuchanSensorDescription(
        key="articles_panier",
        translation_key="articles_panier",
        source="cart",
        # Somme des quantités demandées de chaque ligne (2 lots de lait + 1 pain = 3), pas le nombre de lignes.
        value_fn=lambda cart: sum(line.desired for line in cart.lines),
        attrs_fn=_attributs_panier,
        suit_les_favoris=True,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: AuchanConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    runtime = entry.runtime_data
    async_add_entities(
        [*(AuchanSensor(getattr(runtime, d.source), entry, d) for d in SENSORS), CorrespondancesSensor(entry)]
    )


class AuchanSensor(AuchanEntity[Cart | Loyalty | NextSlot | None], SensorEntity):
    entity_description: AuchanSensorDescription
    # Détail du panier (« Articles dans le panier ») : utile à l'affichage, trop gros et trop changeant pour
    # l'historique. Seul ce capteur a un attribut `lignes` (et `ajout_favori`, réglage de l'entrée, pas un état).
    _unrecorded_attributes = frozenset({"lignes", "ajout_favori"})

    def __init__(self, coordinator: Any, entry: AuchanConfigEntry, description: AuchanSensorDescription) -> None:
        super().__init__(coordinator, entry, description)
        self._runtime = entry.runtime_data

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        favorites = self._runtime.favorites
        if self.entity_description.suit_les_favoris and favorites is not None:
            # Favoris changés (relecture horaire, `ajouter_favori`) : attributs recalculés sans requête.
            self.async_on_remove(favorites.async_add_listener(self._sur_changement_des_favoris))

    @callback
    def _sur_changement_des_favoris(self) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> Any:
        data = self.coordinator.data
        if data is None and self.entity_description.source != "slot":
            return None
        return self.entity_description.value_fn(data)

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        data = self.coordinator.data
        if data is None or self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(data, self._runtime)


CORRESPONDANCES = SensorEntityDescription(key="correspondances", translation_key="correspondances")


class CorrespondancesSensor(AuchanEntity[Cart], SensorEntity):
    """Articles de la liste de courses HA et leurs favoris Auchan (`correspondances.calculer`).

    État : nombre d'articles listés ; inconnu sans liste de courses réglée ou si elle est indisponible. Recalculé sans
    requête vers Auchan quand la liste, le panier, les favoris ou la mémoire changent ; articles lus par l'action
    `todo.get_items`. Rattaché au coordinateur du panier (indisponible avec lui).
    """

    entity_description: SensorEntityDescription
    _unrecorded_attributes = frozenset({"articles"})

    def __init__(self, entry: AuchanConfigEntry) -> None:
        super().__init__(entry.runtime_data.cart, entry, CORRESPONDANCES)
        self._entry = entry
        self._liste: str | None = entry.options.get(OPT_SHOPPING_LIST)
        self._articles: list[dict[str, Any]] | None = None
        self._verrou = asyncio.Lock()
        self._actif = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if not self._liste:
            return
        self._actif = True
        self.async_on_remove(self._desactiver)
        runtime = self._entry.runtime_data
        if runtime.favorites is not None:
            self.async_on_remove(runtime.favorites.async_add_listener(self._planifier))
        self.async_on_remove(runtime.memoire.async_add_listener(self._planifier))
        self.async_on_remove(async_track_state_change_event(self.hass, [self._liste], self._sur_changement_de_liste))
        self._planifier()

    @callback
    def _desactiver(self) -> None:
        self._actif = False

    @callback
    def _handle_coordinator_update(self) -> None:
        if self._liste:
            self._planifier()
        else:
            super()._handle_coordinator_update()

    @callback
    def _sur_changement_de_liste(self, event: Event[EventStateChangedData]) -> None:
        self._planifier()

    @callback
    def _planifier(self) -> None:
        if self._actif:
            self._entry.async_create_background_task(
                self.hass, self._async_recalculer(), "auchan_drive_correspondances", eager_start=False
            )

    async def _async_recalculer(self) -> None:
        # Un calcul à la fois, dans l'ordre : le dernier lit l'état le plus récent.
        async with self._verrou:
            if not self._actif:
                return
            assert self._liste is not None
            items = await async_lire_liste(self.hass, self._liste)
            runtime = self._entry.runtime_data
            self._articles = (
                None if items is None else calculer(items, runtime.cart.data, runtime.favoris, runtime.memoire)
            )
            if self._actif:
                self.async_write_ha_state()

    @property
    def native_value(self) -> int | None:
        return None if self._articles is None else len(self._articles)

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        return None if self._articles is None else {"articles": self._articles}
