"""Repairs for existing native camera entities."""

import voluptuous as vol
from homeassistant.components.repairs import RepairsFlow

from .const import DOMAIN


class RestrictCameraAccessFlow(RepairsFlow):
    """Confirm before changing native camera availability."""

    def __init__(self, entry_id):
        self.entry_id = entry_id

    async def async_step_init(self, user_input=None):
        return await self.async_step_confirm(user_input)

    async def async_step_confirm(self, user_input=None):
        entry = self.hass.config_entries.async_get_entry(self.entry_id)
        if not entry or entry.domain != DOMAIN:
            return self.async_abort(reason="entry_not_found")
        if user_input is None:
            return self.async_show_form(step_id="confirm", data_schema=vol.Schema({}),
                                        description_placeholders={"recorder": entry.title})
        self.hass.config_entries.async_update_entry(entry, options={**entry.options, "panel_only": True})
        # The entry's options listener reloads the integration and removes the issue.
        return self.async_create_entry(data={})


async def async_create_fix_flow(hass, issue_id, data):
    """Create a repair for the affected recorder."""
    if (data and isinstance(data.get("entry_id"), str)
            and issue_id == f"native_camera_access_{data['entry_id']}"):
        return RestrictCameraAccessFlow(data["entry_id"])
    raise ValueError("Unknown Hik Assistant repair")
