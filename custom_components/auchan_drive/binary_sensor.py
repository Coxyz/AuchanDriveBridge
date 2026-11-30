"""Capteur binaire « Session Auchan » : en ligne tant que le panier se lit et qu'Auchan ne bloque pas."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory

from .const import OPT_BLOCKED
from .core.models import Cart
from .entity import AuchanEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
    from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

    from .coordinator import AuchanConfigEntry

PARALLEL_UPDATES = 0

SESSION = BinarySensorEntityDescription(
    key="session",
    translation_key="session",
    device_class=BinarySensorDeviceClass.CONNECTIVITY,
    entity_category=EntityCategory.DIAGNOSTIC,
)


async def async_setup_entry(
    hass: HomeAssistant, entry: AuchanConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([AuchanSessionSensor(entry.runtime_data.cart, entry, SESSION)])


class AuchanSessionSensor(AuchanEntity[Cart], BinarySensorEntity):
    """Vrai si la dernière lecture du panier a réussi et que l'entrée n'est pas bloquée par DataDome."""

    coordinator: DataUpdateCoordinator[Cart]

    @property
    def available(self) -> bool:
        # Toujours disponible : c'est lui qui dit « hors ligne » quand la lecture échoue.
        return True

    @property
    def is_on(self) -> bool:
        # L'état bloqué est relu dans les options à chaque écriture d'état.
        entry = self.coordinator.config_entry
        return self.coordinator.last_update_success and not entry.options.get(OPT_BLOCKED)
