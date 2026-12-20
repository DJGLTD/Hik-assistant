"""Presence-aware mobile notifications for integration events."""

from datetime import UTC, datetime
import logging

from homeassistant.helpers import entity_registry as er

from .const import HIKVISION_EVENT

_LOGGER = logging.getLogger(__name__)


def all_away(hass, entities):
    """Require a known state for every selected presence entity."""
    if not entities:
        return False
    for entity in entities:
        state = hass.states.get(entity)
        if state is None or state.state in ("home", "on", "unknown", "unavailable"):
            return False
        if state.state == "off" and not entity.startswith("binary_sensor."):
            return False
        if not entity.startswith(("device_tracker.", "person.", "binary_sensor.")):
            return False
        if entity.startswith("binary_sensor.") and state.state != "off":
            return False
    return True


def setup_presence(hass, entry, device):
    """Subscribe once per entry and remove the listener on unload."""
    async def notify(event):
        if event.data.get("entry_id") != entry.entry_id:
            return
        options = entry.options
        service = options.get("notify_service", "")
        if not service.startswith("notify.") or not all_away(hass, options.get("presence_entities", [])):
            return
        channel = event.data.get("channel_id")
        camera = device.get_camera_by_id(channel) if channel else None
        entity_id = None
        if camera and camera.streams:
            unique = f"{device.device_info.serial_no.lower()}_{camera.streams[0].id}"
            from homeassistant.util import slugify
            entity_id = er.async_get(hass).async_get_entity_id("camera", entry.domain, slugify(unique))
        stamp = event.data.get("time") or datetime.now(UTC).isoformat()
        from urllib.parse import urlencode
        path = "/hik-assistant?" + urlencode({"entry": entry.entry_id, "channel": channel or 0, "time": stamp})
        live_path = "/hik-assistant?" + urlencode({"entry": entry.entry_id, "channel": channel or 0, "view": "live"})
        playback_path = path + "&view=playback"
        data = {"tag": f"hik-{entry.entry_id}-{channel}",
                "url": playback_path, "clickAction": playback_path,
                "actions": [{"action": "URI", "title": "Play event", "uri": playback_path},
                            {"action": "URI", "title": "Live view", "uri": live_path}]}
        if event.data.get("snapshot"):
            data["image"] = "/api/hikvision_next/explorer/snapshot/" + event.data["snapshot"]
        elif camera and camera.streams and (explorer := hass.data.get(f"{entry.domain}_explorer")):
            try:
                image = await device.get_camera_image(camera.streams[0], None, None)
                if image:
                    token = explorer.snapshot(image, entry.entry_id, channel)
                    data["image"] = "/api/hikvision_next/explorer/snapshot/" + token
            except Exception:
                _LOGGER.debug("CCTV notification snapshot unavailable")
        elif entity_id:
            data["image"] = f"/api/camera_proxy/{entity_id}"
        try:
            await hass.services.async_call("notify", service.split(".", 1)[1],
                {"title": "CCTV alert", "message": f"{event.data.get('camera_name', '')}: {event.data.get('event_id', '')}",
                 "data": data}, blocking=True)
        except Exception:
            _LOGGER.warning("CCTV notification delivery failed")
    entry.async_on_unload(hass.bus.async_listen(HIKVISION_EVENT, notify))
