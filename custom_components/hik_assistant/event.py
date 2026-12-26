"""Per-camera smart detection events for Home Assistant automations."""

from homeassistant.components.event import EventEntity
from homeassistant.core import Event, callback

from .const import HIKVISION_EVENT

DETECTIONS = {
    "linedetection": ("line_crossing", "Line crossing"),
    "fielddetection": ("intrusion_detection", "Intrusion detection"),
}


async def async_setup_entry(hass, entry, async_add_entities):
    """Expose incoming notifications independently of optional rule switches."""
    async_add_entities(
        CameraDetection(entry, camera.id, kind)
        for camera in entry.runtime_data.cameras
        for kind in DETECTIONS
    )


class CameraDetection(EventEntity):
    """Update the last occurrence even if the binary sensor remains on."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_icon = "mdi:motion-sensor"

    def __init__(self, entry, channel, kind):
        self._entry_id = entry.entry_id
        self._channel = channel
        self._kind = kind
        event_type, self._attr_name = DETECTIONS[kind]
        self._attr_event_types = [event_type]
        self._attr_unique_id = f"{entry.entry_id}_{channel}_{kind}"
        self._attr_device_info = entry.runtime_data.hass_device_info(channel)

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.hass.bus.async_listen(HIKVISION_EVENT, self._receive))

    @callback
    def _receive(self, event: Event):
        data = event.data
        if (data.get("entry_id") != self._entry_id or data.get("channel_id") != self._channel
                or data.get("event_id") != self._kind):
            return
        details = {key: data[key] for key in ("channel_id", "region_id", "detection_target") if key in data}
        self._trigger_event(self._attr_event_types[0], details)
        self.async_write_ha_state()
