"""Presence-aware mobile notifications for integration events."""

import asyncio
import base64
import binascii
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import logging
import re
from time import monotonic

from homeassistant.helpers import entity_registry as er
from homeassistant.util import slugify
from homeassistant.util import dt as dt_util

from .const import DOMAIN, HIKVISION_EVENT

_LOGGER = logging.getLogger(__name__)


async def recorded_event_image(hass, device, channel, stamp):
    """Try to extract the frame at the alert time from its recording."""
    from .event_frames import extract_frame
    from .explorer import parse_time, recording_at, safe_rtsp

    moment = parse_time(stamp)
    end = moment + timedelta(seconds=5)
    for attempt in range(2):
        row = await recording_at(device, channel, moment, end, moment)
        if row:
            return await extract_frame(hass, device, safe_rtsp(device, row["playbackURI"], moment, end), channel)
        if attempt == 0:
            await asyncio.sleep(2)
    return None


async def notification_recorded_image(hass, entry, device, event, stamp):
    """Share the paired access-event frame capture with the history worker."""
    explorer = hass.data.get(f"{entry.domain}_explorer")
    frames = getattr(explorer, "access_frames", None)
    if event.get("access_event_id") and frames:
        from .access_events import linked_events

        for item in frames.history():
            if (item["id"] == event["access_event_id"] and linked_events(
                    [item], explorer.data.get("access_links", []), entry.entry_id, event["channel_id"])):
                encoded = await frames.frame(item, entry, event["channel_id"])
                try:
                    return base64.b64decode(encoded, validate=True)
                except (ValueError, binascii.Error):
                    raise ValueError("Invalid cached event frame") from None
    previews = getattr(explorer, "recorded_previews", None)
    if previews and not event.get("access_event_id"):
        return await previews.frame(entry, event["channel_id"], stamp, retry=True)
    return await recorded_event_image(hass, device, event["channel_id"], stamp)


async def notification_event_frame(hass, entry, device, event, stamp, delays=(0, 5, 15, 30)):
    """Retry recent events while the recorder indexes their footage."""
    try:
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        age = (datetime.now(UTC) - moment).total_seconds()
        recent = 0 <= age <= 120
    except (AttributeError, TypeError, ValueError):
        recent = False
    for delay in delays if recent else delays[:1]:
        if delay:
            await asyncio.sleep(delay)
        try:
            image = await notification_recorded_image(hass, entry, device, event, stamp)
            if image:
                return image
        except Exception as err:
            _LOGGER.debug("CCTV event frame not ready (%s)", type(err).__name__)
    return None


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


def notification_services(options):
    """Resolve selected notification services, including older single-service settings."""
    values = options.get("notify_services")
    if values is None:
        values = [options.get("notify_service", "")]
    if not isinstance(values, list):
        return ()
    return tuple(sorted({value for value in values if isinstance(value, str)
                         and re.fullmatch(r"notify\.[a-z0-9_]+", value)}))


async def notification_permissions(hass, policy, service, entry_id, channel, *, restricted=False):
    """Resolve a mobile push recipient and check remote camera permissions."""
    if not restricted and not policy.get("enforce_panel_only") and not policy.get("users"):
        return {"live", "playback"}  # Existing installations without an access policy.
    registrations = hass.data.get("mobile_app", {}).get("config_entries", {})
    matches = [entry for entry in registrations.values()
               if isinstance(entry.data.get("device_name"), str)
               and service == "notify." + slugify("mobile_app_" + entry.data["device_name"])]
    if len(matches) != 1:
        return set()  # Group and custom services cannot establish a recipient identity.
    user_id = matches[0].data.get("user_id")
    if not isinstance(user_id, str) or not user_id:
        return set()
    user = await hass.auth.async_get_user(user_id)
    if not user or not user.is_active:
        return set()
    from .explorer import permitted

    # Push messages may be opened offsite, even when delivered on local Wi-Fi.
    return {permission for permission in ("live", "playback")
            if permitted(policy, user, channel, permission, None, entry_id)}


def notification_identity(entry, channel, event, stamp):
    """Group camera alerts while keeping each event independently actionable."""
    group = f"hik-{entry}-{channel}"
    identity = "\0".join(str(value or "") for value in (
        entry, channel, event.get("event_id"), stamp, event.get("detection_target"),
        event.get("access_event_id"),
    ))
    return group, f"{group}-{sha256(identity.encode()).hexdigest()[:20]}"


