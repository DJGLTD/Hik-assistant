"""hikvision component."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import timedelta
import logging
import traceback
from homeassistant.util import slugify
from homeassistant.components.binary_sensor import (
    ENTITY_ID_FORMAT as BINARY_SENSOR_ENTITY_ID_FORMAT,
)
from homeassistant.components.switch import ENTITY_ID_FORMAT as SWITCH_ENTITY_ID_FORMAT
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .hikvision_device import HikvisionDevice, alarm_server_matches
from .isapi import ISAPIUnauthorizedError
from .notifications import EventNotificationsView
from .services import setup_services

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.CAMERA,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.IMAGE,
]

type HikvisionConfigEntry = ConfigEntry[HikvisionDevice]


async def access_enforced(hass: HomeAssistant) -> bool:
    """Read the shared policy before native camera platforms are loaded."""
    explorer = hass.data.get(f"{DOMAIN}_explorer")
    if explorer:
        return bool(explorer.data.get("policy", {}).get("enforce_panel_only", False))
    from homeassistant.helpers.storage import Store

    data = await Store(hass, 1, f"{DOMAIN}.explorer").async_load() or {}
    return bool(data.get("policy", {}).get("enforce_panel_only", False))


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the Hikvision component."""

    setup_services(hass)

    return True


async def async_setup_entry(hass: HomeAssistant, entry: HikvisionConfigEntry) -> bool:
    """Set up integration from a config entry."""
    if not entry.options.get("panel_only", False) and await access_enforced(hass):
        hass.config_entries.async_update_entry(entry, options={**entry.options, "panel_only": True})
    device = HikvisionDevice(hass, entry)
    device.pending_initialization = True
    try:
        await device.get_hardware_info()
        device_info = device.hass_device_info()
        device_registry = dr.async_get(hass)
        if hasattr(device_registry, "async_get_or_create_from_info"):
            registered_device = device_registry.async_get_or_create_from_info(
                config_entry_id=entry.entry_id, device_info=device_info
            )
        else:
            registered_device = device_registry.async_get_or_create(config_entry_id=entry.entry_id, **device_info)
        device.registry_device_id = registered_device.id
    except ISAPIUnauthorizedError as ex:
        raise ConfigEntryAuthFailed from ex
    except Exception as ex:  # pylint: disable=broad-except
        msg = f"Cannot initialize {DOMAIN} {device.host}. Error: {ex}\n"
        _LOGGER.error(msg + traceback.format_exc())
        raise ConfigEntryNotReady(msg) from ex

    entry.runtime_data = device

    await device.init_coordinators()

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    from .explorer import setup_explorer
    await setup_explorer(hass)
    from .explorer import PREVIEW_INTERVAL
    from homeassistant.helpers.event import async_track_time_interval
    explorer = hass.data[f"{DOMAIN}_explorer"]
    # Native HA camera entities are outside the panel's per-user policy and audit.
    # Offer an explicit migration for existing installations without breaking cards silently.
    issue_id = f"native_camera_access_{entry.entry_id}"
    if device.cameras and not entry.options.get("panel_only", False):
        ir.async_create_issue(
            hass, DOMAIN, issue_id, is_fixable=True, severity=ir.IssueSeverity.WARNING,
            translation_key="native_camera_access", translation_placeholders={"recorder": entry.title},
            data={"entry_id": entry.entry_id},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
    # Restore native camera picker visibility after the earlier integration migration.
    # Preserve explicit user hiding and leave snapshot entities unchanged.
    visible_entries = explorer.data.setdefault("native_visible_entries", [])
    if entry.entry_id not in visible_entries:
        registry = er.async_get(hass)
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
            if (entity.domain == "camera" and entity.platform == DOMAIN
                    and entity.hidden_by == er.RegistryEntryHider.INTEGRATION
                    and entry.entry_id in explorer.data.get("hidden_camera_entries", [])):
                registry.async_update_entity(entity.entity_id, hidden_by=None)
        visible_entries.append(entry.entry_id)
        explorer.save()
    preview_task = None

    async def refresh_previews(_now=None):
        nonlocal preview_task
        if preview_task and not preview_task.done():
            return
        preview_task = hass.async_create_background_task(
            explorer.refresh_previews(entry), f"{DOMAIN} camera previews {entry.entry_id}")

    def stop_previews():
        if preview_task:
            preview_task.cancel()
        explorer.clear_previews(entry.entry_id)

    entry.async_on_unload(async_track_time_interval(hass, refresh_previews, timedelta(seconds=PREVIEW_INTERVAL)))
    entry.async_on_unload(stop_previews)
    await refresh_previews()
    from .presence import setup_presence
    from .event_capture import setup_event_capture
    setup_event_capture(hass, entry, device, explorer)
    setup_presence(hass, entry, device)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    device.pending_initialization = False

    # Only initialise view once if multiple instances of integration
    if get_first_instance_unique_id(hass) == entry.unique_id:
        hass.http.register_view(EventNotificationsView(hass))

    refresh_disabled_entities_in_registry(hass, device)

    return True


async def async_remove_config_entry_device(hass: HomeAssistant, config_entry, device_entry) -> bool:
    """Delete device if not entities."""
    if not device_entry.via_device_id:
        _LOGGER.error(
            "You cannot delete the NVR device via the device delete method.  Please remove the integration instead"
        )
        return False
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HikvisionConfigEntry) -> bool:
    """Unload a config entry."""

    # Unload a config entry
    unload_ok = all(
        await asyncio.gather(
            *[hass.config_entries.async_forward_entry_unload(entry, platform) for platform in PLATFORMS]
        )
    )

    # Reset alarm server after it has been set
    device = entry.runtime_data
    ir.async_delete_issue(hass, DOMAIN, f"alarm_server_conflict_{entry.entry_id}")
    ir.async_delete_issue(hass, DOMAIN, f"native_camera_access_{entry.entry_id}")
    if explorer := hass.data.get(f"{DOMAIN}_explorer"):
        await explorer.close_entry(entry.entry_id)
    await device.async_close_relays()
    if device.alarm_server_owned:
        with suppress(Exception):
            current = await device.get_alarm_server()
            if alarm_server_matches(current, device.alarm_server_host):
                await device.set_alarm_server("http://0.0.0.0:80", "/")

    return unload_ok


