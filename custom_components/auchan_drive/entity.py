"""Entité de base : un appareil « Auchan Drive <drive> » par entrée, rattaché à un coordinateur."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator

from .const import DOMAIN
from .coordinator import AuchanConfigEntry

NOM_APPAREIL = "Auchan Drive"


def nom_appareil(store_name: str | None) -> str:
    """« Auchan Drive <drive> » ; le nom public du magasin seulement (jamais l'adresse). Sans nom : « Auchan Drive »."""
    if not store_name:
        return NOM_APPAREIL
    if store_name.lower().startswith("auchan"):
        return store_name  # le nom du drive contient déjà « Auchan Drive … » : pas de doublon
    return f"{NOM_APPAREIL} {store_name}"


class AuchanEntity[T](CoordinatorEntity[DataUpdateCoordinator[T]]):
    """Base des entités : nom traduit (`translation_key`), identifiant unique `<entrée>_<clé>`, appareil commun."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: DataUpdateCoordinator[T], entry: AuchanConfigEntry, description: EntityDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        store = entry.runtime_data.store
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=nom_appareil(store.name if store else None),
            entry_type=DeviceEntryType.SERVICE,
            manufacturer="Auchan",
        )
