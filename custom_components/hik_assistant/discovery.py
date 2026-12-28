"""Daily additive discovery of newly assigned NVR channels."""

from copy import copy
from datetime import timedelta
import logging

from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


def listen_for_cameras(hass, entry, add, factory, *, profiles=False):
    @callback
    def add_new(cameras):
        add(list(factory(cameras)))

    entry.async_on_unload(async_dispatcher_connect(hass, f"{DOMAIN}_added_{entry.entry_id}", add_new))
    if profiles:
        entry.async_on_unload(async_dispatcher_connect(hass, f"{DOMAIN}_profiles_{entry.entry_id}", add_new))


async def discover(hass, entry, device):
    """Stage the inventory independently. Partial responses must never remove devices."""
    probe = copy(device)
    probe.cameras = []
    probe.pending_initialization = True  # Optional stream profiles can return 404.
    known = {c.id for c in device.cameras if c.streams}
    await probe.get_cameras(known_channels=known)
    new = {c.id: c for c in probe.cameras if c.id not in known and c.streams}
    if not new:
        return
    probe.supported_events = await probe.get_supported_events({})
    for camera in new.values():
        camera.events_info = probe.get_device_event_capabilities(camera.id)
    if getattr(entry, "runtime_data", None) is not device:
        return
    added = []
    for camera in new.values():
        existing = device.get_camera_by_id(camera.id)
        if existing is None:
            added.append(camera)
        elif not existing.streams and existing.serial_no == camera.serial_no:
            existing.streams = camera.streams
            async_dispatcher_send(hass, f"{DOMAIN}_profiles_{entry.entry_id}", [existing])
    if added:
        device.cameras.extend(added)
        device.supported_events.extend(e for c in added for e in c.events_info)
        async_dispatcher_send(hass, f"{DOMAIN}_added_{entry.entry_id}", added)


def schedule_discovery(hass, entry):
    device = entry.runtime_data
    if not device.device_info.is_nvr:
        return

    async def check(_now):
        try:
            await discover(hass, entry, device)
        except Exception as err:
            _LOGGER.warning("Daily camera discovery failed (%s), keeping current cameras", type(err).__name__)

    entry.async_on_unload(async_track_time_interval(hass, check, timedelta(days=1)))
