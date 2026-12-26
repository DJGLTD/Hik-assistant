"""Optional bridge to AK Access Control's retained event history."""

import asyncio
import base64
from datetime import UTC, datetime, timedelta
import hashlib
import logging
import math
from time import monotonic, time

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import callback

from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from .const import HIKVISION_EVENT

_LOGGER = logging.getLogger(__name__)
AK_DOMAIN = "akuvox_ac"
AK_EVENT_HINTS = ("akuvox_non_key_access_granted", "akuvox_inbound_call")
MAX_FRAMES = 100
MAX_BYTES = 32 * 1024 * 1024
MAX_EVENTS = 5000
EVENT_RETENTION = 30 * 86400
ACCESS_OUTCOMES = ("granted", "denied", "dialed", "received", "missed", "forwarded")


def event_outcome(raw):
    """Recognize AK's explicit access results and call types without retaining raw data."""
    result = str(raw.get("Result") or "").strip().casefold()
    if result in ("access granted", "granted"):
        return "granted"
    if result in ("access denied", "denied"):
        return "denied"
    call = str(raw.get("CallType") or "").strip().casefold()
    return call if call in ("dialed", "received", "missed", "forwarded") else "unknown"


def event_actor(raw):
    """Accept display names only, never infer an operator from another event."""
    fields = ("LinkedUserName", "linked_user_name", "linkedUserName", "_user_name",
              "HomeAssistantUserName", "home_assistant_user_name", "ha_user_name",
              "TriggeredBy", "triggered_by", "UserName", "user_name", "userName")
    if raw.get("_category") == "access":
        fields += ("Name", "User")
    if not any(raw.get(field) for field in fields):
        return None
    private = {str(value).strip().casefold() for key, value in raw.items()
               if str(key).replace("_", "").casefold() in {
                   "pin", "password", "passcode", "credential", "cardno", "cardnumber",
                   "digits", "userid", "code", "dtmf", "callnumber", "callno", "sipnumber",
               } and value}
    for field in fields:
        value = raw.get(field)
        if not isinstance(value, str):
            continue
        name = " ".join(value.split())
        if (not name or len(name) > 96 or name.casefold() in private
                or name.casefold() in {"none", "unknown", "null", "n/a", "anonymous"}
                or not all(ch.isalpha() or ch in " .-'’" for ch in name)
                or not any(ch.isalpha() for ch in name)):
            continue
        return name
    return None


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
    actor = event_actor(raw)
    return {
        **({"actor": actor} if actor else {}),
        "id": hashlib.sha256(str(key).encode()).hexdigest(),
        "device": str(device)[:128],
        "device_name": str(raw.get("_device") or device)[:128],
        "category": str(raw.get("_category") or "system")[:32],
        "type": str(raw.get("EventType") or raw.get("Type") or raw.get("Event")
                    or raw.get("EventCategory") or raw.get("Result") or "Access event")[:96],
        "outcome": event_outcome(raw),
        "time": datetime.fromtimestamp(stamp, UTC).isoformat(),
        "stamp": stamp,
    }


def history_events(hass, start=None, end=None):
    """Read AK's optional history store. Older versions may lack this store."""
    root = hass.data.get(AK_DOMAIN)
    history = root.get("access_history") if isinstance(root, dict) else None
    if not callable(getattr(history, "snapshot", None)):
        return []
    # Current AK versions can filter before copying their history. Older
    # versions expose only snapshot(), so retain the local filtering below.
    if start is None:
        rows = history.snapshot()
    else:
        try:
            rows = history.snapshot(min_timestamp=start)
        except TypeError:
            rows = history.snapshot()
    result = []
    for raw in rows:
        event = normalize_event(raw)
        if event and (start is None or event["stamp"] >= start) and (end is None or event["stamp"] <= end):
            result.append(event)
    return result


