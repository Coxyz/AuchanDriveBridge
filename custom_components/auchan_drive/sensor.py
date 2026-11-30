"""Capteurs : cagnotte, prochain créneau, total et nombre d'articles du panier (avec le détail des lignes)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorEntityDescription

from .core.models import Cart, CartLine, Loyalty, Money, NextSlot
from .entity import AuchanEntity
from .formats import prix, vignette

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import AuchanConfigEntry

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


def _ligne(line: CartLine) -> dict[str, Any]:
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
    }


def _attributs_panier(cart: Cart) -> dict[str, Any]:
    """Détail du panier, dans son ordre : de quoi dessiner une carte (vignette, nom, quantité, prix)."""
    return {"lignes": [_ligne(line) for line in cart.lines]}


@dataclass(frozen=True, kw_only=True)
class AuchanSensorDescription(SensorEntityDescription):
    source: str  # coordinateur lu : « cart », « loyalty » ou « slot »
    value_fn: Callable[[Any], Any]
    attrs_fn: Callable[[Any], dict[str, Any] | None] | None = None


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
        attrs_fn=_attributs_cagnotte,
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
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: AuchanConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    runtime = entry.runtime_data
    async_add_entities(AuchanSensor(getattr(runtime, d.source), entry, d) for d in SENSORS)


class AuchanSensor(AuchanEntity[Cart | Loyalty | NextSlot | None], SensorEntity):
    entity_description: AuchanSensorDescription
    # Détail du panier (« Articles dans le panier ») : utile à l'affichage, trop gros et trop changeant pour
    # l'historique. Seul ce capteur a un attribut `lignes`.
    _unrecorded_attributes = frozenset({"lignes"})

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
        return self.entity_description.attrs_fn(data)