def notification_cooldown_key(channel, event):
    """Keep different paired doors and access event types independent."""
    key = (channel, str(event.get("event_id", "")), event.get("detection_target"))
    if event.get("event_id") == "access":
        return (*key, event.get("access_device_id"), event.get("event_label"))
    return key


def setup_presence(hass, entry, device):
    """Subscribe once per entry and remove the listener on unload."""
    last_sent = {}
    pending = set()
    active = True

    def unload():
        nonlocal active
        active = False
        for task in tuple(pending):
            task.cancel()

    async def handle_event(event):
        if not active:
            return
        task = asyncio.current_task()
        pending.add(task)
        try:
            await notify(event)
        finally:
            pending.discard(task)

    async def notify(event):
        if event.data.get("entry_id") != entry.entry_id:
            return
        options = entry.options
        services = notification_services(options)
        if not services or not all_away(hass, options.get("presence_entities", [])):
            return
        channel = event.data.get("channel_id")
        channels = options.get("notification_channels", [])
        events = options.get("notification_events", [])
        event_id = str(event.data.get("event_id", ""))
        if not channel or (channels and str(channel) not in channels) or (events and event_id not in events):
            return
        cooldown = max(0, min(3600, int(options.get("notification_cooldown", 30))))
        now = monotonic()
        event_key = notification_cooldown_key(channel, event.data)
        recipients = [service for service in services
                      if now - last_sent.get((*event_key, service), float("-inf")) >= cooldown]
        if not recipients:
            return
        # Reserve each recipient before extracting images to deduplicate concurrent alerts.
        for service in recipients:
            last_sent[(*event_key, service)] = now
        for old_key, sent_at in list(last_sent.items()):
            if now - sent_at > 3600:
                del last_sent[old_key]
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
        def alert_actions(event_path):
            return ([{"action": "URI", "title": "Play event", "uri": event_path}]
                    if event.data.get("time") else []) + [
                        {"action": "URI", "title": "Live view", "uri": live_path}]
        try:
            event_time = dt_util.as_local(datetime.fromisoformat(stamp.replace("Z", "+00:00"))).strftime("%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError, AttributeError):
            event_time = ""
        group, tag = notification_identity(entry.entry_id, channel, event.data, stamp)
        destination = playback_path if event.data.get("time") else live_path
        data = {"group": group, "tag": tag,
                **({"subtitle": event_time} if event_time else {}),
                "url": destination, "clickAction": destination,
                "actions": alert_actions(playback_path)}
        explorer = hass.data.get(f"{entry.domain}_explorer") if camera and camera.streams else None
        needs_frame = False
        if event.data.get("snapshot"):
            data["image"] = "/api/hik_assistant/explorer/snapshot/" + event.data["snapshot"]
        elif camera and camera.streams and explorer:
            needs_frame = True
        elif entity_id:
            data["image"] = f"/api/camera_proxy/{entity_id}"
            data["subtitle"] = (event_time + " · " if event_time else "") + "Current snapshot"
        if data.get("image"):
            data["attachment"] = {"url": data["image"], "content-type": "jpeg"}
        current_image = bool(data.get("subtitle", "").endswith("Current snapshot"))
        # Presence and configuration can change while the recorder prepares the image.
        async def deliver(service, payload):
            current = entry.options
            if (not active or notification_services(current) != services
                    or not all_away(hass, current.get("presence_entities", []))
                    or (current.get("notification_channels") and str(channel) not in current["notification_channels"])
                    or (current.get("notification_events") and event_id not in current["notification_events"])):
                return False
            try:
                explorer = getattr(hass, "data", {}).get(f"{DOMAIN}_explorer")
                policy = getattr(explorer, "data", {}).get("policy", {})
                grants = await notification_permissions(hass, policy, service, entry.entry_id, channel,
                                                        restricted=entry.options.get("panel_only", False))
                if not active or (getattr(explorer, "data", {}).get("policy", {}) is not policy and policy):
                    return False
                if not grants or ("live" not in grants and not event.data.get("time")):
                    return False
                outgoing = dict(payload)
                if current_image and "live" not in grants:
                    outgoing.pop("image", None)
                    outgoing.pop("attachment", None)
                    if "subtitle" in outgoing:
                        outgoing["subtitle"] = outgoing["subtitle"].removesuffix(" · Current snapshot")
                        if outgoing["subtitle"] == "Current snapshot":
                            outgoing.pop("subtitle")
                if "playback" not in grants:
                    # Event media is historical footage and requires playback access.
                    for field in ("image", "video", "attachment"):
                        outgoing.pop(field, None)
                    outgoing.update(url=live_path, clickAction=live_path,
                                    actions=[{"action": "URI", "title": "Live view", "uri": live_path}])
                elif "live" not in grants:
                    outgoing["actions"] = [a for a in outgoing.get("actions", []) if a.get("title") != "Live view"]
                await hass.services.async_call("notify", service.split(".", 1)[1],
                    {"title": "CCTV alert", "message": f"{event.data.get('camera_name', '')}: "
                     f"{event.data.get('event_label') or event.data.get('event_id', '')}",
                     "data": outgoing}, blocking=True)
                return True
            except Exception:
                _LOGGER.warning("CCTV notification delivery failed for a configured service")
                return False

        delivered = await asyncio.gather(*(deliver(service, data) for service in recipients))
        for service, success in zip(recipients, delivered):
            key = (*event_key, service)
            if not success and last_sent.get(key) == now:
                last_sent.pop(key, None)
        # Serialize updates to the same tag while preparing image and video in parallel.
        update_lock = asyncio.Lock()

        async def publish_update(changes, *, image_attachment=False):
            nonlocal data, current_image
            async with update_lock:
                data = {**data, **changes, "alert_once": True}
                if image_attachment:
                    current_image = changes.get("subtitle", "").endswith("Current snapshot")
                if image_attachment and not data.get("video"):
                    data["attachment"] = {"url": data["image"], "content-type": "jpeg"}
                await asyncio.gather(*(deliver(service, data) for service, success
                                       in zip(recipients, delivered) if success))

        async def prepare_image():
            image = None
            try:
                if event.data.get("time"):
                    try:
                        async with asyncio.timeout(55):
                            image = await notification_event_frame(hass, entry, device, event.data, stamp)
                    except Exception:
                        _LOGGER.debug("CCTV event frame unavailable")
                current_snapshot = False
                if not image:
                    async with asyncio.timeout(5):
                        image = await device.get_camera_image(camera.streams[0], None, None)
                    current_snapshot = bool(image)
                if image:
                    token = explorer.snapshot(image, entry.entry_id, channel, None if current_snapshot else stamp)
                    if token:
                        url = "/api/hik_assistant/explorer/snapshot/" + token
                        changes = {"image": url}
                        if current_snapshot:
                            changes["subtitle"] = (event_time + " · " if event_time else "") + "Current snapshot"
                        await publish_update(changes, image_attachment=True)
            except Exception:
                _LOGGER.debug("CCTV notification snapshot unavailable")

        async def prepare_video():
            explorer = getattr(hass, "data", {}).get(f"{entry.domain}_explorer")
            if explorer and channel:
                try:
                    # Allow post-roll, recorder indexing and a real-time export to finish.
                    async with asyncio.timeout(65):
                        clip = await explorer.clips.capture(hass, device, channel, stamp)
                    if clip and entry.options.get("notification_video", True):
                        token = explorer.clips.put(clip, entry.entry_id, channel, stamp)
                        video = "/api/hik_assistant/explorer/clip/" + token
                        clip_path = playback_path + "&clip=" + token
                        changes = {"url": clip_path, "clickAction": clip_path,
                                   "actions": alert_actions(clip_path)}
                        # Video attachments replace the image and are platform dependent.
                        # Keep the snapshot by default and open the clip through the action.
                        if entry.options.get("notification_video_attachment", False):
                            changes.update({"video": video,
                                            "attachment": {"url": video, "content-type": "mpeg4"}})
                        await publish_update(changes)
                except Exception as err:
                    _LOGGER.debug("CCTV notification clip unavailable (%s)", type(err).__name__)

        jobs = []
        if needs_frame and any(delivered):
            jobs.append(prepare_image())
        if options.get("notification_video", True) and event.data.get("time") and any(delivered):
            jobs.append(prepare_video())
        if jobs:
            await asyncio.gather(*jobs)
    entry.async_on_unload(hass.bus.async_listen(HIKVISION_EVENT, handle_event))
    entry.async_on_unload(unload)