def matches_link(event, link):
    """Match a paired event, including its optional outcome filter."""
    return (link.get("device") == event["device"]
            and link.get("category", "all") in ("all", event["category"])
            and link.get("type", "all") in ("all", event["type"])
            and link.get("outcome", "all") in ("all", event.get("outcome", "unknown")))


def linked_events(events, links, entry, channel):
    """Match explicitly paired devices and categories to one camera."""
    by_device = {}
    for link in links:
        if link.get("entry") == entry and link.get("channel") == channel:
            by_device.setdefault(link.get("device"), []).append(link)
    return [event for event in events if any(matches_link(event, link)
        for link in by_device.get(event["device"], []))]


def access_signature(events):
    """Return an order-independent revision for a set of linked events."""
    rows = {(event["id"], event.get("actor") or "") for event in events}
    return hashlib.sha256(repr(sorted(rows)).encode()).hexdigest()


def access_event_types(events):
    """List observed event types by access device and category for pairing."""
    return [{"device": device, "category": category, "type": event_type}
            for device, category, event_type in sorted({
                (event["device"], event["category"], event["type"]) for event in events
            })]


class AccessFrames:
    """Capture a bounded cache of recorded frames for newly linked AK events."""

    def __init__(self, hass, explorer):
        self.hass = hass
        self.explorer = explorer
        self.store = Store(hass, 1, "hik_assistant.access_frames")
        self.event_store = Store(hass, 1, "hik_assistant.linked_access_events")
        self.events = {}
        self.last_archive = None
        self.frames = {}
        self.attempts = {}
        self.failures = {}
        self.evicted = set()
        self.last_links = None
        self.tick_lock = asyncio.Lock()
        self.capture_slots = asyncio.Semaphore(2)
        self.pending = {}
        self.notification_seen = {}
        self.notification_links = set()
        self._history_cache = None
        self._history_cached_at = 0

    async def setup(self):
        self.frames = await self.store.async_load() or {}
        self.events = await self.event_store.async_load() or {}
        # Establish the baseline before listening so a new event arriving during
        # startup is not mistaken for retained history.
        self.notify_new_access_events(self.explorer.data.get("access_links", []), time())
        self.unsub = async_track_time_interval(self.hass, self.tick, timedelta(seconds=5))
        self.hint_task = None
        self.hint_pending = False
        self.closed = False
        self.hint_unsubs = [self.hass.bus.async_listen(kind, self.access_hint) for kind in AK_EVENT_HINTS]
        self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self.stop)

    @callback
    def access_hint(self, event):
        """Use AK's live signals to refresh paired history promptly."""
        device = event.data.get("entry_id")
        if self.closed or not device or not any(link.get("device") == device
                                 for link in self.explorer.data.get("access_links", [])):
            return
        self.hint_pending = True
        if self.hint_task is None or self.hint_task.done():
            self.hint_task = self.hass.async_create_background_task(
                self.refresh_from_hint(), "Hik Assistant access event refresh")

    async def refresh_from_hint(self):
        """Allow AK history to be ingested and deduplicate through the normal path."""
        while self.hint_pending:
            self.hint_pending = False
            for delay in (0, 0.5, 2):
                if delay:
                    await asyncio.sleep(delay)
                self._history_cache = None
                self.notify_new_access_events(self.explorer.data.get("access_links", []), time())

    @callback
    def stop(self, _event=None):
        """Release listeners and pending refresh work on Home Assistant shutdown."""
        if self.closed:
            return
        self.closed = True
        self.unsub()
        for unsubscribe in self.hint_unsubs:
            unsubscribe()
        if self.hint_task:
            self.hint_task.cancel()

    def history(self, start=None, end=None):
        """Combine retained linked events with AK's current history."""
        events = {event["id"]: event for event in self.events.values()
                  if (start is None or event["stamp"] >= start)
                  and (end is None or event["stamp"] <= end)}
        events.update({event["id"]: event for event in history_events(self.hass, start, end)})
        return list(events.values())

    def linked_history(self, links, entry, channel, start=None, end=None):
        """Share a short-lived history snapshot across dashboard viewers."""
        links = [link for link in links if link.get("entry") == entry and link.get("channel") == channel]
        if not links:
            return []
        now = monotonic()
        if self._history_cache is None or now - self._history_cached_at >= 2:
            self._history_cache = self.history()
            self._history_cached_at = now
        events = (event for event in self._history_cache
                  if (start is None or event["stamp"] >= start)
                  and (end is None or event["stamp"] <= end))
        return linked_events(events, links, entry, channel)

    def _archive(self, events, links, timestamp):
        """Retain only explicitly paired events within the retention window."""
        by_device = {}
        for link in links:
            by_device.setdefault(link.get("device"), []).append(link)
        retained = {key: event for key, event in self.events.items()
                    if timestamp - EVENT_RETENTION <= event["stamp"] <= timestamp}
        for event in events:
            if any(matches_link(event, link) for link in by_device.get(event["device"], [])):
                retained[event["id"]] = event
        if len(retained) > MAX_EVENTS:
            retained = dict(sorted(retained.items(), key=lambda item: item[1]["stamp"],
                                   reverse=True)[:MAX_EVENTS])
        if retained != self.events:
            self.events = retained
            self._history_cache = None
            self.event_store.async_delay_save(lambda: self.events, 5)

    @staticmethod
    def key(event_id, entry, channel):
        return f"{event_id}:{entry}:{channel}"

    async def frame(self, event, entry, channel):
        """Read a recorded frame, using the same authenticated playback relay as review."""
        key = self.key(event["id"], entry.entry_id, channel)
        if key in self.frames:
            return self.frames[key]["image"]
        task = self.pending.get(key)
        if task is None:
            task = asyncio.create_task(self._capture(key, event, entry, channel))
            self.pending[key] = task
            task.add_done_callback(lambda done: self.pending.pop(key, None))
        return await asyncio.shield(task)

    async def _capture(self, key, event, entry, channel):
        """Limit simultaneous recorder playback requests across all callers."""
        from .event_frames import extract_frame
        from .explorer import recording_at, safe_rtsp

        async with self.capture_slots:
            if key in self.frames:
                return self.frames[key]["image"]
            device = getattr(entry, "runtime_data", None)
            if not device or not device.get_camera_by_id(channel):
                raise ValueError("Camera unavailable")
            moment = datetime.fromtimestamp(event["stamp"], UTC)
            end = moment + timedelta(seconds=5)
            row = await recording_at(device, channel, moment, end, moment)
            if not row:
                raise ValueError("No recording at the access event time")
            image = await extract_frame(self.hass, device, safe_rtsp(device, row["playbackURI"], moment, end), channel)
            encoded = base64.b64encode(image).decode("ascii")
            self.frames[key] = {"image": encoded, "time": event["stamp"]}
            while len(self.frames) > MAX_FRAMES or sum(len(v["image"]) for v in self.frames.values()) > MAX_BYTES:
                oldest = min(self.frames, key=lambda k: self.frames[k]["time"])
                del self.frames[oldest]
                self.evicted.add(oldest)
            self.store.async_delay_save(lambda: self.frames, 5)
            return encoded

    async def tick(self, now):
        """Retry recent events after the recorder has had time to index them."""
        # Notify on every tick, even while a previous image batch is waiting
        # for the recorder. Otherwise the notification window can expire.
        self.notify_new_access_events(self.explorer.data.get("access_links", []), now.timestamp())
        if self.tick_lock.locked():
            return
        async with self.tick_lock:
            await self._process_recent(now)

    def notify_new_access_events(self, links, timestamp):
        """Forward new paired access events without replaying retained history."""
        if not links:
            self.notification_links = set()
            self.notification_seen.clear()
            return
        self.notification_seen = {key: stamp for key, stamp in self.notification_seen.items()
                                  if timestamp - stamp <= 300}
        recent = history_events(self.hass, timestamp - 120, timestamp)
        current_links = set()
        for link in links:
            entry_id, channel = link.get("entry"), link.get("channel")
            link_key = (entry_id, channel, link.get("device"), link.get("category", "all"),
                        link.get("type", "all"), link.get("outcome", "all"))
            current_links.add(link_key)
            for event in linked_events(recent, [link], entry_id, channel):
                key = self.key(event["id"], entry_id, channel)
                if key in self.notification_seen:
                    continue
                self.notification_seen[key] = timestamp
                if link_key not in self.notification_links or timestamp - event["stamp"] > 30:
                    continue
                entry = self.hass.config_entries.async_get_entry(entry_id)
                device = getattr(entry, "runtime_data", None)
                camera = device.get_camera_by_id(channel) if device else None
                if not camera or entry.domain != "hik_assistant":
                    continue
                self.hass.bus.async_fire(HIKVISION_EVENT, {
                    "entry_id": entry_id, "channel_id": channel, "camera_name": camera.name,
                    "event_id": "access", "event_label": event["type"] + (
                        " · " + event["outcome"] if event.get("outcome", "unknown") != "unknown" else ""),
                    "time": event["time"],
                    "access_event_id": event["id"], "access_device_id": event["device"],
                })
        self.notification_links = current_links

    async def _process_recent(self, now):
        """Backfill the newest linked events without requiring a dashboard viewer."""
        links = self.explorer.data.get("access_links", [])
        timestamp = now.timestamp()
        link_signature = repr(sorted((str(link.get("device")), str(link.get("entry")),
                                      str(link.get("channel")), str(link.get("category")),
                                      str(link.get("type")), str(link.get("outcome", "all"))) for link in links))
        if link_signature != self.last_links:
            self.last_archive = None
            self.last_links = link_signature
        if self.last_archive is None or timestamp - self.last_archive >= 60:
            start = (timestamp - EVENT_RETENTION if self.last_archive is None
                     else self.last_archive - 120)
            self._archive(history_events(self.hass, start, timestamp), links, timestamp)
            self.last_archive = timestamp
        if not links:
            return
        by_device = {}
        for link in links:
            by_device.setdefault(link["device"], []).append(link)
        candidates = {}
        events = {event["id"]: event for event in self.events.values()
                  if timestamp - EVENT_RETENTION <= event["stamp"] <= timestamp - 15}
        events.update({event["id"]: event for event in history_events(self.hass, timestamp - 300, timestamp - 15)})
        for event in events.values():
            for link in by_device.get(event["device"], []):
                if not linked_events([event], [link], link["entry"], link["channel"]):
                    continue
                entry = self.hass.config_entries.async_get_entry(link["entry"])
                if not entry or entry.domain != "hik_assistant":
                    continue
                key = self.key(event["id"], entry.entry_id, link["channel"])
                candidates[key] = (event, entry, link["channel"])

        # Match the frame cache capacity and favor recent events. Failed requests
        # back off so unavailable recordings do not repeatedly load the recorder.
        keys = sorted(candidates, key=lambda k: candidates[k][0]["stamp"], reverse=True)[:MAX_FRAMES]
        eligible = set(keys)
        self.evicted.intersection_update(eligible)
        self.attempts = {k: v for k, v in self.attempts.items() if k in eligible}
        self.failures = {k: v for k, v in self.failures.items() if k in eligible}
        ready = [key for key in keys if key not in self.frames and key not in self.evicted and
                 timestamp - self.attempts.get(key, 0) >= min(3600, 30 * 2 ** min(self.failures.get(key, 0), 7))]

        async def capture(key, event, entry, channel):
            self.attempts[key] = timestamp
            try:
                await self.frame(event, entry, channel)
                self.failures.pop(key, None)
            except Exception as err:
                self.failures[key] = self.failures.get(key, 0) + 1
                _LOGGER.debug("Access event frame unavailable (%s)", type(err).__name__)

        selected = ready[:8]
        await asyncio.gather(*(capture(key, *candidates[key]) for key in selected))
