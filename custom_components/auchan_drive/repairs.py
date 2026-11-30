"""Réparation du blocage DataDome (bouton « Valider ») : débloque l'entrée et la recharge."""

from __future__ import annotations

import probatio
from homeassistant.components.repairs import RepairsFlow, RepairsFlowResult
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN, OPT_BLOCKED


class DataDomeRepairFlow(RepairsFlow):
    """Une seule étape : l'utilisateur ouvre auchan.fr dans son navigateur, puis valide."""

    def __init__(self, entry_id: str | None) -> None:
        self._entry_id = entry_id

    async def async_step_init(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="confirm", data_schema=probatio.Schema({}))
        entry = self.hass.config_entries.async_get_entry(self._entry_id) if self._entry_id else None
        if entry is not None:
            options = {k: v for k, v in entry.options.items() if k != OPT_BLOCKED}
            self.hass.config_entries.async_update_entry(entry, options=options)
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        # Le gestionnaire des réparations le supprime aussi à la création de l'entrée ; un nouveau blocage pendant
        # le rechargement le recréera.
        ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
        return self.async_create_entry(data={})


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, str | int | float | None] | None
) -> RepairsFlow:
    entry_id = (data or {}).get("entry_id")
    return DataDomeRepairFlow(entry_id if isinstance(entry_id, str) else None)
