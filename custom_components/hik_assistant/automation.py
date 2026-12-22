"""Administrator services for CCTV automations and integrations."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import httpx
import voluptuous as vol
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service

from .const import DOMAIN


def search_window(start, end, days):
    """Validate an aware search window."""
    from .explorer import parse_time

    try:
        start, end = parse_time(start), parse_time(end)
    except (ValueError, TypeError, AttributeError) as err:
        raise HomeAssistantError("Search timestamps must include a timezone.") from err
    if end <= start or end - start > timedelta(days=days):
        raise HomeAssistantError(f"Choose a search range of up to {days} day(s).")
    return start, end


def result_summaries(result, channels):
    """Return only useful result metadata from recorder search responses."""
    from .explorer import normalize_search_rows

    result = normalize_search_rows(result, set(channels))
    rows = []
    for key in ("matchResults", "targetInfo", "targets"):
        for row in result.get(key, []):
            rows.append({field: row[field] for field in
                         ("channelID", "targetType", "similarity", "startTime", "endTime", "picTime", "time")
                         if field in row})
    return rows


def setup_automation_services(hass):
    """Register admin-only search and review actions for automations."""
    common = {vol.Required("config_entry_id"): str, vol.Required("channel"): vol.All(int, vol.Range(min=1))}
    window = {vol.Required("start"): cv.string, vol.Required("end"): cv.string}
    similarity = {vol.Optional("similarity", default=60): vol.All(int, vol.Range(min=0, max=100))}

    def context(call, channels=None):
        entry = hass.config_entries.async_get_entry(call.data["config_entry_id"])
        device = getattr(entry, "runtime_data", None)
        ex = hass.data.get(f"{DOMAIN}_explorer")
        if not entry or entry.domain != DOMAIN or not device or not ex:
            raise HomeAssistantError("Hik Assistant recorder is unavailable.")
        selected = channels or [call.data["channel"]]
        if any(not device.get_camera_by_id(channel) for channel in selected):
            raise HomeAssistantError("Unknown camera channel.")
        return entry, device, ex

    async def actor(call):
        user = await hass.auth.async_get_user(call.context.user_id) if call.context.user_id else None
        return user or SimpleNamespace(id="system", name="Home Assistant automation")

    async def plates(call):
        from .explorer import DeviceSearchError, recorder_plates

        entry, device, ex = context(call)
        start, end = search_window(call.data["start"], call.data["end"], 7)
        channel = call.data["channel"]
        ex.audit(await actor(call), "automation_plates", entry.entry_id, channel, f"{start.isoformat()} – {end.isoformat()}")
        try:
            items, page = await recorder_plates(device, channel, start, end, call.data.get("page", {}))
        except (DeviceSearchError, httpx.HTTPError, ValueError) as err:
            raise HomeAssistantError("Recorder ANPR search failed.") from err
        needle = call.data.get("plate", "").strip().casefold()
        return {"detections": [{k: v for k, v in item.items() if k != "image"} for item in items
                               if needle in str(item.get("licensePlate", "")).casefold()],
                "next_page": page}

    async def seek(call):
        from .explorer import DeviceSearchError, text_search

        channels = call.data["channels"]
        entry, device, ex = context(call, channels)
        start, end = search_window(call.data["start"], call.data["end"], 7)
        payload = {"channelList": channels, "startTime": start.isoformat(timespec="seconds"),
                   "endTime": end.isoformat(timespec="seconds"), "text": call.data["text"],
                   "language": call.data["language"], "similarity": call.data["similarity"]}
        if call.data.get("type"):
            payload["type"] = [call.data["type"]]
        user = await actor(call)
        for channel in channels:
            ex.audit(user, "automation_acuseek", entry.entry_id, channel,
                     f'{start.isoformat()} – {end.isoformat()} · {call.data["text"]}')
        try:
            result = await text_search(device, payload, call.data["similarity"])
        except (DeviceSearchError, httpx.HTTPError, ValueError) as err:
            raise HomeAssistantError(str(err) if isinstance(err, DeviceSearchError) else "AcuSeek failed.") from err
        return {"results": result_summaries(result, channels)}

    async def similar(call):
        from .explorer import DeviceSearchError, picture_search
        from .presence import recorded_event_image

        channels = call.data["channels"]
        entry, device, ex = context(call, channels)
        source = call.data["source_channel"]
        if not device.get_camera_by_id(source):
            raise HomeAssistantError("Unknown source camera channel.")
        start, end = search_window(call.data["start"], call.data["end"], 7)
        from .explorer import parse_time
        from .event_frames import normalized_rect
        try:
            moment = parse_time(call.data["event_time"])
            rect = normalized_rect(call.data["rect"]) if "rect" in call.data else None
        except (ValueError, TypeError, KeyError, AttributeError) as err:
            raise HomeAssistantError("Invalid event time or target rectangle.") from err
        user = await actor(call)
        for channel in set(channels + [source]):
            ex.audit(user, "automation_acusearch", entry.entry_id, channel, moment.isoformat())
        try:
            async with asyncio.timeout(45):
                image = await recorded_event_image(hass, device, source, moment.isoformat())
            if not image:
                raise ValueError("No recorded frame")
            ref = {"image": image, "target": {"type": call.data["type"], "rect": rect}}
            result = await picture_search(device, ref, channels, start, end, call.data["similarity"])
        except (DeviceSearchError, httpx.HTTPError, ValueError, TimeoutError) as err:
            raise HomeAssistantError("AcuSearch could not retrieve or search the recorded frame.") from err
        return {"results": result_summaries(result, channels)}

    async def mark(call):
        from .explorer import save_plate_mark, update_recorder_plate

        entry, device, ex = context(call)
        channel = call.data["channel"]
        plate = call.data["plate"].strip().upper()
        if not plate or any(ord(c) < 32 for c in plate):
            raise HomeAssistantError("Invalid plate.")
        group = call.data.get("nvr_list")
        scope = call.data.get("nvr_scope", "recorder")
        if "nvr_scope" in call.data and not group:
            raise HomeAssistantError("Choose an NVR list before selecting its scope.")
        user = await actor(call)
        if group:
            lock = ex.plate_locks.setdefault(entry.entry_id, asyncio.Lock())
            try:
                async with lock:
                    if scope == "channel":
                        await update_recorder_plate(hass, device, plate, 1 if group == "allow" else 0, channel=channel)
                    else:
                        await update_recorder_plate(hass, device, plate, 1 if group == "allow" else 0)
            except Exception as err:
                raise HomeAssistantError("Recorder update could not be verified. Check the NVR list before retrying.") from err
            ex.audit(user, "automation_nvr_mark", entry.entry_id, channel, f"{plate} · {scope} · {group}")
        save_plate_mark(ex, user, entry.entry_id, channel, plate, call.data["label"])

    channels = {vol.Required("channels"): vol.All(cv.ensure_list, [vol.All(int, vol.Range(min=1))], vol.Length(min=1, max=32))}
    kind = vol.In(["human", "vehicle", "face"])
    for name, handler, schema, response in (
        ("search_plates", plates, {**common, **window, vol.Optional("plate", default=""): vol.All(str, vol.Length(max=32)),
            vol.Optional("page"): {vol.Required("id"): str, vol.Required("offset"): vol.All(int, vol.Range(min=1, max=1_000_000))}}, True),
        ("search_acuseek", seek, {vol.Required("config_entry_id"): str, **channels, **window, **similarity,
            vol.Required("text"): vol.All(str, vol.Length(min=1, max=256)),
            vol.Optional("language", default="English"): vol.Match(r"^[A-Za-z][A-Za-z _-]{0,39}$"),
            vol.Optional("type"): vol.In(["human", "vehicle", "nonmotorVehicle", "item", "animal"])}, True),
        ("search_acusearch", similar, {vol.Required("config_entry_id"): str, **channels, **window, **similarity,
            vol.Required("source_channel"): vol.All(int, vol.Range(min=1)), vol.Required("event_time"): cv.string,
            vol.Required("type"): kind, vol.Optional("rect"): dict}, True),
        ("mark_plate", mark, {**common, vol.Required("plate"): vol.All(str, vol.Length(min=1, max=32)),
            vol.Required("label"): vol.All(str, vol.Length(max=64)), vol.Optional("nvr_list"): vol.In(["allow", "block"]),
            vol.Optional("nvr_scope"): vol.In(["recorder", "channel"])}, False),
    ):
        async_register_admin_service(hass, DOMAIN, name, handler, schema=vol.Schema(schema),
                                     supports_response=SupportsResponse.ONLY if response else SupportsResponse.NONE)
