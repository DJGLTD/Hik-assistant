"""Optional bridge to AK Access Control's retained event history."""

import asyncio
import base64
from datetime import UTC, datetime, timedelta
import hashlib
import logging
import math

from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

_LOGGER = logging.getLogger(__name__)
AK_DOMAIN = "akuvox_ac"
MAX_FRAMES = 100
MAX_BYTES = 32 * 1024 * 1024


def normalize_event(raw):
    """Project only the fields needed for CCTV, excluding credentials and raw logs."""
    if not isinstance(raw, dict):
        return None
    try:
        stamp = float(raw["_t"])
    except (KeyError, TypeError, ValueError):
        return None
    if not math.isfinite(stamp) or not 0 < stamp < 253402300799:
        return None
    key, device = raw.get("_key"), raw.get("_device_id")
    if not key or not device:
        return None
    return {
        "id": hashlib.sha256(str(key).encode()).hexdigest(),
        "device": str(device)[:128],
        "device_name": str(raw.get("_device") or device)[:128],
        "category": str(raw.get("_category") or "system")[:32],
        "type": str(raw.get("EventType") or raw.get("Type") or raw.get("Result") or "Access event")[:96],
        "time": datetime.fromtimestamp(stamp, UTC).isoformat(),
        "stamp": stamp,
    }


def history_events(hass, start=None, end=None):
    """Read AK's optional history store. Older versions may lack this store."""
    root = hass.data.get(AK_DOMAIN)
    history = root.get("access_history") if isinstance(root, dict) else None
    if not callable(getattr(history, "snapshot", None)):
        return []
    result = []
    for raw in history.snapshot():
        event = normalize_event(raw)
        if event and (start is None or event["stamp"] >= start) and (end is None or event["stamp"] <= end):
            result.append(event)
    return result


def linked_events(events, links, entry, channel):
    """Match explicitly paired devices and categories to one camera."""
    return [event for event in events if any(
        link.get("device") == event["device"] and link.get("entry") == entry
        and link.get("channel") == channel
        and link.get("category", "all") in ("all", event["category"])
        and link.get("type", "all") in ("all", event["type"])
        for link in links)]


class AccessFrames:
    """Capture a bounded cache of recorded frames for newly linked AK events."""

    def __init__(self, hass, explorer):
        self.hass = hass
        self.explorer = explorer
        self.store = Store(hass, 1, "hikvision_next.access_frames")
        self.frames = {}
        self.attempts = {}
        self.since = datetime.now(UTC).timestamp() - 120
        self.lock = asyncio.Lock()

    async def setup(self):
        self.frames = await self.store.async_load() or {}
        self.unsub = async_track_time_interval(self.hass, self.tick, timedelta(seconds=20))

    @staticmethod
    def key(event_id, entry, channel):
        return f"{event_id}:{entry}:{channel}"

    async def frame(self, event, entry, channel):
        """Read a recorded frame, using the same authenticated playback relay as review."""
        from .event_frames import extract_frame
        from .explorer import recording_query, safe_rtsp, select_recording, xml_items
        from .hikvision_device import recording_channel

        key = self.key(event["id"], entry.entry_id, channel)
        if key in self.frames:
            return self.frames[key]["image"]
        async with self.lock:
            if key in self.frames:
                return self.frames[key]["image"]
            device = getattr(entry, "runtime_data", None)
            if not device or not device.get_camera_by_id(channel):
                raise ValueError("Camera unavailable")
            moment = datetime.fromtimestamp(event["stamp"], UTC)
            end = moment + timedelta(seconds=5)
            raw = await device.request("POST", "ContentMgmt/search", present="xml",
                                       data=recording_query(channel, moment, end))
            rows = [item for item in xml_items(raw, "searchMatchItem")
                    if recording_channel(item.get("playbackURI")) == channel]
            uri = select_recording(rows, moment.isoformat())
            if not uri:
                raise ValueError("No recording at the access event time")
            image = await extract_frame(self.hass, device, safe_rtsp(device, uri, moment, end), channel)
            encoded = base64.b64encode(image).decode("ascii")
            self.frames[key] = {"image": encoded, "time": event["stamp"]}
            while len(self.frames) > MAX_FRAMES or sum(len(v["image"]) for v in self.frames.values()) > MAX_BYTES:
                oldest = min(self.frames, key=lambda k: self.frames[k]["time"])
                del self.frames[oldest]
            self.store.async_delay_save(lambda: self.frames, 5)
            return encoded

    async def tick(self, now):
        """Retry recent events after the recorder has had time to index them."""
        if self.lock.locked():
            return
        links = self.explorer.data.get("access_links", [])
        if not links:
            return
        timestamp = now.timestamp()
        for event in history_events(self.hass, max(self.since, timestamp - 300), timestamp - 15):
            for link in links:
                if not linked_events([event], [link], link["entry"], link["channel"]):
                    continue
                entry = self.hass.config_entries.async_get_entry(link["entry"])
                if not entry or entry.domain != "hikvision_next":
                    continue
                key = self.key(event["id"], entry.entry_id, link["channel"])
                if key in self.frames:
                    continue
                if self.attempts.get(key, 0) > timestamp - 60:
                    continue
                self.attempts = {k: t for k, t in self.attempts.items() if t > timestamp - 300}
                self.attempts[key] = timestamp
                try:
                    await self.frame(event, entry, link["channel"])
                except Exception as err:
                    _LOGGER.debug("Access event frame unavailable (%s)", type(err).__name__)
                # Process at most one recording per tick to limit recorder load.
                return
