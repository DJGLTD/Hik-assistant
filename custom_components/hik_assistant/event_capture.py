"""Prepare missing event screenshots without waiting for the dashboard."""

import asyncio
from datetime import UTC, datetime
import logging

from homeassistant.core import callback

from .const import DOMAIN, HIKVISION_EVENT
from .event_snapshots import snapshot_stamp

_LOGGER = logging.getLogger(__name__)
MAX_PENDING = 64


def setup_event_capture(hass, entry, device, explorer):
    """Capture recent camera events and cancel work when the recorder unloads."""
    pending = {}
    closed = False

    async def capture(channel, stamp):
        for delay in (0, 5, 15, 30):
            if delay:
                await asyncio.sleep(delay)
            try:
                image = await explorer.recorded_previews.frame(entry, channel, stamp, retry=bool(delay))
                if not closed:
                    token = explorer.snapshot(image, entry.entry_id, channel, stamp)
                    if token:
                        # Open viewers can replace a failed thumbnail as soon as
                        # the recorder's indexed frame becomes available.
                        hass.bus.async_fire(f"{DOMAIN}_event_image_ready", {
                            "entry_id": entry.entry_id, "channel_id": channel,
                        })
                return
            except Exception as err:
                _LOGGER.debug("Event screenshot not ready for channel %s (%s)", channel, type(err).__name__)

    @callback
    def receive(event):
        data = event.data
        if closed or data.get("entry_id") != entry.entry_id or data.get("snapshot") or data.get("event_id") == "access":
            return
        channel = data.get("channel_id")
        stamp = snapshot_stamp(data.get("time"))
        if type(channel) is not int or not stamp or not device.get_camera_by_id(channel):
            return
        age = (datetime.now(UTC) - datetime.fromisoformat(stamp)).total_seconds()
        if not -5 <= age <= 120:
            return
        if stamp in explorer.snapshots.event_index(entry.entry_id, channel):
            return
        key = (channel, stamp)
        if key in pending or len(pending) >= MAX_PENDING:
            return
        task = hass.async_create_background_task(capture(channel, stamp), f"Hik Assistant event image {channel}")
        pending[key] = task
        task.add_done_callback(lambda done: pending.pop(key, None))

    unsubscribe = hass.bus.async_listen(HIKVISION_EVENT, receive)

    @callback
    def stop():
        nonlocal closed
        closed = True
        unsubscribe()
        for task in pending.values():
            task.cancel()
        pending.clear()

    entry.async_on_unload(stop)
