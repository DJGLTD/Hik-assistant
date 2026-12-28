"""Platform for binary sensor integration."""

from __future__ import annotations

from homeassistant.components.binary_sensor import ENTITY_ID_FORMAT, BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.const import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HikvisionConfigEntry
from .alert_feed import STATUS
from .const import EVENTS
from .hikvision_device import HikvisionDevice
from .isapi import EventInfo
from .isapi.const import EVENT_IO


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HikvisionConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add binary sensors for hikvision events states."""

    device = entry.runtime_data

    entities = [AlertFeedStatus(device)] if device.cameras or device.device_info.is_nvr else []

    # Video Events
    for camera in device.cameras:
        for event in camera.events_info:
            entities.append(EventBinarySensor(device, camera.id, event))

    # General Events
    for event in device.events_info:
        entities.append(EventBinarySensor(device, 0, event))

    from .discovery import listen_for_cameras
    listen_for_cameras(hass, entry, async_add_entities, lambda cameras: (
        EventBinarySensor(device, c.id, event) for c in cameras for event in c.events_info
    ))
    async_add_entities(entities)


class EventBinarySensor(BinarySensorEntity):
    """Event detection sensor."""

    _attr_has_entity_name = True
    _attr_is_on = False

    def __init__(self, device: HikvisionDevice, device_id: int, event: EventInfo) -> None:
        """Initialize."""
        self._attr_unique_id = ENTITY_ID_FORMAT.format(event.unique_id)
        self.entity_id = ENTITY_ID_FORMAT.format(f"hik_assistant_{event.unique_id}")
        self._attr_translation_key = event.id
        if event.id == EVENT_IO:
            self._attr_translation_placeholders = {"io_port_id": event.io_port_id}
        self._attr_device_class = EVENTS[event.id]["device_class"]
        self._attr_device_info = device.hass_device_info(device_id)
        self._attr_entity_registry_enabled_default = not event.disabled


class AlertFeedStatus(BinarySensorEntity):
    """Connected after receiving an alert document, including a heartbeat."""

    _attr_has_entity_name = True
    _attr_name = "Smart alert feed"
    _attr_should_poll = False
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, device):
        self._device = device
        self._attr_unique_id = f"{device.entry.entry_id}_smart_alert_feed"
        self._attr_device_info = device.hass_device_info()

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self._attr_is_on = getattr(self._device, "feed_connected", False)
        self.async_on_remove(async_dispatcher_connect(
            self.hass, STATUS + self._device.entry.entry_id, self._update_status))

    @callback
    def _update_status(self, connected):
        self._attr_is_on = connected
        self.async_write_ha_state()
