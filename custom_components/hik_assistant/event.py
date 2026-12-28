"""Per-camera smart detection events for Home Assistant automations."""

from time import monotonic

from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.components.event import EventEntity
from homeassistant.core import Event, callback

from .alert_feed import FEED, listen
from .const import HIKVISION_EVENT

DETECTIONS = {
    "linedetection": ("line_crossing", "Line crossing"),
    "fielddetection": ("intrusion_detection", "Intrusion detection"),
}


async def async_setup_entry(hass, entry, async_add_entities):
    """Expose incoming notifications independently of optional rule switches."""
    from .discovery import listen_for_cameras
    listen_for_cameras(hass, entry, async_add_entities, lambda cameras: (
        CameraDetection(entry, c.id, kind) for c in cameras for kind in DETECTIONS
    ))
    async_add_entities(
        CameraDetection(entry, camera.id, kind)
        for camera in entry.runtime_data.cameras
        for kind in DETECTIONS
    )
    if entry.runtime_data.cameras or entry.runtime_data.device_info.is_nvr:
        entry.async_create_background_task(hass, listen(hass, entry.runtime_data), "Hik smart alerts")


class CameraDetection(EventEntity):
    """Update the last occurrence even if the binary sensor remains on."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_icon = "mdi:motion-sensor"

    def __init__(self, entry, channel, kind):
        self._entry_id = entry.entry_id
        self._channel = channel
        self._kind = kind
        self._recent = {}
        event_type, self._attr_name = DETECTIONS[kind]
        self._attr_event_types = [event_type]
        self._attr_unique_id = f"{entry.entry_id}_{channel}_{kind}"
        self._attr_device_info = entry.runtime_data.hass_device_info(channel)

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.hass.bus.async_listen(HIKVISION_EVENT, self._receive))
        self.async_on_remove(async_dispatcher_connect(self.hass, FEED + self._entry_id, self._stream))

    @callback
    def _stream(self, data):
        self._record(data, "feed")

    @callback
    def _receive(self, event: Event):
        self._record(event.data, "push")

    def _record(self, data, source):
        if (data.get("entry_id") != self._entry_id or data.get("channel_id") != self._channel
                or data.get("event_id") != self._kind):
            return
        # Match across transports only. Never collapse successive push notifications.
        now = monotonic()
        key = (data.get("time"), data.get("region_id") or 0)
        self._recent = {k: v for k, v in self._recent.items() if now - v[1] < (10 if k[0] else 1)}
        if key in self._recent and self._recent[key][0] != source:
            del self._recent[key]
            return
        self._recent[key] = (source, now)
        details = {key: data[key] for key in ("channel_id", "region_id", "detection_target") if key in data}
        self._trigger_event(self._attr_event_types[0], details)
        self.async_write_ha_state()