def get_first_instance_unique_id(hass: HomeAssistant) -> int:
    """Get entry unique_id for first instance of integration."""
    entry = [entry for entry in hass.config_entries.async_entries(DOMAIN) if not entry.disabled_by][0]
    return entry.unique_id


async def async_migrate_entry(hass: HomeAssistant, config_entry: ConfigEntry):
    """Migrate old entry."""
    _LOGGER.debug("Migrating from version %s", config_entry.version)

    # 1 -> 2: Config entry unique_id format changed
    if config_entry.version == 1:
        unique_id = config_entry.unique_id
        if isinstance(unique_id, list) and len(unique_id) == 1 and isinstance(unique_id[0], list):
            new_unique_id = unique_id[0][1]
            hass.config_entries.async_update_entry(
                config_entry,
                data={**config_entry.data},
                unique_id=new_unique_id,
            )

        config_entry.version = 2

    # 2 -> 3: Delete previous alaram server sensor entities
    if config_entry.version == 2:
        old_keys = ["protocoltype", "ipaddress", "portno", "url"]
        entity_registry = er.async_get(hass)
        for key in old_keys:
            entity_id = f"sensor.{slugify(config_entry.unique_id)}_alarm_server_{key}"
            entity = entity_registry.async_get(entity_id)
            if entity and entity.platform == DOMAIN and entity.config_entry_id == config_entry.entry_id:
                entity_registry.async_remove(entity_id)

        hass.config_entries.async_update_entry(
            config_entry,
            version=3,
        )

    _LOGGER.debug(
        "Migration to version %s.%s successful",
        config_entry.version,
        config_entry.minor_version,
    )

    return True


def refresh_disabled_entities_in_registry(hass: HomeAssistant, device: HikvisionDevice):
    """Set disable state according to Notify Surveillance Center flag."""

    def update_entity(event, entity_format, platform):
        unique_id = entity_format.format(event.unique_id)
        entity_id = entity_registry.async_get_entity_id(platform, DOMAIN, unique_id)
        entity = entity_registry.async_get(entity_id) if entity_id else None
        if not entity or entity.config_entry_id != device.entry.entry_id:
            return
        if event.disabled and not entity.disabled:
            entity_registry.async_update_entity(entity_id, disabled_by=er.RegistryEntryDisabler.INTEGRATION)
        elif not event.disabled and entity.disabled_by == er.RegistryEntryDisabler.INTEGRATION:
            entity_registry.async_update_entity(entity_id, disabled_by=None)

    entity_registry = er.async_get(hass)
    for camera in device.cameras:
        for event in camera.events_info:
            update_entity(event, SWITCH_ENTITY_ID_FORMAT, "switch")
            update_entity(event, BINARY_SENSOR_ENTITY_ID_FORMAT, "binary_sensor")

    for event in device.events_info:
        update_entity(event, SWITCH_ENTITY_ID_FORMAT, "switch")
        update_entity(event, BINARY_SENSOR_ENTITY_ID_FORMAT, "binary_sensor")


async def _async_options_updated(hass, entry):
    """Apply stream and notification options after changes."""
    if entry.options != entry.runtime_data.applied_options:
        await hass.config_entries.async_reload(entry.entry_id)
