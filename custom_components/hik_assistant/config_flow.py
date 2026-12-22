"""Config flow for hik_assistant integration."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.components.network import async_get_source_ip
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME, CONF_VERIFY_SSL
from homeassistant.helpers import selector

from . import HikvisionConfigEntry, access_enforced
from .const import (
    CONF_ALARM_SERVER_HOST,
    CONF_SET_ALARM_SERVER,
    DOMAIN,
    RTSP_PORT_FORCED,
)
from .hikvision_device import HikvisionDevice
from .isapi import ISAPIForbiddenError, ISAPIUnauthorizedError

_LOGGER = logging.getLogger(__name__)


class HikvisionConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for hikvision device."""

    @staticmethod
    def async_get_options_flow(config_entry):
        return HikOptionsFlow()

    VERSION = 3
    _entry: HikvisionConfigEntry

    async def get_schema(self, user_input: dict[str, Any]):
        """Get schema with suggested values."""
        schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default="http://"): str,
                vol.Optional(CONF_VERIFY_SSL, default=True): bool,
                vol.Required(CONF_USERNAME): str,
                vol.Required(CONF_PASSWORD): str,
                vol.Required(CONF_SET_ALARM_SERVER, default=False): bool,
                vol.Required(CONF_ALARM_SERVER_HOST): str,
                vol.Optional(RTSP_PORT_FORCED): vol.And(int, vol.Range(min=1)),
            }
        )
        if self.source in (SOURCE_RECONFIGURE, SOURCE_REAUTH):
            return self.add_suggested_values_to_schema(
                schema,
                {**self._entry.data, **(user_input or {})},
            )
        local_ip = await async_get_source_ip(self.hass)
        return self.add_suggested_values_to_schema(
            schema,
            {CONF_ALARM_SERVER_HOST: f"http://{local_ip}:8123", **(user_input or {})},
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle a flow initiated by the user."""

        errors = {}

        if user_input is not None:
            try:
                host = user_input[CONF_HOST].rstrip("/")
                user_input_validated = {
                    **user_input,
                    CONF_HOST: host,
                }

                device = HikvisionDevice(self.hass, data=user_input_validated)
                await device.get_device_info()

            except ISAPIForbiddenError:
                errors["base"] = "insufficient_permission"
            except ISAPIUnauthorizedError:
                errors["base"] = "invalid_auth"
            except Exception as ex:  # pylint: disable=broad-except
                _LOGGER.error("Unexpected %s %s", {type(ex).__name__}, ex)
                errors["base"] = f"Unexpected {type(ex).__name__}: {ex}"

            if not errors:
                if self.source == SOURCE_RECONFIGURE:
                    await self.async_set_unique_id(device.device_info.serial_no, raise_on_progress=False)
                    self._abort_if_unique_id_mismatch()
                    return self.async_update_reload_and_abort(
                        self._entry,
                        data_updates=user_input_validated,
                    )
                if self.source == SOURCE_REAUTH:
                    self._abort_if_unique_id_mismatch()
                    return self.async_update_reload_and_abort(entry=self._entry, data=user_input_validated)

                # add new device
                await self.async_set_unique_id(device.device_info.serial_no)
                self._abort_if_unique_id_configured()
                # Standard HA camera endpoints cannot enforce per-network Hik Assistant
                # permissions or record the viewer. Administrators can opt in later.
                return self.async_create_entry(title=device.device_info.name, data=user_input_validated,
                                               options={"panel_only": True})

        # show form
        schema = await self.get_schema(user_input)
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reconfigure(self, user_input: Mapping[str, Any] | None = None) -> ConfigFlowResult:
        """Handle device re-configuration."""
        self._entry = self._get_reconfigure_entry()
        return await self.async_step_user()

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        """Perform reauth upon an authorization error."""
        self._entry = self._get_reauth_entry()
        return await self.async_step_user()

class HikOptionsFlow(OptionsFlow):
    """Configure encrypted streams and presence notifications."""

    async def async_step_init(self, user_input=None):
        errors = {}
        if user_input is not None:
            if not user_input.get("panel_only", False) and await access_enforced(self.hass):
                errors["base"] = "access_enforced"
            configure = user_input.pop("configure_camera_codes", False)
            from .presence import notification_services
            selected = user_input.get("notify_services", [])
            if len(notification_services({"notify_services": selected})) != len(set(selected)):
                errors["notify_services"] = "invalid_notify_service"
            if configure and not errors:
                device = getattr(self.config_entry, "runtime_data", None)
                if not getattr(device, "cameras", None):
                    errors["base"] = "no_cameras"
                else:
                    self._pending_options = {**self.config_entry.options, **user_input}
                    return await self.async_step_camera()
            if not errors:
                return self.async_create_entry(title="", data={**self.config_entry.options, **user_input})
        options = self.config_entry.options
        from .presence import notification_services
        selected_services = list(notification_services(options))
        services = sorted({"notify." + name for name in self.hass.services.async_services().get("notify", {})}
                          | set(selected_services))
        device = getattr(self.config_entry, "runtime_data", None)
        cameras = [{"value": str(camera.id), "label": camera.name}
                   for camera in getattr(device, "cameras", [])]
        from .isapi.const import EVENTS
        event_choices = [{"value": key, "label": value["label"]} for key, value in EVENTS.items()]
        event_choices.append({"value": "anpr", "label": "ANPR"})
        event_choices.append({"value": "access", "label": "Paired access events"})
        schema = vol.Schema({
            vol.Optional("panel_only", default=options.get("panel_only", False)): bool,
            vol.Optional("verification_code", default=options.get("verification_code", "")):
                selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
            vol.Optional("presence_entities", default=options.get("presence_entities", [])):
                selector.EntitySelector(selector.EntitySelectorConfig(
                    domain=["person", "device_tracker", "binary_sensor"], multiple=True)),
            vol.Optional("notify_services", default=selected_services):
                selector.SelectSelector(selector.SelectSelectorConfig(options=services, multiple=True, custom_value=True)),
            vol.Optional("notification_channels", default=options.get("notification_channels", [])):
                selector.SelectSelector(selector.SelectSelectorConfig(options=cameras, multiple=True)),
            vol.Optional("notification_events", default=options.get("notification_events", [])):
                selector.SelectSelector(selector.SelectSelectorConfig(options=event_choices, multiple=True)),
            vol.Optional("notification_cooldown", default=options.get("notification_cooldown", 30)):
                selector.NumberSelector(selector.NumberSelectorConfig(min=0, max=3600, step=1,
                    unit_of_measurement="seconds", mode=selector.NumberSelectorMode.BOX)),
            vol.Optional("notification_video", default=options.get("notification_video", True)): bool,
            vol.Optional("notification_video_attachment", default=options.get("notification_video_attachment", False)): bool,
            vol.Optional("configure_camera_codes", default=False): bool,
        })
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)

    async def async_step_camera(self, user_input=None):
        """Choose the camera whose stream code should be changed."""
        if user_input is not None:
            self._channel = user_input["channel"]
            return await self.async_step_camera_code()
        cameras = self.config_entry.runtime_data.cameras
        choices = [{"value": str(camera.id), "label": camera.name} for camera in cameras]
        schema = vol.Schema({vol.Required("channel"): selector.SelectSelector(
            selector.SelectSelectorConfig(options=choices))})
        return self.async_show_form(step_id="camera", data_schema=schema)

    async def async_step_camera_code(self, user_input=None):
        """Set a code, use clear video, or inherit the recorder code."""
        errors = {}
        if user_input is not None:
            mode = user_input["mode"]
            code = user_input.get("code", "").strip()
            if mode == "set" and not code:
                errors["code"] = "code_required"
            else:
                overrides = dict(self._pending_options.get("camera_verification_codes", {}))
                if mode == "inherit":
                    overrides.pop(self._channel, None)
                else:
                    overrides[self._channel] = code if mode == "set" else ""
                self._pending_options["camera_verification_codes"] = overrides
                return self.async_create_entry(title="", data=self._pending_options)
        schema = vol.Schema({
            vol.Required("mode", default="set"): selector.SelectSelector(
                selector.SelectSelectorConfig(options=["set", "clear", "inherit"])),
            vol.Optional("code"): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
        })
        return self.async_show_form(step_id="camera_code", data_schema=schema, errors=errors)
