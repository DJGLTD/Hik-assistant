"""Authenticated CCTV explorer and device search adapters."""

import asyncio
from collections import OrderedDict
from copy import deepcopy
from contextlib import suppress
from datetime import UTC, datetime, timedelta
import ipaddress
import json
import logging
import re
import httpx
from time import monotonic
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit
from uuid import UUID, uuid4
from xml.etree import ElementTree as ET

from aiohttp import web
from hass_nabucasa import remote as cloud_remote
from homeassistant.components import panel_custom
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.components.http.const import KEY_HASS_REFRESH_TOKEN_ID, KEY_HASS_USER
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.loader import async_get_integration
from homeassistant.util import slugify

from .const import DOMAIN
from .event_snapshots import EventSnapshots, snapshot_stamp
from .hikvision_device import recording_channel, verification_code_for_channel
from .search_jobs import SearchBusyError, SearchJobs

_LOGGER = logging.getLogger(__name__)
PERMISSIONS = {"live", "playback", "anpr", "acusearch", "acuseek", "mark", "plate_list", "ptz", "talk"}
ACTION_PERMISSIONS = {
    "talk_status": "talk", "talk": "talk", "export": "playback",
    "talk_open": "talk", "talk_data": "talk", "talk_close": "talk",
    "seek": "acuseek", "seek_status": "acuseek", "seek_examples": "acuseek", "seek_limits": "acuseek",
    "seek_attributes": "acuseek", "seek_description": "acuseek",
    "search": "acusearch", "search_status": "acusearch", "capture": "acusearch",
    "events": "playback", "viewer_events": "playback", "access_revision": "playback",
    "access_events": "playback", "access_frame": "playback", "recordings": "playback", "play": "playback",
    "prepare_live": "live", "stream_status": "live", "stream_test": "live", "live": "live", "native_live": "live",
    "plates": "anpr", "marks": "anpr", "mark": "mark", "nvr_mark": "plate_list", "mark_and_nvr": "plate_list",
    "nvr_plate_list": "plate_list",
    "ptz": "ptz", "ptz_status": "ptz", "ptz_preset": "ptz",
}
PREVIEW_INTERVAL = 60
SEARCH_RESULT_LIMIT = 5000


def search_audit(action, body, start, end, channels, image_ref=None):
    """Keep searchable request fields independent of the short display summary."""
    target = (image_ref or {}).get("target") or {}
    record = {"id": str(uuid4()), "type": action, "start": start.isoformat(), "end": end.isoformat(),
            "channels": list(channels), "text": str(body.get("text") or "")[:512] if action == "seek" else "",
            "plate": str(body.get("plate") or "")[:32] if action == "plates" else "",
            "target_type": str(target.get("type") or "")[:64],
            "target_id": str(target.get("imageUUID") or "")[:100],
            "purpose": str(body.get("purpose") or "")[:128]}
    if action in ("seek", "search"):
        record["similarity"] = body.get("similarity", 60)
    if action == "seek":
        record["target_type"] = str(body.get("type") or "all")[:64]
    if action == "search" and image_ref:
        record["source_entry"] = image_ref.get("entry")
        record["source_channel"] = image_ref.get("channel")
        record["source_time"] = image_ref.get("recorded_time") or target.get("source_time")
        if isinstance(target.get("rect"), dict):
            record["target_rect"] = {key: target["rect"].get(key) for key in ("x", "y", "width", "height")}
    return record


def ptz_payload(pan=0, tilt=0, zoom=0):
    """Build an ISAPI continuous movement command."""
    root = ET.Element("PTZData", version="2.0", xmlns=NAMESPACE)
    for key, value in (("pan", pan), ("tilt", tilt), ("zoom", zoom)):
        ET.SubElement(root, key).text = str(value)
    return ET.tostring(root, encoding="unicode")


PTZ_MOVES = {"up": (0, 40, 0), "down": (0, -40, 0), "left": (-40, 0, 0),
             "right": (40, 0, 0), "zoom_in": (0, 0, 40), "zoom_out": (0, 0, -40)}


async def ptz_request(device, method, path, data=None):
    """Check ISAPI status responses as well as HTTP status."""
    raw = await device.request(method, path, present="xml", data=data)
    root = ET.fromstring(raw)
    if root.tag.rsplit("}", 1)[-1] == "ResponseStatus":
        code = next((n.text for n in root if n.tag.rsplit("}", 1)[-1] == "statusCode"), None)
        if code != "1":
            raise ValueError("Recorder rejected PTZ command")
    return raw


class PtzDrive:
    """Serialize continuous moves, stopping on release or missing renewals."""

    def __init__(self, device, channel, lock, session):
        self.device = device
        self.path = f"PTZCtrl/channels/{channel}/continuous"
        self.lock = lock
        self.session = session
        self.changed = asyncio.Event()
        self.velocity = None
        self.deadline = 0
        self.task = None

    def update(self, velocity):
        self.deadline = monotonic() + 0.4
        if self.velocity != velocity:
            self.velocity = velocity
            self.changed.set()

    async def run(self):
        async with self.lock:
            try:
                while self.velocity and monotonic() < self.deadline:
                    if self.changed.is_set():
                        self.changed.clear()
                        async with asyncio.timeout(1):
                            await ptz_request(self.device, "PUT", self.path, ptz_payload(*self.velocity))
                    try:
                        async with asyncio.timeout(max(0, self.deadline - monotonic())):
                            await self.changed.wait()
                    except TimeoutError:
                        pass  # Unchanged heartbeats may have extended the deadline.
            except Exception as err:
                _LOGGER.warning("PTZ movement failed (%s)", type(err).__name__)
            finally:
                self.velocity = None
                for attempt in range(2):
                    try:
                        async with asyncio.timeout(1):
                            await ptz_request(self.device, "PUT", self.path, ptz_payload())
                        break
                    except Exception as err:
                        if attempt:
                            _LOGGER.error("Could not confirm PTZ stop (%s)", type(err).__name__)
                            raise ValueError("PTZ stop not confirmed") from err


async def drive_ptz(ex, device, entry, channel, user, body, lock):
    """Accept ordered vectors only for the current authorized live session."""
    session = ex.active.get(body.get("token"))
    if (not session or session["kind"] != "live" or session["user"].id != user.id
            or session["entry"] != entry or session["channel"] != channel):
        raise web.HTTPForbidden()
    sequence, pan, tilt = body.get("sequence"), body.get("pan"), body.get("tilt")
    if (type(sequence) is not int or sequence <= 0 or type(pan) is not int or type(tilt) is not int
            or abs(pan) > 40 or abs(tilt) > 40):
        raise ValueError("Invalid PTZ vector")
    if sequence <= session.get("ptz_seq", 0):
        return
    session["ptz_seq"] = sequence
    key = (entry, channel)
    drive = ex.ptz_drives.get(key)
    if drive and drive.task.done():
        drive = None
    if not (pan or tilt):
        if drive and drive.session is session:
            drive.update(None)
            await asyncio.shield(drive.task)
        return
    if drive and (drive.session is not session or not drive.velocity or drive.deadline <= monotonic()):
        raise web.HTTPConflict()
    if not drive:
        if lock.locked() or body.get("begin") is not True:
            raise web.HTTPConflict()
        drive = PtzDrive(device, channel, lock, session)
        ex.ptz_drives[key] = drive
        drive.update((pan, tilt))
        drive.task = ex.hass.async_create_task(drive.run())

        def finished(task):
            if ex.ptz_drives.get(key) is drive:
                ex.ptz_drives.pop(key, None)
            if not task.cancelled():
                task.exception()

        drive.task.add_done_callback(finished)
        ex.audit(user, "ptz", entry, channel, "Joystick")
    else:
        drive.update((pan, tilt))


async def move_ptz(device, channel, direction, lock):
    """Move briefly and always send a stop command, even if the client disconnects."""
    if direction not in PTZ_MOVES:
        raise ValueError("Invalid PTZ direction")
    path = f"PTZCtrl/channels/{channel}/continuous"
    async with lock:
        try:
            await ptz_request(device, "PUT", path, ptz_payload(*PTZ_MOVES[direction]))
            await asyncio.sleep(0.45)
        finally:
            await asyncio.shield(ptz_request(device, "PUT", path, ptz_payload()))
DEFAULT_AUDIT_LIMIT = 10000
MAX_AUDIT_LIMIT = 100000
NAMESPACE = "http://www.isapi.org/ver20/XMLSchema"


class DeviceSearchError(Exception):
    """A device search failure safe to display in the panel."""


class AcuSeekModelError(DeviceSearchError):
    """The recorder could not read its AcuSeek model data."""


def search_error_hint(code):
    """Explain known recorder failures without exposing its response body."""
    return {
        "lowPrivilege": "The configured recorder account lacks permission for this search. Check its search and channel permissions on the recorder.",
        "analysisEnginesAbnormaError": "The recorder reported an abnormal analysis engine. Check its AI engine status on the recorder.",
    }.get(code)


def policy_address(request):
    """Treat forwarded requests as remote for direct-connection permissions."""
    if cloud_remote.is_cloud_request.get():
        return None
    headers = getattr(request, "headers", {})
    if any(name.lower() in ("forwarded", "x-forwarded-for", "x-forwarded-host",
                            "x-forwarded-proto", "x-real-ip") for name in headers):
        return None
    return request.remote


def is_local_peer(policy, address):
    """Determine the connection scope once per request."""
    try:
        peer = ipaddress.ip_address(address)
        if isinstance(peer, ipaddress.IPv6Address) and peer.ipv4_mapped:
            peer = peer.ipv4_mapped
        local_networks = [ipaddress.ip_network(n, strict=False) for n in policy.get("local_networks", [])]
        proxies = [ipaddress.ip_network(n, strict=False) for n in policy.get("proxy_networks", [])]
        return any(peer in network for network in local_networks) and not any(peer in network for network in proxies)
    except (ValueError, TypeError):
        return False


def channel_permissions(policy, user, channel, local, entry=""):
    """Return the permissions for one channel and an already resolved scope."""
    if user.is_admin:
        return PERMISSIONS.copy()
    rule = policy.get("users", {}).get(user.id) or {}
    scopes = rule.get(f"{entry}:{channel}", {})
    return PERMISSIONS.intersection(scopes.get("local" if local else "remote", []))


def permitted(policy, user, channel, permission, address, entry=""):
    """Evaluate a channel permission using the request peer address."""
    if permission not in PERMISSIONS:
        return False
    if user.is_admin:
        return True
    return permission in channel_permissions(policy, user, channel, is_local_peer(policy, address), entry)


def parse_time(value):
    """Require timezone-aware timestamps."""
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        raise ValueError("Timezone required")
    return moment.astimezone(UTC)


def recording_query(channel, start, end, *, search_id=None, offset=0):
    """Build a bounded recording search."""
    root = ET.Element("CMSearchDescription", version="2.0", xmlns=NAMESPACE)
    ET.SubElement(root, "searchID").text = search_id or str(uuid4())
    ET.SubElement(ET.SubElement(root, "trackIDList"), "trackID").text = str(channel * 100 + 1)
    span = ET.SubElement(ET.SubElement(root, "timeSpanList"), "timeSpan")
    ET.SubElement(span, "startTime").text = start.isoformat().replace("+00:00", "Z")
    ET.SubElement(span, "endTime").text = end.isoformat().replace("+00:00", "Z")
    ET.SubElement(root, "maxResults").text = "100"
    ET.SubElement(root, "searchResultPostion").text = str(offset)
    ET.SubElement(ET.SubElement(root, "contentTypeList"), "contentType").text = "video"
    ET.SubElement(ET.SubElement(root, "metadataList"), "metadataDescriptor").text = "recordType.meta.hikvision.com/CMR"
    return ET.tostring(root, encoding="unicode")


async def recording_page(device, channel, start, end, page=None):
    """Read one recorder page, advancing by the number of raw matches."""
    if page is None or page == {"offset": 0}:
        search_id, offset = str(uuid4()), 0
    else:
        if (not isinstance(page, dict) or type(page.get("offset")) is not int
                or not 0 < page["offset"] <= 10000 or not isinstance(page.get("id"), str)):
            raise ValueError("Invalid recording page")
        search_id, offset = str(UUID(page["id"])), page["offset"]
    raw = await device.request("POST", "ContentMgmt/search", present="xml",
                               data=recording_query(channel, start, end, search_id=search_id, offset=offset))
    root = ET.fromstring(raw)
    status = next(((node.text or "").strip().upper() for node in root.iter()
                   if node.tag.rsplit("}", 1)[-1] == "responseStatusStrg"), "")
    if status not in ("", "OK", "MORE", "NO MATCHES"):
        raise ValueError("Recorder could not search recordings")
    rows = xml_items(raw, "searchMatchItem")
    next_offset = offset + len(rows)
    more = bool(rows) and (status == "MORE" or (not status and len(rows) >= 100))
    if more and next_offset > 10000:
        raise ValueError("Recording search exceeded 10000 segments. Choose a shorter time range.")
    next_page = {"id": search_id, "offset": next_offset} if more else None
    return [row for row in rows if recording_channel(row.get("playbackURI")) == channel], next_page


async def recording_at(device, channel, start, end, moment):
    """Find the recording containing an event across recorder search pages."""
    page = None
    while True:
        rows, page = await recording_page(device, channel, start, end, page)
        row = select_recording_row(rows, moment.isoformat())
        if row or not page:
            return row


def select_recording(items, event_time=None):
    """Select a recording containing the requested event when one is specified."""
    row = select_recording_row(items, event_time)
    return row["playbackURI"] if row else None


def select_recording_row(items, event_time=None):
    """Retain recording boundaries alongside the selected playback URI."""
    candidates = [item for item in items if item.get("playbackURI")]
    if event_time is None:
        return candidates[0] if candidates else None
    moment = parse_time(event_time)
    for item in candidates:
        try:
            if parse_time(item["startTime"]) <= moment < parse_time(item["endTime"]):
                return item
        except (KeyError, TypeError, ValueError):
            continue
    return None


def playback_start(start, end, event_time=None):
    """Begin event playback with a short lead-in inside the requested range."""
    if event_time is None:
        return start
    moment = parse_time(event_time)
    if not start <= moment < end:
        raise ValueError("Event time is outside the playback range")
    return max(start, moment - timedelta(seconds=2))


def xml_items(raw, tag):
    """Flatten matching XML items for review."""
    root = ET.fromstring(raw)
    return [{child.tag.rsplit("}", 1)[-1]: child.text or ""
             for child in item.iter() if len(child) == 0}
            for item in root.iter() if item.tag.rsplit("}", 1)[-1] == tag]


def restrict_search_results(value, channels):
    """Discard device results explicitly belonging to an unrequested channel."""
    if isinstance(value, list):
        return [restrict_search_results(item, channels) for item in value
                if not (isinstance(item, dict) and str(item.get("channelID", "")).isdigit()
                        and int(item["channelID"]) not in channels)]
    if isinstance(value, dict):
        return {key: restrict_search_results(item, channels) for key, item in value.items()}
    return value


def normalize_search_rows(result, channels, kind=None):
    """Normalize recorder result variants and keep only identifiable allowed channels."""
    if not isinstance(result, dict):
        return {}
    result = dict(result)
    for key in ("matchResults", "targetInfo", "targets"):
        if key not in result:
            continue
        rows = result[key]
        rows = [rows] if isinstance(rows, dict) else rows
        if not isinstance(rows, list):
            result[key] = []
            continue
        safe_rows = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            channel = row.get("channelID", row.get("channel", row.get("monitorPointIndexCode")))
            if not str(channel).isdigit() or int(channel) not in channels:
                continue
            row = {**row, "channelID": int(channel)}
            if kind and not row.get("targetType"):
                row["targetType"] = kind
            if not row.get("targetRect") and row.get("rect"):
                row["targetRect"] = row["rect"]
            safe_rows.append(row)
        result[key] = safe_rows
    return result


def valid_search_task_id(value):
    """Accept only task identifiers that can safely be sent back to the recorder."""
    return type(value) in (str, int) and bool(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", str(value)))


async def submit_search_task(submit, release):
    """Recover and release a task if cancellation arrives during slow submission."""
    task = asyncio.create_task(submit())
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        try:
            async with asyncio.timeout(95):
                result = await asyncio.shield(task)
                task_id = result.get("taskID")
                if valid_search_task_id(task_id):
                    await release(task_id)
        except Exception:
            _LOGGER.debug("Could not release a cancelled search submission")
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        raise


async def json_request(device, path, payload):
    """Send a JSON request without logging search terms."""
    if not device._auth_method:
        await device._detect_auth_method()
    try:
        response = await device._session.post(
            device.get_isapi_url(path + "?format=json"), auth=device._auth_method,
            json=payload, timeout=90,
        )
    except httpx.TimeoutException:
        raise DeviceSearchError("Recorder search timed out. Check the recorder's AI search status.") from None
    try:
        data = response.json()
    except ValueError:
        raise DeviceSearchError(f"Recorder returned an invalid response (HTTP {response.status_code}).") from None
    if not isinstance(data, dict):
        raise DeviceSearchError("Recorder returned an invalid response.")
    if response.is_error or data.get("statusCode", 1) != 1:
        code = str(data.get("subStatusCode", ""))
        if (path == "ContentMgmt/AsynSearchByTextTask" and data.get("errorCode") == 805306369
                and "get model data" in str(data.get("errorMsg", "")).lower()):
            raise AcuSeekModelError(
                "Recorder could not load AcuSeek model data. Check its AI model and AcuSeek status in the NVR web interface."
            )
        code = code if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", code) else ""
        if hint := search_error_hint(code):
            raise DeviceSearchError(hint)
        raise DeviceSearchError(f"Recorder returned HTTP {response.status_code}" + (f" ({code})" if code else ""))
    return data


def analysis_engine_states(raw, channel):
    """Read engine modes assigned to one channel from the recorder's XML."""
    root = ET.fromstring(raw)
    states = []
    for engine in root.iter():
        if engine.tag.rsplit("}", 1)[-1] != "AnalysisEngine":
            continue
        fields = {node.tag.rsplit("}", 1)[-1]: node.text for node in engine
                  if len(node) == 0}
        for info in engine.iter():
            if info.tag.rsplit("}", 1)[-1] != "ChannelInfo":
                continue
            channel_id = next((node.text for node in info
                               if node.tag.rsplit("}", 1)[-1] == "id"), None)
            if str(channel_id) == str(channel):
                states.append({"mode": fields.get("mode"), "state": fields.get("state")})
                break
    return states


def analysis_engine_overview(raw):
    """Summarize recorder-wide engine assignments without exposing device identifiers."""
    root = ET.fromstring(raw)
    result = []
    for engine in root.iter():
        if engine.tag.rsplit("}", 1)[-1] != "AnalysisEngine":
            continue
        fields = {node.tag.rsplit("}", 1)[-1]: node.text for node in engine if len(node) == 0}
        safe = lambda value: value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,48}", value) else None
        channels = {node.text for info in engine.iter() if info.tag.rsplit("}", 1)[-1] == "ChannelInfo"
                    for node in info if node.tag.rsplit("}", 1)[-1] == "id" and node.text}
        result.append({"mode": safe(fields.get("mode")), "state": safe(fields.get("state")),
                       "linkedChannels": len(channels)})
    return result


async def analysis_engines(device, channel, *, overview=False):
    """Read the NVR's reported analysis engines for a channel."""
    raw = await read_analysis_engines(device)
    return engine_report(raw, channel, overview=overview)


async def read_analysis_engines(device):
    """Fetch the recorder-wide engine document without changing settings."""
    if not device._auth_method:
        await device._detect_auth_method()
    try:
        response = await device._session.get(device.get_isapi_url("Intelligent/analysisEngines"),
            auth=device._auth_method, timeout=15, follow_redirects=False)
        response.raise_for_status()
        return response.content
    except httpx.HTTPError:
        return None


def engine_report(raw, channel, *, overview=False):
    """Project a recorder document onto one camera."""
    try:
        if raw is None:
            raise ValueError("Engine status unavailable")
        states = analysis_engine_states(raw, channel)
        return {"engines": states, "engineOverview": analysis_engine_overview(raw)} if overview else states
    except (ValueError, ET.ParseError):
        return {"engines": None, "engineOverview": None} if overview else None


async def cached_analysis_engines(explorer, entry_id, device, channel):
    """Share the recorder-wide status request across camera status checks."""
    cache = explorer.engine_status_cache
    current = cache.get(entry_id)
    if not current or (current[1].done() and monotonic() >= current[0]):
        task = asyncio.create_task(read_analysis_engines(device))
        task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        cache[entry_id] = (monotonic() + 10, task)
    else:
        task = current[1]
    raw = await asyncio.shield(task)
    return engine_report(raw, channel, overview=True)


async def stream_diagnostics(device, entry, camera):
    """Report stream configuration without returning verification codes."""
    enabled = None
    try:
        if not device._auth_method:
            await device._detect_auth_method()
        response = await device._session.get(device.get_isapi_url("Streaming/encryption?format=json"),
            auth=device._auth_method, timeout=15, follow_redirects=False)
        response.raise_for_status()
        value = response.json().get("enable")
        if isinstance(value, bool):
            enabled = value
    except (httpx.HTTPError, ValueError, AttributeError):
        pass
    options = entry.options
    overrides = options.get("camera_verification_codes", {})
    source = ("camera" if overrides[str(camera.id)] else "clear") if str(camera.id) in overrides else "recorder"
    streams = []
    for stream in camera.streams:
        relay = device.live_relays.get(stream.id)
        streams.append({"id": str(stream.id), "codec": str(stream.codec),
                        "enabled": bool(stream.enabled), "failure": getattr(relay, "failure", None)})
        streams[-1]["audio"] = getattr(relay, "audio_status", None)
    return {"encryptionEnabled": enabled, "codeConfigured": bool(verification_code_for_channel(options, camera.id)),
            "codeSource": source, "streams": streams}


async def seek_limits(device):
    """Read the recorder's AcuSeek input limits."""
    if not device._auth_method:
        await device._detect_auth_method()
    response = await device._session.get(device.get_isapi_url(
        "ContentMgmt/AsynSearchByTextTask/capabilities?format=json"),
        auth=device._auth_method, timeout=15, follow_redirects=False)
    response.raise_for_status()
    limits = response.json().get("AsynSearchByTextTaskCap", {})
    def bounded(section, default):
        value = limits.get(section, {}).get("@max", default)
        try:
            return max(1, min(default, int(value)))
        except (TypeError, ValueError):
            return default
    languages = limits.get("language", {}).get("@opt", [])
    if not isinstance(languages, list):
        languages = []
    languages = list(dict.fromkeys(v for v in languages[:64] if isinstance(v, str)
                     and re.fullmatch(r"[A-Za-z][A-Za-z _-]{0,39}", v)))
    return {"maxChannels": bounded("channelList", 32), "maxText": bounded("text", 256),
            "languages": languages or ["English"]}


async def cached_seek_limits(explorer, entry_id, device):
    """Reuse recorder limits briefly while keeping different recorders independent."""
    cache = explorer.seek_limit_cache
    current = cache.get(entry_id)
    if current and monotonic() < current[0]:
        return current[1]
    try:
        limits = await seek_limits(device)
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        return {"maxChannels": 32, "maxText": 256}
    cache[entry_id] = (monotonic() + 300, limits)
    return limits


async def seek_capabilities(device, channel, *, overview=False, engine_reader=None):
    """Read the recorder's AcuSeek limits and consent state without changing them."""
    if not device._auth_method:
        await device._detect_auth_method()
    async def get(path):
        response = await device._session.get(device.get_isapi_url(path + "?format=json"),
            auth=device._auth_method, timeout=15, follow_redirects=False)
        response.raise_for_status()
        return response.json()
    cap, consent, info, engines = await asyncio.gather(
        get("ContentMgmt/AsynSearchByTextTask/capabilities"),
        get("System/InformedConsentMgr/AcuSeekAuthorizeParam"),
        get("Intelligent/AcuSeek/AcuSeekInfo"),
        engine_reader() if engine_reader else analysis_engines(device, channel, overview=overview),
        return_exceptions=True,
    )
    if isinstance(cap, BaseException):
        raise cap
    limits = cap.get("AsynSearchByTextTaskCap", {})
    state = consent.get("authorizeState", "unknown") if isinstance(consent, dict) else "unavailable"
    version = info.get("version") if isinstance(info, dict) else None
    if not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", version):
        version = None
    if isinstance(engines, BaseException):
        engines = {"engines": None, "engineOverview": None} if overview else None
    engine_status = engines if overview else {"engines": engines}
    return {"consent": state, "version": version, "languages": limits.get("language", {}).get("@opt", []),
            "types": limits.get("type", {}).get("@opt", []),
            "maxChannels": limits.get("channelList", {}).get("@max", 32),
            "maxText": limits.get("text", {}).get("@max", 256), **engine_status}


async def seek_text_channels(device):
    """Read the recorder's text-search channel report without changing configuration."""
    if not device._auth_method:
        await device._detect_auth_method()
    response = await device._session.get(device.get_isapi_url("ContentMgmt/PicSearchByText?format=json"),
                                         auth=device._auth_method, timeout=15, follow_redirects=False)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or type(data.get("enabled")) is not bool:
        raise ValueError("Invalid text search channel report")
    channels = data.get("channelList")
    if not isinstance(channels, list):
        return {"enabled": data["enabled"], "channels": None}
    return {"enabled": data["enabled"], "channels": {int(c) for c in channels[:4096] if str(c).isdigit()}}


async def cached_seek_channels(explorer, entry_id, device):
    """Coalesce the recorder-wide report across simultaneous camera diagnostics."""
    cache = explorer.seek_channel_cache
    current = cache.get(entry_id)
    if not current or (current[1].done() and monotonic() >= current[0]):
        task = asyncio.create_task(seek_text_channels(device))
        task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        cache[entry_id] = (monotonic() + 30, task)
    else:
        task = current[1]
    try:
        return await asyncio.shield(task)
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        return None


async def seek_examples(device, language):
    """Read the recorder's localized AcuSeek example terms."""
    if not isinstance(language, str) or not re.fullmatch(r"[A-Za-z][A-Za-z _-]{0,39}", language):
        raise ValueError("Invalid search language")
    result = await json_request(device, "Intelligent/AcuSeek/SearchExampleKeyword", {"language": language})
    examples = []
    for item in (result.get("exampleList") or [])[:32]:
        if not isinstance(item, dict) or not isinstance(item.get("example"), str):
            continue
        key = item.get("key")
        if isinstance(key, int) and 1 <= key <= 128:
            examples.append({"text": item["example"][:256], "key": key})
    return examples


SEEK_TARGETS = {"human", "vehicle", "nonmotorVehicle", "item", "animal", "infer"}


def seek_language(language):
    if not isinstance(language, str) or not re.fullmatch(r"[A-Za-z][A-Za-z _-]{0,39}", language):
        raise ValueError("Invalid search language")
    return {"English": "english", "SimChinese": "chinese"}.get(language, language)


async def seek_attributes(device, target, language):
    """Read the recorder's available attributes for one AcuSeek target."""
    if not isinstance(target, str) or target not in SEEK_TARGETS:
        raise ValueError("Invalid AcuSeek target")
    result = await json_request(device, "Intelligent/AcuSeek/SearchAcuSeekTarget",
                                {"type": target, "language": seek_language(language)})
    targets = []
    for entry in (result.get("termList") or [])[:16]:
        if not isinstance(entry, dict) or entry.get("type") != target:
            continue
        for term in (entry.get("terms") or [])[:64]:
            if not isinstance(term, dict) or term.get("customValueType"):
                continue
            key, label = term.get("key"), term.get("property")
            if type(key) is not int or key < 1 or not isinstance(label, str):
                continue
            values = [{"key": v["key"], "label": v["value"][:100]}
                      for v in (term.get("value") or [])[:128]
                      if isinstance(v, dict) and type(v.get("key")) is int and v["key"] > 0
                      and isinstance(v.get("value"), str)]
            if values:
                maximum = term.get("termMultipleSelectNumber", 1) if term.get("isupportSelectNum") == 0 else 1
                maximum = max(1, min(maximum, len(values))) if type(maximum) is int else 1
                targets.append({"key": key, "label": label[:100], "values": values, "max": maximum})
    return targets


async def seek_description(device, target, language, selections):
    """Generate a description using only attributes currently advertised by the recorder."""
    if not isinstance(selections, list) or not 1 <= len(selections) <= 64:
        raise ValueError("Select AcuSeek attributes")
    attributes = {item["key"]: item for item in await seek_attributes(device, target, language)}
    terms, seen = [], set()
    for selection in selections:
        if not isinstance(selection, dict):
            raise ValueError("Invalid AcuSeek attribute")
        key, values = selection.get("key"), selection.get("values")
        if type(key) is not int or key not in attributes or key in seen or not isinstance(values, list):
            raise ValueError("Invalid AcuSeek attribute")
        attribute = attributes[key]
        allowed = {v["key"] for v in attribute["values"]}
        if (not 1 <= len(values) <= attribute["max"] or any(type(v) is not int or v not in allowed for v in values)
                or len(set(values)) != len(values)):
            raise ValueError("Invalid AcuSeek attribute values")
        seen.add(key)
        terms.append({"key": key, "value": [{"key": v} for v in values]})
    result = await json_request(device, "Intelligent/AcuSeek/GenerateAcuSeekText",
                                {"type": target, "language": seek_language(language), "terms": terms})
    text = result.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 1024:
        raise DeviceSearchError("Recorder could not generate an AcuSeek description.")
    return text


async def recorder_plates(device, channel, start, end, page=None, *, stats=None):
    """Search recorder event history using the web client's event API."""
    description = {
        "searchID": str(UUID(page["id"])) if page and page.get("id") else str(uuid4()),
        "searchResultPosition": int(page.get("offset", 0)) if page else 0, "maxResults": 100,
        "timeSpanList": [{"startTime": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                          "endTime": end.strftime("%Y-%m-%dT%H:%M:%SZ")}],
        "type": "all", "channels": [channel], "eventType": "vehicleMatchResult",
    }
    plates = []
    if not 0 <= description["searchResultPosition"] <= 1_000_000:
        raise ValueError("Invalid search position")
    next_page = None
    for _ in range(1 if page is not None else 5):
        response = await json_request(device, "ContentMgmt/eventRecordSearch",
                                      {"EventSearchDescription": description})
        result = response["EventSearchResult"]
        targets = result.get("Targets") or []
        if isinstance(targets, dict):
            targets = [targets]
        for target in targets:
            if target.get("channel") is not None and str(target["channel"]) != str(channel):
                continue
            vehicle = target.get("vehicleMatchResult") or {}
            plate = vehicle.get("plateNo")
            if not plate:
                if stats is not None:
                    stats["withoutPlate"] = stats.get("withoutPlate", 0) + 1
                continue
            item = {"licensePlate": plate, "picTime": target.get("alarmStartTime") or target.get("startTime", ""),
                    "vehicleType": vehicle.get("vehicleType"), "vehicleColor": vehicle.get("vehicleColor")}
            path = target.get("pictureUrl") or target.get("smallPictureUrl")
            if path:
                parsed = urlsplit(path)
                picture = parsed.path
                if not picture.startswith("/ISAPI/") and "/picture" in picture:
                    picture = picture[picture.rfind("/picture"):]
                item["image"] = {"filePath": picture + ("?" + parsed.query if parsed.query else "")}
            plates.append(item)
        position = description["searchResultPosition"] + len(targets)
        total = result.get("totalMatches")
        if not targets or (total is not None and position >= int(total)) or position > 1_000_000:
            break
        description["searchResultPosition"] = position
        next_page = {"id": description["searchID"], "offset": position}
    return (plates, next_page) if page is not None else plates


async def plate_history(device, channel, start, end, page=None):
    """Search the index, falling back to channel history when it is unavailable."""
    stats = {}
    try:
        rows, next_page = await recorder_plates(device, channel, start, end, page or {}, stats=stats)
        warning = ("The recorder returned vehicle detections without plate numbers. "
                   "Check the camera's ANPR capture settings and plate recognition support."
                   if stats.get("withoutPlate") else None)
        return rows, next_page, warning
    except (httpx.HTTPError, DeviceSearchError, ValueError, KeyError, TypeError) as err:
        if page and page.get("offset", 0):
            raise
        _LOGGER.debug("Recorder ANPR index unavailable (%s)", type(err).__name__)
    root = ET.Element("AfterTime", version="2.0", xmlns=NAMESPACE)
    ET.SubElement(root, "picTime").text = start.isoformat().replace("+00:00", "Z")
    try:
        raw = await device.request("POST", f"Traffic/channels/{channel}/vehicleDetect/plates",
                                   present="xml", data=ET.tostring(root, encoding="unicode"))
        return xml_items(raw, "Plate"), None, "Recorder index unavailable. Showing channel history only."
    except Exception as err:
        _LOGGER.debug("Channel ANPR history unavailable (%s)", type(err).__name__)
        raise DeviceSearchError("The recorder could not search ANPR history. Check its search and channel permissions.") from None


def merge_plate_events(items):
    """Merge the same plate and timestamp from alerts and recorder history."""
    merged, seen = [], {}
    for item in items:
        plate = str(item.get("licensePlate") or item.get("plateNo") or "").strip().casefold()
        stamp = item.get("picTime") or item.get("captureTime")
        try:
            key = (plate, parse_time(stamp).replace(microsecond=0)) if plate and stamp else None
        except (AttributeError, TypeError, ValueError):
            key = None
        if key and key in seen:
            existing = seen[key]
            for name, value in item.items():
                if value and not existing.get(name):
                    existing[name] = value
        else:
            current = dict(item)
            merged.append(current)
            if key:
                seen[key] = current
    return merged


def filter_indexed_events(events, value):
    """Filter recorded event labels while retaining their page cursor."""
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError("Invalid indexed event filter")
    query = value.strip().casefold()
    return [event for event in events if query in str(event.get("type", "")).casefold()]


async def indexed_events(device, channel, start, end, max_pages=5, page=None):
    """Return event times, types and recorder image references for the selected camera."""
    if page is not None:
        if not isinstance(page, dict) or type(page.get("offset")) is not int or not 0 <= page["offset"] <= 1000000:
            raise ValueError("Invalid event page")
        search_id = str(UUID(page["id"])) if page["offset"] else str(uuid4())
    else:
        search_id = str(uuid4())
    description = {"searchID": search_id, "searchResultPosition": page["offset"] if page else 0, "maxResults": 100,
        "timeSpanList": [{"startTime": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                          "endTime": end.strftime("%Y-%m-%dT%H:%M:%SZ")}],
        "type": "all", "channels": [channel], "eventType": "all"}
    events = []
    for _ in range(max_pages):
        response = await json_request(device, "ContentMgmt/eventRecordSearch",
                                      {"EventSearchDescription": description})
        result = response["EventSearchResult"]
        targets = result.get("Targets") or []
        if isinstance(targets, dict):
            targets = [targets]
        for target in targets:
            if str(target.get("channel")) != str(channel):
                continue
            stamp = target.get("alarmStartTime") or target.get("startTime")
            try:
                moment = parse_time(stamp)
            except (TypeError, ValueError, AttributeError):
                continue
            if start <= moment <= end:
                event_type = target.get("eventType", "event")
                event = {"time": moment.isoformat(), "type": event_type}
                image = target.get("pictureUrl") or target.get("smallPictureUrl")
                if isinstance(image, str):
                    parsed = urlsplit(image)
                    if (parsed.path.startswith("/ISAPI/") or parsed.path == "/picture"
                            or parsed.path.startswith("/picture/")):
                        event["image"] = {"filePath": parsed.path + ("?" + parsed.query if parsed.query else "")}
                        kind = {"peopleDetection": "human", "vehicleDetection": "vehicle",
                                "faceDetection": "face"}.get(event_type)
                        if kind:
                            event["targetType"] = kind
                events.append(event)
        description["searchResultPosition"] += len(targets)
        if not targets or description["searchResultPosition"] >= int(result.get("totalMatches", 0)):
            break
    if page is not None:
        position = description["searchResultPosition"]
        next_page = {"id": search_id, "offset": position} if targets and position < int(result.get("totalMatches", 0)) else None
        return events, next_page
    return events


def image_search_json(response):
    """Check both HTTP and ISAPI status, including errors returned with HTTP 200."""
    try:
        data = response.json()
    except ValueError:
        raise DeviceSearchError(f"Recorder returned an invalid search response (HTTP {response.status_code}).") from None
    if not isinstance(data, dict):
        raise DeviceSearchError("Recorder returned an invalid search response.")
    if response.is_error or data.get("statusCode", 1) != 1:
        code = str(data.get("subStatusCode", ""))
        code = code if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", code) else ""
        if hint := search_error_hint(code):
            raise DeviceSearchError(hint)
        if "get target info timeout" in str(data.get("errorMsg", "")).lower():
            raise DeviceSearchError("The recorder timed out reading the target image. Try a different event image.")
        raise DeviceSearchError(f"Recorder rejected the image search (HTTP {response.status_code}"
                                + (f", {code}" if code else "") + ").")
    return data


def picture_search_rect(value, recorded=False):
    """Convert panel coordinates to the fractional rectangle used by picture search."""
    from .event_frames import normalized_rect

    empty = {"x": 0, "y": 0, "width": 0, "height": 0}
    if not value or value == empty:
        return empty
    if not recorded and all(isinstance(value.get(k), (int, float)) and 0 <= value[k] <= 1
                            for k in empty) and (value["width"] or value["height"]):
        rect = {k: float(value[k]) for k in empty}
        if rect["x"] + rect["width"] > 1.000001 or rect["y"] + rect["height"] > 1.000001:
            raise ValueError("Invalid target rectangle")
        return rect
    rect = normalized_rect(value)
    if rect == {"x": 0, "y": 0, "width": 1000, "height": 1000}:
        return empty
    return {k: round(v / 1000, 3) for k, v in rect.items()}


async def recorder_picture(device, path):
    """Fetch an indexed picture from the configured recorder without following redirects."""
    if not isinstance(path, str) or not (path.startswith("/ISAPI/") or path == "/picture"
            or path.startswith("/picture?") or path.startswith("/picture/")):
        raise ValueError("Invalid recorder image path")
    async with device._session.stream("GET", device.host.rstrip("/") + path,
            auth=device._auth_method, timeout=20, follow_redirects=False) as response:
        response.raise_for_status()
        image = bytearray()
        async for chunk in response.aiter_bytes():
            image.extend(chunk)
            if len(image) > 8 * 1024 * 1024:
                raise ValueError("Recorder image exceeds the size limit")
    if not image.startswith(b"\xff\xd8"):
        raise ValueError("Recorder did not return a JPEG image")
    return bytes(image)


async def human_picture_model(device, image, image_url, rect):
    """Build the model required by Hikvision's asynchronous human search API."""
    if not rect.get("width") and not rect.get("height"):
        rect = {"x": 0, "y": 0, "width": 1, "height": 1}
    if image is not None:
        kwargs = {"files": {"humanModel": (None, json.dumps({"Rect": rect}), "text/json"),
                            "human": ("picture.jpg", bytes(image), "application/octet-stream")}}
    else:
        kwargs = {"json": {"URL": image_url, "Rect": rect}}
    response = await device._session.post(device.get_isapi_url("Intelligent/humanModel?format=json"),
        auth=device._auth_method, timeout=90, follow_redirects=False, **kwargs)
    # Some recorder versions accept pictures directly and do not implement modelling.
    # Only fall back for explicit unsupported/invalid-content responses.
    if response.status_code in (404, 405, 501):
        return None
    try:
        data = response.json()
    except ValueError:
        data = {}
    if response.status_code not in (401, 403) and isinstance(data, dict) and str(
            data.get("subStatusCode", "")).lower() in ("invalidcontent", "notsupport", "notsupported"):
        return None
    data = image_search_json(response)
    model = data.get("modelData")
    if not isinstance(model, str) or not model or data.get("errorCode", 1) != 1:
        raise DeviceSearchError("The recorder could not model the selected person image.")
    return model


async def human_search_sync_supported(device):
    """Use synchronous human search only when the recorder advertises it."""
    try:
        response = await device._session.get(device.get_isapi_url("Intelligent/humanRecognition/capabilities?format=json"),
            auth=device._auth_method, timeout=15, follow_redirects=False)
        if response.status_code in (401, 403):
            image_search_json(response)
        if response.is_error:
            return False
        data = response.json()
        return (isinstance(data, dict) and data.get("statusCode", 1) == 1
                and data.get("isSupportSync") is True)
    except (httpx.HTTPError, ValueError):
        return False


async def picture_search(device, ref, channels, start, end, similarity=60):
    """Run the recorder web client's asynchronous picture search task."""
    kind = str(ref["target"]["type"]).lower()
    kind = {"person": "human", "car": "vehicle"}.get(kind, kind)
    paths = {"face": "SDT/Face/searchByPic",
             "human": "Intelligent/humanRecognition/searchByPic",
             "vehicle": "Intelligent/vehicleRecognition/searchByPic/async"}
    if kind not in paths:
        raise ValueError("Unsupported image type")
    if not device._auth_method:
        await device._detect_auth_method()
    image = ref.get("image")
    image_url = ""
    if image is None:
        image_path = ref["path"]
        if not (image_path.startswith("/ISAPI/") or image_path == "/picture" or image_path.startswith("/picture?")
                or image_path.startswith("/picture/")):
            raise ValueError("Invalid recorder image path")
        image_url = device.host.rstrip("/") + image_path
    rect = picture_search_rect(ref["target"].get("rect"), recorded=image is not None)
    if image is None:
        # Upload indexed pictures when possible. The recorder may be unable to
        # authenticate to its own picture URL, even though Home Assistant can.
        try:
            image = await recorder_picture(device, ref["path"])
            image_url = ""
        except (httpx.HTTPError, ValueError):
            pass  # Some firmware only accepts its own picture URL.
    times = {"startTime": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "endTime": end.strftime("%Y-%m-%dT%H:%M:%SZ")}
    choice = [{"channelID": str(c)} for c in channels]
    result_limit = SEARCH_RESULT_LIMIT
    model = await human_picture_model(device, image, image_url, rect) if kind == "human" else None
    if model and await human_search_sync_supported(device):
        payload = {**times, "choiceChannel": choice, "similarity": similarity / 100,
                   "modelData": model, "modelMaxNum": min(result_limit, 1000), "sortType": "similarity"}
        response = await device._session.post(device.get_isapi_url(paths[kind] + "/sync?format=json"),
            auth=device._auth_method, timeout=90, follow_redirects=False, json=payload)
        result = image_search_json(response)
        rows = result.get("targetInfo") or []
        if isinstance(rows, dict):
            rows = [rows]
        if not isinstance(rows, list):
            raise DeviceSearchError("Recorder returned an invalid picture search page.")
        limit = min(result_limit, 1000)
        result["targetInfo"] = rows[:limit]
        result["resultLimit"] = limit
        result["resultLimitReached"] = int(result.get("totalMatches", len(rows))) > limit
        return result
    if kind == "human":
        if model:
            payload = {**times, "choiceChannel": choice, "maxResults": 30,
                       "similarity": similarity / 100, "modelData": model}
        else:
            payload = {**times, "choiceChannel": choice, "maxResults": 30, "rect": rect,
                       "picInfo": {"filePathType": "multipart" if image is not None else "URL",
                                   "filePath": "" if image is not None else image_url}}
    elif kind == "vehicle":
        field, binary_field = "vehicleInfo", "vehicleImage"
        payload = {"vehicleInfo": {**times, "Rect": rect, "channels": channels}}
        if image is None:
            payload["vehicleInfo"]["URL"] = image_url
    else:
        result_limit = min(SEARCH_RESULT_LIMIT, 1000)
        payload = {**times, "choiceChannel": choice, "similarityMin": 0, "rect": rect,
                   "picURL": "" if image is not None else image_url}
    path = paths[kind]
    if kind == "human" and model:
        kwargs = {"json": payload}
    elif kind == "human" and image is not None:
        kwargs = {"files": {"searchByPic": (None, json.dumps(payload)),
                            "picInfo": ("picture.jpg", bytes(image), "image/jpeg")}}
    elif kind == "face" and image is not None:
        kwargs = {"files": {"faceInfo": (None, json.dumps(payload)),
                            "faceImage": ("picture.jpg", bytes(image), "image/jpeg")}}
    elif kind in ("human", "face") or image is None:
        kwargs = {"json": payload}
    else:
        kwargs = {"files": {field: (None, json.dumps(payload[field])),
                            binary_field: ("picture.jpg", bytes(image), "image/jpeg")}}
    async def submit():
        response = await device._session.post(device.get_isapi_url(path + "?format=json"),
            auth=device._auth_method, timeout=90, follow_redirects=False, **kwargs)
        return image_search_json(response)

    async def release(task_id):
        with suppress(Exception):
            async with asyncio.timeout(10):
                await device._session.delete(device.get_isapi_url(path), params={"format": "json", "taskID": str(task_id)},
                    auth=device._auth_method, timeout=8, follow_redirects=False)

    task = await submit_search_task(submit, release)
    task_id = task.get("taskID")
    if not valid_search_task_id(task_id):
        raise DeviceSearchError("Recorder did not start the picture search task.")
    try:
        for _ in range(60):
            progress_path = path + (f"/progress/{task_id}" if kind == "vehicle" else "/progress")
            params = {"format": "json"}
            if kind != "vehicle":
                params["taskID"] = str(task_id)
            response = await device._session.get(device.get_isapi_url(progress_path),
                params=params, auth=device._auth_method, timeout=20, follow_redirects=False)
            progress = image_search_json(response)
            if progress.get("progress") == 100:
                break
            await asyncio.sleep(3)
        else:
            raise DeviceSearchError("Recorder picture search did not finish within three minutes.")
        combined = None
        matches = []
        seen_pages = set()
        position = 0
        result_path = path + (f"/result/{task_id}" if kind == "vehicle" else "/result")
        for _ in range(200):
            query = {"format": "json"}
            if kind == "face":
                query["taskID"] = str(task_id)
            size = min(100, result_limit - position)
            body = {"taskID": task_id, "searchResultPosition": position, "maxResults": size,
                    "similarity": similarity / 100, "similaritySortType": "reverse"}
            if kind == "human":
                body = {"taskID": task_id, "searchResultPosition": position, "maxResults": size,
                        "similarity": similarity / 100, "similaritySortType": "reverse"}
            elif kind == "face":
                body = {"taskID": task_id, "searchResultPosition": position, "maxResults": size,
                        "similarity": similarity / 100, "similaritySortType": "reverse"}
            response = await device._session.post(device.get_isapi_url(result_path), params=query,
                auth=device._auth_method, json=body, timeout=90, follow_redirects=False)
            page = image_search_json(response)
            if combined is None:
                combined = {k: v for k, v in page.items() if k not in ("targetInfo", "targets", "matchResults")}
            rows = page.get("targetInfo", page.get("targets", page.get("matchResults"))) or []
            if isinstance(rows, dict):
                rows = [rows]
            if not isinstance(rows, list):
                raise DeviceSearchError("Recorder returned an invalid picture search page.")
            total = int(page.get("totalMatches", combined.get("totalMatches", 0)))
            fingerprint = json.dumps(rows, sort_keys=True, separators=(",", ":"))
            if not rows or fingerprint in seen_pages:
                if position < total:
                    combined["resultsIncomplete"] = True
                break
            seen_pages.add(fingerprint)
            matches.extend(rows[:size])
            position += len(rows)
            if position >= result_limit or (total and position >= total):
                break
            if not total and len(rows) < size:
                break
        else:
            combined["resultsIncomplete"] = True
        if combined is not None:
            combined["targetInfo"] = matches
            combined["resultLimitReached"] = int(combined.get("totalMatches", 0)) > result_limit
            combined["resultLimit"] = result_limit
        return combined
    finally:
        await release(task_id)


def nvr_track_request(device, channel, uri, start, end):
    """Use only a verified NVR main track and a bounded UTC recording interval."""
    if not getattr(device.device_info, "is_nvr", False) or channel <= 0:
        return None
    path = f"/Streaming/tracks/{channel * 100 + 1}"
    if urlsplit(uri).path.rstrip("/").lower() != path.lower():
        return None
    if start.replace(microsecond=0) >= end.replace(microsecond=0):
        return None
    return f"{path}?starttime={start:%Y%m%dt%H%M%Sz}&endtime={end:%Y%m%dt%H%M%Sz}"


def safe_rtsp(device, uri, start=None, end=None):
    """Restrict the RTSP destination to the configured recorder."""
    parsed = urlsplit(uri)
    host = device.device_info.ip_address
    if ":" in host:
        host = f"[{host}]"
    port = device.rtsp_port_forced or device.protocols.rtsp_port
    user = quote(device.username, safe="")
    password = quote(device.password, safe="")
    query = dict(parse_qsl(parsed.query))
    if start and end:
        query["starttime"] = start.strftime("%Y%m%dT%H%M%SZ")
        query["endtime"] = end.strftime("%Y%m%dT%H%M%SZ")
    return urlunsplit(("rtsp", f"{user}:{password}@{host}:{port}", parsed.path, urlencode(query), ""))


class Explorer:
    """Persistent policies, review marks and bounded activity history."""

    def __init__(self, hass):
        self.hass = hass
        self.store = Store(hass, 1, f"{DOMAIN}.explorer")
        self.data = {}
        self.streams = set()
        self.stream_relays = {}
        from .shared_video import Pool
        self.video_pool = Pool(hass)
        self.ptz_channels = set()
        self.live_workers = {}
        self.recording_index = {}
        self.live_worker_locks = {}
        self.entry_generations = {}
        self.active = {}
        self.images = {}
        from .recorded_previews import RecordedPreviews
        self.recorded_previews = RecordedPreviews(hass)
        self.snapshots = EventSnapshots(Store(hass, 1, f"{DOMAIN}.event_snapshots"))
        from .event_clips import EventClips
        self.clips = EventClips(Store(hass, 1, f"{DOMAIN}.event_clips"))
        self.live_previews = {}
        self.live_preview_locks = {}
        self.plate_locks = {}
        self.seek_limit_cache = {}
        self.seek_channel_cache = {}
        self.engine_status_cache = {}
        self.seek_outcomes = {}
        self.search_jobs = SearchJobs()
        self.foreground_searches = {}
        self.plate_pages = {}
        self.preview_cache = {}
        self.preview_locks = {}
        self.preview_tasks = {}
        self.preview_retry = {}
        self.preview_audit = OrderedDict()
        self.preview_limit = asyncio.Semaphore(2)
        self.stream_tests = asyncio.Semaphore(2)
        self.speakers = set()
        self.talk_sessions = {}
        self.downloads = asyncio.Semaphore(1)
        self.ptz_locks = {}
        self.ptz_drives = {}
        self.event_cache = {}

    async def tracked_text_search(self, user, entry, channels, device, payload, similarity):
        """Remember the caller's latest device outcome without storing search text."""
        started = monotonic()
        outcome = {"time": datetime.now(UTC).isoformat(), "status": "completed"}
        failures = {}
        try:
            try:
                result = await text_search(device, payload, similarity)
            except AcuSeekModelError:
                if len(channels) < 2:
                    raise
                result = await search_text_by_channel(device, {**payload, "channelList": channels}, similarity)
                failures = {item["channel"]: item["message"] for item in result.get("failedChannels", [])}
            return result
        except DeviceSearchError as err:
            outcome.update(status="failed", message=str(err)[:300])
            raise
        except httpx.HTTPError:
            outcome.update(status="failed", message="The recorder request failed.")
            raise
        except asyncio.CancelledError:
            outcome.update(status="cancelled")
            raise
        except Exception:
            outcome.update(status="failed", message="The recorder search failed.")
            raise
        finally:
            for channel in channels:
                key = (user.id, entry, channel)
                previous = self.seek_outcomes.get(key)
                if previous and previous[0] > started:
                    continue
                if len(self.seek_outcomes) >= 1024 and key not in self.seek_outcomes:
                    self.seek_outcomes.pop(next(iter(self.seek_outcomes)))
                self.seek_outcomes[key] = (started, {**outcome, "status": "failed", "message": failures[channel]}
                                           if channel in failures else outcome)

    def seek_outcome(self, user, entry, channel):
        """Return only the requesting user's most recent search outcome."""
        value = self.seek_outcomes.get((user.id, entry, channel))
        return value[1] if value else None

    async def cached_events(self, entry, device, channel, start, end, quick=False, first_page=False):
        """Share short-lived recorder searches across viewers without sharing user tokens."""
        key = (entry.entry_id, channel, start, end, quick, first_page)
        now = monotonic()
        cached = self.event_cache.get(key)
        if cached is None or now - cached[0] > (3 if first_page else 20) and cached[1].done():
            if len(self.event_cache) >= 64 and key not in self.event_cache:
                self.event_cache.pop(next(iter(self.event_cache)))
            task = asyncio.create_task(indexed_events(device, channel, start, end, 1 if quick else 5,
                                                      **({"page": {"offset": 0}} if first_page else {})))
            self.event_cache[key] = (now, task)
        else:
            task = cached[1]
        try:
            return deepcopy(await asyncio.shield(task))
        except Exception:
            if self.event_cache.get(key, (None, None))[1] is task:
                self.event_cache.pop(key, None)
            raise

    async def preview(self, entry, channel, force=False):
        """Serve cached stills immediately and refresh stale requested tiles in the background."""
        key = (entry.entry_id, channel)
        cached = self.preview_cache.get(key)
        if cached and monotonic() - cached[0] < PREVIEW_INTERVAL:
            return cached[1], cached[2]
        if not force:
            task = self.preview_tasks.get(key)
            if task is None and monotonic() >= self.preview_retry.get(key, 0):
                task = asyncio.create_task(self.preview(entry, channel, force=True))
                self.preview_tasks[key] = task

                def finished(done):
                    if self.preview_tasks.get(key) is done:
                        self.preview_tasks.pop(key, None)
                    if not done.cancelled() and done.exception() is not None:
                        self.preview_retry[key] = monotonic() + 30

                task.add_done_callback(finished)
            if cached:
                return cached[1], cached[2]
            if task:
                return await asyncio.shield(task)
            raise ValueError("Camera preview temporarily unavailable")
        lock = self.preview_locks.setdefault(key, asyncio.Lock())
        async with lock:
            cached = self.preview_cache.get(key)
            if cached and monotonic() - cached[0] < PREVIEW_INTERVAL:
                return cached[1], cached[2]
            device = entry.runtime_data
            camera = device.get_camera_by_id(channel)
            if not camera or not camera.streams:
                raise ValueError("Camera snapshot unavailable")
            stream = camera.streams[-1]
            from .live_frames import preview_image
            async with self.preview_limit:
                image = await preview_image(device, stream, channel, 640, 360)
            if not image or not image.startswith(b"\xff\xd8") or len(image) > 8 * 1024 * 1024:
                raise ValueError("Camera did not return a JPEG snapshot")
            stamp = datetime.now(UTC).isoformat()
            self.preview_cache[key] = (monotonic(), image, stamp)
            self.preview_retry.pop(key, None)
            return image, stamp

    async def live_snapshot(self, entry, channel):
        """Share short-lived fresh snapshots between live viewers."""
        key = (entry.entry_id, channel)
        lock = self.live_preview_locks.setdefault(key, asyncio.Lock())
        async with lock:
            cached = self.live_previews.get(key)
            if cached and monotonic() - cached[0] < 2:
                return cached[1]
            device = entry.runtime_data
            camera = device.get_camera_by_id(channel)
            if not camera or not camera.streams:
                raise ValueError("Camera unavailable")
            from .live_frames import preview_image
            image = await preview_image(device, camera.streams[-1], channel, 1280, 720)
            if not image or not image.startswith(b"\xff\xd8") or len(image) > 8 * 1024 * 1024:
                raise ValueError("Invalid camera image")
            self.live_previews[key] = (monotonic(), image)
            return image

    def clear_previews(self, entry_id):
        """Release cached images when a recorder is unloaded."""
        for key, task in list(self.preview_tasks.items()):
            if key[0] == entry_id:
                task.cancel()
                self.preview_tasks.pop(key, None)
        for mapping in (self.preview_cache, self.preview_locks, self.preview_retry, self.ptz_locks,
                        self.live_previews, self.live_preview_locks):
            for key in list(mapping):
                if key[0] == entry_id:
                    mapping.pop(key, None)

    def snapshot(self, image, entry, channel, stamp=None):
        """Keep event JPEGs available to authenticated mobile notifications."""
        if not image or not image.startswith(b"\xff\xd8") or len(image) > 8 * 1024 * 1024:
            return None
        return self.snapshots.put(image, entry, channel, stamp)

    def captured_image(self, image, user, entry, channel, kind, recorded_time=None):
        """Keep a short-lived recording frame bound to its viewer."""
        now = monotonic()
        self.images = {k: v for k, v in self.images.items() if v["expires"] > now}
        frames = [k for k, v in self.images.items() if "image" in v]
        while frames and (len(frames) >= 32 or
                sum(len(self.images[k]["image"]) for k in frames) + len(image) > 64 * 1024 * 1024):
            self.images.pop(frames.pop(0))
        token = str(uuid4())
        self.images[token] = {"image": image, "user": user.id, "entry": entry, "channel": channel,
            "permission": "acusearch", "recorded_time": recorded_time, "target": {"type": kind,
            "rect": {"x": 0, "y": 0, "width": 1000, "height": 1000}}, "expires": now + 300}
        return token

    async def load(self):
        self.data = await self.store.async_load() or {"policy": {}, "marks": {}, "audit": []}
        await self.snapshots.load()
        await self.clips.load()
        self.data.setdefault("plates", [])
        self.data.setdefault("access_links", [])

    @callback
    def record_plate(self, message):
        """Keep a bounded history of recorder ANPR alerts."""
        self.data["plates"].append(dict(message))
        self.data["plates"] = self.data["plates"][-5000:]
        self.save()

    def save(self):
        self.store.async_delay_save(lambda: self.data, 1)

    def start_search(self, user, factory, entry, channel, channels, permission, target=None, source=None,
                     address=None, detail="", audit_search=None):
        """Start a search with the permission scopes needed to retrieve it."""
        scopes = [(entry, c, permission) for c in channels]
        if source:
            scopes.append((source["entry"], source["channel"], source["permission"]))
            if "image" in source or source.get("requires_playback"):
                scopes.append((source["entry"], source["channel"], "playback"))
        return self.search_jobs.start(user.id, factory, {
            "entry": entry, "channel": channel, "channels": channels,
            "permission": permission, "target": target, "scopes": scopes, "user": user, "address": address,
            "detail": str(detail)[:512], "search": audit_search, "started_at": datetime.now(UTC).isoformat(),
        })

    def recheck_sessions(self):
        """Stop work that no longer has permission after a policy change."""
        policy = self.data["policy"]
        for token, job in list(self.search_jobs.jobs.items()):
            if any(not permitted(policy, job["user"], channel, permission, job["address"], entry)
                   for entry, channel, permission in job["scopes"]):
                self.search_jobs.remove(token)
                self.audit(job["user"], "search_revoked", job["entry"], job["channel"])
        for token, session in list(self.active.items()):
            permission = "live" if session["kind"] == "live" else "playback"
            if not permitted(policy, session["user"], session["channel"], permission,
                             session.get("address"), session["entry"]):
                del self.active[token]
                self.close_stream(session["worker"])
                self.audit_watch(session, "watch_revoked", reason="permission_changed")

    def audit(self, user, action, entry, channel, detail="", *, session=None, search=None):
        record = {
            "time": datetime.now(UTC).isoformat(), "user": user.id,
            "name": user.name, "action": action, "entry": entry,
            "channel": channel, "detail": str(detail)[:256],
        }
        if session is not None:
            record["session"] = session
        if search is not None:
            record["search"] = search
        self.data["audit"].append(record)
        limit = self.data.get("policy", {}).get("audit_limit", DEFAULT_AUDIT_LIMIT)
        self.data["audit"] = self.data["audit"][-limit:]
        self.save()

    def audit_preview(self, user, entry, channel):
        """Record successful preview requests without flooding the activity log."""
        key = (user.id, entry, channel)
        now = monotonic()
        previous = self.preview_audit.pop(key, None)
        if previous is None or now - previous >= 300:
            self.audit(user, "preview_requested", entry, channel, "Camera thumbnail")
            previous = now
        self.preview_audit[key] = previous
        while len(self.preview_audit) > 4096:
            self.preview_audit.popitem(last=False)

    def audit_page(self, query, offset, limit):
        """Search the retained audit history, newest first."""
        query = str(query).strip().casefold()[:128]
        records = self.data["audit"]
        if not query:
            end = max(0, len(records) - offset)
            return {"records": records[max(0, end - limit):end][::-1], "total": len(records)}
        page, total = [], 0
        for record in reversed(records):
            if query not in " ".join(str(v) for v in record.values()).casefold():
                continue
            if offset <= total < offset + limit:
                page.append(record)
            total += 1
        return {"records": page, "total": total}

    def prune(self):
        """Expire activity when a browser stops reporting."""
        for token, session in list(self.active.items()):
            if monotonic() - session["seen"] > 30:
                del self.active[token]
                self.close_stream(session["worker"])
                self.audit_watch(session, "watch_end", reason="heartbeat_timeout", at=session["seen"])

    @staticmethod
    def session_audit(session, *, at=None, reason=None):
        """Describe a viewing session without exposing its access token."""
        at = monotonic() if at is None else at
        seconds = session.get("played_seconds", 0)
        if session.get("playing_since") is not None:
            seconds += max(0, at - session["playing_since"])
        started = session.get("started_at")
        until = None
        if started and "started" in session:
            until = (datetime.fromisoformat(started) +
                     timedelta(seconds=max(0, at - session["started"]))).isoformat()
        return {"id": session.get("audit_id"), "kind": session["kind"],
                "purpose": session.get("purpose"), "media": session.get("media"),
                "position": session.get("position"), "started": started,
                "observed_until": until, "viewed_seconds": int(seconds), "reason": reason}

    def audit_watch(self, session, action, *, reason=None, at=None):
        self.audit(session["user"], action, session["entry"], session["channel"],
                   self.watch_detail(session, at=at), session=self.session_audit(session, at=at, reason=reason))

    @staticmethod
    def watch_detail(session, *, at=None):
        """Describe a viewing session in the activity history."""
        seconds = session.get("played_seconds", 0)
        if session.get("playing_since") is not None:
            seconds += max(0, (monotonic() if at is None else at) - session["playing_since"])
        media = f' · {session["media"]}' if session.get("media") else ""
        position = f' · Position {session["position"]}' if session.get("position") else ""
        return f'{session["kind"]} · {session["purpose"]}{media}{position} · {int(seconds)}s viewed'

    def watch_activity(self, session, playing):
        """Record playback transitions and exclude paused time from viewing duration."""
        since = session.get("playing_since")
        if playing and since is None:
            session["playing_since"] = monotonic()
            self.audit_watch(session, "watch_resume")
        elif not playing and since is not None:
            session["played_seconds"] += monotonic() - since
            session["playing_since"] = None
            self.audit_watch(session, "watch_pause")

    def active_viewers(self):
        """Return the current authenticated panel sessions for the administrator monitor."""
        self.prune()
        viewers = []
        for session in self.active.values():
            entry = self.hass.config_entries.async_get_entry(session["entry"])
            device = getattr(entry, "runtime_data", None)
            camera = device.get_camera_by_id(session["channel"]) if device else None
            viewers.append({"user": session["user"].name, "entry": session["entry"],
                            "channel": session["channel"], "camera_name": camera.name if camera else None,
                            "kind": session["kind"], "purpose": session["purpose"],
                            "session_id": session.get("audit_id"),
                            "started": session["started_at"], "position": session.get("position"),
                            "playing": session.get("playing_since") is not None,
                            "viewing": self.watch_detail(session)})
        return viewers

    def active_searches(self):
        """Summarize unfinished recorder searches for the administrator monitor."""
        searches = []
        jobs = [job for job in self.search_jobs.jobs.values() if not job["task"].done()]
        jobs.extend(self.foreground_searches.values())
        for job in jobs:
            entry = self.hass.config_entries.async_get_entry(job["entry"])
            device = getattr(entry, "runtime_data", None)
            cameras = [device.get_camera_by_id(c) if device else None for c in job["channels"]]
            searches.append({"user": job["user"].name, "entry": job["entry"], "channels": job["channels"],
                             "camera_names": [c.name if c else str(n) for c, n in zip(cameras, job["channels"])],
                             "permission": job["permission"], "detail": job.get("detail", ""),
                             "started": job.get("started_at"), "search": job.get("search")})
        return searches

    def close_stream(self, worker):
        """Stop a stream once its authenticated viewing session ends."""
        if worker is None:
            return
        # Several independently authorized viewers may use the same live worker.
        if any(session.get("worker") is worker for session in self.active.values()):
            return
        for key, shared in list(self.live_workers.items()):
            if shared is worker:
                self.live_workers.pop(key, None)
        if worker not in self.streams:
            return
        self.streams.discard(worker)
        async def stop():
            from homeassistant.components.stream.const import ATTR_STREAMS
            worker.dynamic_stream_settings.preload_stream = False
            for relay in reversed(self.stream_relays.pop(worker, [])):
                await relay.close()
            await worker.stop()
            registered = self.hass.data.get("stream", {}).get(ATTR_STREAMS, [])
            if worker in registered:
                registered.remove(worker)
        self.hass.async_create_task(stop())

    async def live_worker(self, entry, device, channel, stream, convert):
        """Share one live producer per recorder, channel and stream configuration."""
        from .transcode import may_have_audio

        # Some recorders omit Audio.enabled while still sending an audio track.
        # Convert optional audio in that case so browser streams can play it.
        key = (entry.entry_id, channel, stream.id, bool(convert), may_have_audio(stream))
        generation = self.entry_generations.get(entry.entry_id, 0)
        lock = self.live_worker_locks.setdefault(key, asyncio.Lock())
        async with lock:
            if generation != self.entry_generations.get(entry.entry_id, 0):
                raise ValueError("Recorder was unloaded")
            worker = self.live_workers.get(key)
            if worker is not None:
                return worker
            source = await device.async_stream_source(stream, channel)
            worker = await self.play(source, transcode=convert, audio=key[-1])
            if generation != self.entry_generations.get(entry.entry_id, 0):
                self.close_stream(worker)
                raise ValueError("Recorder was unloaded")
            self.live_workers[key] = worker
            return worker

    async def close_entry(self, entry):
        """Revoke viewing sessions for an unloaded recorder."""
        self.entry_generations[entry] = self.entry_generations.get(entry, 0) + 1
        await self.video_pool.close_entry(entry)
        self.ptz_channels = {key for key in self.ptz_channels if key[0] != entry}
        for key in list(self.recording_index):
            if key[0] == entry:
                del self.recording_index[key]
        report = self.seek_channel_cache.pop(entry, None)
        if report and not report[1].done():
            report[1].cancel()
        engines = self.engine_status_cache.pop(entry, None)
        if engines and not engines[1].done():
            engines[1].cancel()
        for key, drive in list(self.ptz_drives.items()):
            if key[0] == entry:
                drive.update(None)
                await asyncio.gather(drive.task, return_exceptions=True)
        self.recorded_previews.close_entry(entry)
        self.clips.close_entry(entry)
        for session in list(self.talk_sessions.values()):
            if session.owner[1] == entry:
                session.task.cancel()
                await asyncio.gather(session.task, return_exceptions=True)
        for token, session in list(self.active.items()):
            if session["entry"] == entry:
                del self.active[token]
                self.close_stream(session["worker"])
                self.audit_watch(session, "watch_end", reason="recorder_unloaded")
        await self.search_jobs.close_entry(entry)

    def watch(self, user, entry, channel, kind, worker, purpose="", media="", playback_range=None, position=None, address=None):
        # Recorder startup can await network work while the policy changes.
        permission = "live" if kind == "live" else "playback"
        if not permitted(self.data.get("policy", {}), user, channel, permission, address, entry):
            self.close_stream(worker)
            raise web.HTTPForbidden()
        token = str(uuid4())
        purpose = str(purpose or "").strip()[:128] or ("Live monitoring" if kind == "live" else "Recording review")
        self.active[token] = {"user": user, "entry": entry, "channel": channel, "audit_id": str(uuid4()),
                              "kind": kind, "seen": monotonic(), "started": monotonic(),
                              "playing_since": None, "played_seconds": 0,
                              "started_at": datetime.now(UTC).isoformat(), "purpose": purpose,
                              "media": str(media)[:100], "worker": worker,
                              "playback_range": playback_range, "position": position.isoformat() if position else None,
                              "address": address}
        self.audit(user, "watch_start", entry, channel, f"{kind} · {purpose}" + (f" · {media}" if media else "")
                   + (f" · Position {position.isoformat()}" if position else ""),
                   session=self.session_audit(self.active[token]))
        from homeassistant.helpers.event import async_call_later

        @callback
        def check(_):
            self.prune()
            if token in self.active:
                async_call_later(self.hass, 31, check)

        async_call_later(self.hass, 31, check)
        return token

    def attach_images(self, value, user, entry, channel, permission, target=None, allowed_channels=None,
                      require_playback=False):
        """Replace device image paths with short-lived, user-bound references."""
        now = monotonic()
        self.images = {k: v for k, v in self.images.items() if v["expires"] > now}
        def visit(node, target=None, image_channel=channel):
            if isinstance(node, list):
                for item in node:
                    visit(item, target, image_channel)
            elif isinstance(node, dict):
                if allowed_channels and str(node.get("channelID", "")).isdigit():
                    candidate = int(node["channelID"])
                    if candidate in allowed_channels:
                        image_channel = candidate
                if node.get("targetType"):
                    stamp = node.get("startTime") or node.get("time") or node.get("picTime")
                    try:
                        stamp = parse_time(stamp).isoformat() if stamp else None
                    except (ValueError, TypeError, AttributeError):
                        stamp = None
                    target = {"type": node["targetType"], "rect": node.get("targetRect"),
                              "imageUUID": node.get("imageUUID"), "source_time": stamp}
                for key, item in list(node.items()):
                    if key in ("filePath", "picUrl", "picURL", "subPicUrl", "URL") and isinstance(item, str):
                        parsed = urlsplit(item)
                        path = parsed.path + ("?" + parsed.query if parsed.query else "")
                        node.pop(key)
                        if "previewToken" not in node and (parsed.path.startswith("/ISAPI/") or parsed.path == "/picture"
                                or parsed.path.startswith("/picture/")):
                            token = str(uuid4())
                            self.images[token] = {"user": user.id, "entry": entry, "channel": image_channel,
                                "permission": permission, "path": path, "target": target,
                                "requires_playback": require_playback,
                                "expires": now + 300}
                            node["previewToken"] = token
                    else:
                        visit(item, target, image_channel)
        visit(value, target)

    def attach_recorded_previews(self, events, user, entry, channel, permission):
        """Provide a recorded-frame fallback when the recorder supplies no picture."""
        retained = self.snapshots.event_index(entry, channel)
        for event in events:
            stamp = event.get("time")
            if not stamp:
                continue
            snapshot = retained.get(snapshot_stamp(stamp))
            if snapshot:
                token = str(uuid4())
                self.images[token] = {"user": user.id, "entry": entry, "channel": channel,
                    "permission": permission, "snapshot": snapshot, "requires_playback": True,
                    "expires": monotonic() + 300}
                event["image"] = {"previewToken": token, "revision": snapshot}
                continue
            existing = event.get("image", {}).get("previewToken")
            if existing:
                if existing in self.images:
                    self.images[existing]["recorded_time"] = stamp
                continue
            token = str(uuid4())
            self.images[token] = {"user": user.id, "entry": entry, "channel": channel,
                "permission": permission, "recorded_time": stamp, "requires_playback": True,
                "expires": monotonic() + 300}
            event["image"] = {"previewToken": token}

    async def play(self, source, relay=None, transcode=False, audio=False, *, recording=False, short_lead=False, defer=False):
        from homeassistant.components import stream
        from homeassistant.components.camera import get_dynamic_camera_stream_settings
        from homeassistant.setup import async_setup_component
        resources = [relay] if relay else []
        try:
            if not await async_setup_component(self.hass, "stream", {}):
                raise ValueError("Stream integration unavailable")
            if transcode or audio:
                from .transcode import TranscodeRelay, tune_recording_worker

                if not await async_setup_component(self.hass, "ffmpeg", {}):
                    raise ValueError("FFmpeg integration unavailable")
                from homeassistant.components.ffmpeg import get_ffmpeg_manager
                converter = TranscodeRelay(get_ffmpeg_manager(self.hass).binary, source,
                                           copy_video=not transcode, recording=recording)
                resources.append(converter)
                source = await converter.start()
            settings = await get_dynamic_camera_stream_settings(self.hass, "camera.hik_assistant")
            worker = stream.create_stream(self.hass, source, options={}, dynamic_stream_settings=settings)
            if recording and (transcode or audio):
                tune_recording_worker(worker, short_lead=short_lead)
            elif not recording:
                from .transcode import tune_live_worker

                tune_live_worker(worker, relayed=bool(transcode or audio))
        except BaseException:
            for resource in reversed(resources):
                await resource.close()
            raise
        self.stream_relays[worker] = resources
        worker.add_provider("hls")
        self.streams.add(worker)
        if defer:
            # The MP4 reader owns the RTSP connection until an HLS fallback.
            return worker
        try:
            await worker.start()
        except BaseException:
            self.close_stream(worker)
            raise
        return worker

    def stream_url(self, token):
        return f"/api/hik_assistant/stream/{token}/master_playlist.m3u8"

    def record_seek(self, user, token, address, timestamp):
        """Audit a buffered seek within the user's authorized playback session."""
        session = self.active.get(token)
        if (not session or session["user"].id != user.id or session["kind"] != "playback"
                or not permitted(self.data["policy"], user, session["channel"], "playback",
                                 address, session["entry"])):
            raise web.HTTPForbidden()
        bounds = session.get("playback_range")
        if not isinstance(timestamp, str) or len(timestamp) > 64 or not bounds:
            raise ValueError("Invalid playback position")
        moment = parse_time(timestamp)
        if not bounds[0] <= moment < bounds[1]:
            raise ValueError("Playback position is outside the session")
        session["position"] = moment.isoformat()
        self.audit(user, "watch_seek", session["entry"], session["channel"],
                   f"{moment.isoformat()} · {session['purpose']}", session=Explorer.session_audit(session))

    @staticmethod
    def report_position(session, timestamp):
        """Store the last reported playback position within the authorized recording."""
        bounds = session.get("playback_range")
        if session["kind"] != "playback" or not bounds or not isinstance(timestamp, str) or len(timestamp) > 64:
            return
        try:
            moment = parse_time(timestamp)
        except (ValueError, TypeError, OverflowError):
            return
        if bounds[0] <= moment < bounds[1]:
            session["position"] = moment.isoformat()


class ExplorerView(HomeAssistantView):
    """Authenticated panel API."""

    url = "/api/hik_assistant/explorer"
    name = "api:hik_assistant:explorer"
    requires_auth = True

    def __init__(self, explorer):
        self.explorer = explorer

    async def post(self, request):
        user = request[KEY_HASS_USER]
        ex = self.explorer
        monitor_token = None
        try:
            body = await request.json()
            action = body["action"]
            if action == "clip_watch":
                clip_id = body.get("clip")
                if not isinstance(clip_id, str) or len(clip_id) != 36:
                    raise web.HTTPNotFound()
                ref = ex.clips.get(clip_id)
                if not ref:
                    raise web.HTTPNotFound()
                _, entry_id, channel, _, stamp = ref
                if body.get("entry") != entry_id or str(body.get("channel")) != str(channel):
                    raise web.HTTPNotFound()
                address = policy_address(request)
                if not permitted(ex.data["policy"], user, channel, "playback", address, entry_id):
                    raise web.HTTPForbidden()
                token = ex.watch(user, entry_id, channel, "playback", None, "Notification review",
                                 f"Event {stamp}" if stamp else "Notification clip", address=address)
                result = {"token": token}
                refresh_id = request.get(KEY_HASS_REFRESH_TOKEN_ID)
                if refresh_id:
                    from homeassistant.components.http.auth import async_sign_path

                    path = "/api/hik_assistant/explorer/clip/" + clip_id + "?" + urlencode(
                        {"entry": entry_id, "channel": channel}
                    )
                    result["url"] = async_sign_path(ex.hass, path, timedelta(minutes=5),
                                                    refresh_token_id=refresh_id)
                return web.json_response(result)
            if action == "active_viewers":
                if not user.is_admin:
                    raise web.HTTPForbidden()
                return web.json_response({"active": ex.active_viewers(), "searches": ex.active_searches()})
            if action in ("search_poll", "search_cancel"):
                token = body.get("token")
                job = ex.search_jobs.get(token, user.id)
                if not job:
                    raise web.HTTPNotFound()
                if action == "search_cancel":
                    ex.search_jobs.remove(token)
                    ex.audit(user, "search_cancel", job["entry"], job["channel"])
                    return web.json_response({"ok": True})
                if any(not permitted(ex.data["policy"], user, c, p, policy_address(request), e)
                       for e, c, p in job["scopes"]):
                    ex.search_jobs.remove(token)
                    raise web.HTTPForbidden()
                task = job["task"]
                if not task.done():
                    return web.json_response({"status": "running"})
                ex.search_jobs.remove(token)
                if task.cancelled():
                    return web.json_response({"status": "cancelled"})
                target = job["target"]
                result = normalize_search_rows(task.result(), set(job["channels"]), target.get("type") if target else None)
                result = restrict_search_results(result, set(job["channels"]))
                ex.attach_images(result, user, job["entry"], job["channel"], job["permission"], target, set(job["channels"]))
                return web.json_response({"status": "complete", "result": result})
            if action in ("access_links", "save_access_links", "test_access_link"):
                from .access_events import ACCESS_OUTCOMES, AK_DOMAIN, access_event_types, linked_events
                if not user.is_admin:
                    raise web.HTTPForbidden()
                events = ex.access_frames.history()
                devices = {}
                for config in ex.hass.config_entries.async_entries(AK_DOMAIN):
                    devices[config.entry_id] = config.title
                for event in events:
                    devices.setdefault(event["device"], event["device_name"])
                if action in ("save_access_links", "test_access_link"):
                    links = body.get("links") if action == "save_access_links" else [body.get("link")]
                    if not isinstance(links, list) or len(links) > 500:
                        raise ValueError("Invalid access links")
                    cleaned = []
                    for link in links:
                        if not isinstance(link, dict) or link.get("device") not in devices:
                            raise ValueError("Unknown access device")
                        config = ex.hass.config_entries.async_get_entry(link.get("entry", ""))
                        channel = int(link.get("channel", 0))
                        device = getattr(config, "runtime_data", None)
                        if not config or config.domain != DOMAIN or not device or not device.get_camera_by_id(channel):
                            raise ValueError("Unknown camera")
                        category = link.get("category", "all")
                        event_type = str(link.get("type") or "all")
                        outcome = link.get("outcome") or "all"
                        if (category not in ("all", "access", "call", "system") or len(event_type) > 96
                                or outcome not in ("all", *ACCESS_OUTCOMES)):
                            raise ValueError("Invalid event filter")
                        item = {"device": link["device"], "entry": config.entry_id, "channel": channel,
                                "category": category, "type": event_type, "outcome": outcome}
                        if item not in cleaned:
                            cleaned.append(item)
                    if action == "test_access_link":
                        if len(cleaned) != 1:
                            raise ValueError("Choose one link")
                        link = cleaned[0]
                        matches = linked_events(events, cleaned, link["entry"], link["channel"])
                        ex.audit(user, action, link["entry"], link["channel"], link["device"])
                        if not matches:
                            return web.json_response({"event": None, "image": None})
                        event = max(matches, key=lambda item: item["stamp"])
                        config = ex.hass.config_entries.async_get_entry(link["entry"])
                        try:
                            image = await ex.access_frames.frame(event, config, link["channel"])
                        except Exception as err:
                            _LOGGER.debug("Access link preview frame unavailable (%s)", type(err).__name__)
                            image = None
                        return web.json_response({"event": event, "image": image})
                    ex.data["access_links"] = cleaned
                    ex.access_frames.last_archive = None
                    from time import time
                    # Do not replay history when pairing, and accept subsequent
                    # live events immediately rather than after the next poll.
                    ex.access_frames.notify_new_access_events(cleaned, time())
                    ex.audit(user, action, "", 0)
                return web.json_response({
                    "installed": bool(ex.hass.config_entries.async_entries(AK_DOMAIN)) or AK_DOMAIN in ex.hass.data,
                    "devices": [{"id": k, "name": v} for k, v in devices.items()],
                    "types": sorted({e["type"] for e in events}),
                    "event_types": access_event_types(events),
                    "links": ex.data["access_links"],
                })
            if action == "settings":
                if not user.is_admin:
                    raise web.HTTPForbidden()
                active = ex.active_viewers()
                cameras = []
                recorders = []
                for entry in ex.hass.config_entries.async_entries(DOMAIN):
                    device = getattr(entry, "runtime_data", None)
                    recorders.append({"id": entry.entry_id, "name": entry.title,
                                      "panel_only": bool(entry.options.get("panel_only", False))})
                    for camera in getattr(device, "cameras", []):
                        cameras.append({"key": f"{entry.entry_id}:{camera.id}",
                                        "name": f"{entry.title} · {camera.name}"})
                return web.json_response({"policy": ex.data["policy"],
                                          "active": active, "cameras": cameras, "recorders": recorders})
            if action == "set_camera_access":
                if not user.is_admin:
                    raise web.HTTPForbidden()
                entry = ex.hass.config_entries.async_get_entry(body.get("recorder", ""))
                if not entry or entry.domain != DOMAIN or not hasattr(entry, "runtime_data"):
                    raise web.HTTPNotFound()
                restricted = body.get("panel_only")
                if type(restricted) is not bool:
                    raise ValueError("Invalid camera access setting")
                if not restricted and ex.data["policy"].get("enforce_panel_only", False):
                    raise web.HTTPConflict(reason="Disable access enforcement before restoring standard entities.")
                if bool(entry.options.get("panel_only", False)) != restricted:
                    ex.hass.config_entries.async_update_entry(
                        entry, options={**entry.options, "panel_only": restricted})
                    ex.audit(user, action, entry.entry_id, 0,
                             "Hik Assistant only" if restricted else "Native camera access enabled")
                return web.json_response({"ok": True})
            if action in ("audit_page", "audit_export"):
                if not user.is_admin:
                    raise web.HTTPForbidden()
                if action == "audit_export":
                    return web.json_response({"audit": ex.data["audit"]})
                offset, limit = int(body.get("offset", 0)), int(body.get("limit", 100))
                if offset < 0 or not 1 <= limit <= 200:
                    raise ValueError("Invalid audit page")
                query = body.get("query", "")
                if str(query).strip():
                    # A large retained history can take time to filter. Keep the
                    # Home Assistant event loop available to streams and alerts.
                    page = await ex.hass.async_add_executor_job(ex.audit_page, query, offset, limit)
                else:
                    page = ex.audit_page(query, offset, limit)
                return web.json_response(page)
            if action == "watch_seek":
                ex.prune()
                ex.record_seek(user, body["token"], policy_address(request), body["time"])
                return web.json_response({"ok": True})
            if action in ("heartbeat", "watch_end"):
                ex.prune()
                token = body["token"]
                session = ex.active.get(token)
                if not session or session["user"].id != user.id:
                    raise web.HTTPForbidden()
                if action == "watch_end":
                    del ex.active[token]
                    ex.close_stream(session["worker"])
                    ex.audit_watch(session, "watch_end", reason="closed")
                else:
                    permission = "live" if session["kind"] == "live" else "playback"
                    if not permitted(ex.data["policy"], user, session["channel"], permission,
                                     policy_address(request), session["entry"]):
                        del ex.active[token]
                        ex.close_stream(session["worker"])
                        ex.audit_watch(session, "watch_revoked", reason="permission_changed")
                        raise web.HTTPForbidden()
                    session["seen"] = monotonic()
                    ex.report_position(session, body.get("position"))
                    if isinstance(body.get("playing"), bool):
                        ex.watch_activity(session, body["playing"])
                return web.json_response({"ok": True})
            if action == "save_policy":
                if not user.is_admin:
                    raise web.HTTPForbidden()
                policy = body["policy"]
                if not isinstance(policy, dict) or not isinstance(policy.get("users", {}), dict):
                    raise ValueError("Invalid policy")
                if "enforce_panel_only" in policy and not isinstance(policy["enforce_panel_only"], bool):
                    raise ValueError("Invalid camera access setting")
                limit = policy.get("audit_limit", DEFAULT_AUDIT_LIMIT)
                if type(limit) is not int or not 1000 <= limit <= MAX_AUDIT_LIMIT:
                    raise ValueError("Audit retention must be between 1000 and 100000 records")
                for field in ("local_networks", "proxy_networks"):
                    networks = policy.get(field, [])
                    if not isinstance(networks, list) or len(networks) > 128:
                        raise ValueError("Invalid network list")
                    for network in networks:
                        if not isinstance(network, str):
                            raise ValueError("Invalid network")
                        ipaddress.ip_network(network, strict=False)
                for channels in policy.get("users", {}).values():
                    for scopes in channels.values():
                        for scope in ("local", "remote"):
                            if not set(scopes.get(scope, [])).issubset(PERMISSIONS):
                                raise ValueError("Invalid permission")
                if policy.get("enforce_panel_only", False):
                    entries = [entry for entry in ex.hass.config_entries.async_entries(DOMAIN)
                               if not entry.options.get("panel_only", False)]
                    approved = body.get("restrict_recorders", [])
                    if not isinstance(approved, list) or set(approved) != {entry.entry_id for entry in entries}:
                        raise web.HTTPConflict(reason="Confirm all recorder integrations before enforcing access.")
                    for entry in entries:
                        ex.hass.config_entries.async_update_entry(
                            entry, options={**entry.options, "panel_only": True})
                ex.data["policy"] = policy
                ex.recheck_sessions()
                from homeassistant.helpers.dispatcher import async_dispatcher_send
                async_dispatcher_send(ex.hass, f"{DOMAIN}_access_policy_changed")
                ex.audit(user, action, "", 0)
                return web.json_response({"ok": True})
            if action == "devices":
                devices = []
                policy = ex.data["policy"]
                linked_channels = {(link.get("entry"), link.get("channel"))
                                   for link in ex.data["access_links"]}
                local = False if user.is_admin else is_local_peer(policy, policy_address(request))
                for entry in ex.hass.config_entries.async_entries(DOMAIN):
                    device = getattr(entry, "runtime_data", None)
                    if not device or not hasattr(device, "cameras"):
                        continue
                    cameras = []
                    for camera in device.cameras:
                        permissions = channel_permissions(policy, user, camera.id, local, entry.entry_id)
                        if permissions:
                            cameras.append({"id": camera.id, "name": camera.name,
                                            "linkedEvents": (entry.entry_id, camera.id) in linked_channels,
                                            "permissions": sorted(permissions)})
                    if cameras:
                        devices.append({"id": entry.entry_id, "name": entry.title, "cameras": cameras,
                                        "sharedVideo": True, "panelOnly": bool(getattr(entry, "options", {}).get("panel_only"))})
                return web.json_response({"devices": devices, "user_id": user.id})
            if action == "resolve_camera":
                entity_id = body.get("entity_id", "")
                entity = er.async_get(ex.hass).async_get(entity_id)
                if not entity or entity.platform != DOMAIN or entity.domain != "camera":
                    raise web.HTTPNotFound()
                config = ex.hass.config_entries.async_get_entry(entity.config_entry_id)
                device = getattr(config, "runtime_data", None)
                if not config or not device:
                    raise web.HTTPNotFound()
                for camera in device.cameras:
                    for stream in camera.streams:
                        unique_id = slugify(f"{device.device_info.serial_no.lower()}_{stream.id}")
                        if unique_id != entity.unique_id:
                            continue
                        if not permitted(ex.data["policy"], user, camera.id, "live", policy_address(request), config.entry_id):
                            raise web.HTTPForbidden()
                        return web.json_response({"entry": config.entry_id, "channel": camera.id, "name": camera.name})
                raise web.HTTPNotFound()
            entry = ex.hass.config_entries.async_get_entry(body["entry"])
            if not entry or entry.domain != DOMAIN or not hasattr(entry, "runtime_data"):
                raise ValueError("Device unavailable")
            device = entry.runtime_data
            channel = int(body["channel"])
            camera = device.get_camera_by_id(channel)
            if not camera:
                raise ValueError("Unknown channel")
            permission = ACTION_PERMISSIONS.get(action)
            if not permitted(ex.data["policy"], user, channel, permission, policy_address(request), entry.entry_id):
                raise web.HTTPForbidden()
            if permission == "talk":
                from .talkback import LiveTalk, speaker, transmit

                if not permitted(ex.data["policy"], user, channel, "live", policy_address(request), entry.entry_id):
                    raise web.HTTPForbidden()
                owner = (user.id, entry.entry_id, channel)
                if action in ("talk_data", "talk_close"):
                    session = ex.talk_sessions.get(body.get("session"))
                    if not session or session.owner != owner:
                        return web.json_response({"error": "Talk ended. Try sending a voice message."}, status=410)
                    if action == "talk_data":
                        session.push(body)
                        return web.json_response({"accepted": True})
                    await asyncio.wait_for(session.frames.put(None), timeout=1)
                    if not await asyncio.wait_for(session.task, timeout=5):
                        return web.json_response({"error": "Live talk unconfirmed. Try a voice message."}, status=502)
                    return web.json_response({"closed": True})
                output = await speaker(device, channel)
                if not output:
                    return web.json_response({"error": "No compatible speaker mapped to this camera."}, status=422)
                target, codec = output
                if action == "talk_status":
                    return web.json_response({"codec": codec})
                if body.get("codec") != codec:
                    raise ValueError("Speaker format changed")
                key = (entry.entry_id, target)
                if key in ex.speakers:
                    return web.json_response({"error": "Speaker is busy."}, status=409)
                if action == "talk_open":
                    session = LiveTalk(owner)
                    ex.audit(user, "talk_open", entry.entry_id, channel)
                    ex.speakers.add(key)
                    ex.talk_sessions[session.token] = session
                    session.task = ex.hass.async_create_task(session.run(ex, device, key))
                    return web.json_response({"session": session.token})
                ex.speakers.add(key)
                try:
                    ex.audit(user, "talk", entry.entry_id, channel)
                    await transmit(device, target, body.get("audio"))
                    return web.json_response({"sent": True})
                finally:
                    ex.speakers.discard(key)
            if action == "export":
                start, end = parse_time(body["start"]), parse_time(body["end"])
                if not 1 <= (end - start).total_seconds() <= 120 or end > datetime.now(UTC):
                    return web.json_response({"error": "Select 1–120 seconds of past footage."}, status=400)
                if ex.downloads.locked():
                    return web.json_response({"error": "Another export is running."}, status=429)
                async with ex.downloads:
                    ex.audit(user, "export", entry.entry_id, channel, f"{start.isoformat()} to {end.isoformat()}")
                    async with asyncio.timeout(180):
                        clip = await ex.clips.export_range(ex.hass, device, channel, start, end)
                    if not clip:
                        return web.json_response({"error": "Choose a shorter range within one continuous recording."}, status=422)
                    if not permitted(ex.data["policy"], user, channel, "playback", policy_address(request), entry.entry_id):
                        raise web.HTTPForbidden()
                    return web.Response(body=clip, content_type="video/mp4", headers={"Cache-Control": "no-store"})
            if action == "stream_status":
                if not user.is_admin:
                    raise web.HTTPForbidden()
                return web.json_response(await stream_diagnostics(device, entry, camera))
            if action == "stream_test":
                if not user.is_admin:
                    raise web.HTTPForbidden()
                stream = next((s for s in camera.streams if str(s.id) == str(body.get("stream"))
                               and s.enabled), None)
                if not stream:
                    raise ValueError("Select an enabled camera stream")
                kind = body.get("kind", "video")
                if kind not in ("video", "audio"):
                    raise ValueError("Invalid stream test type")
                if ex.stream_tests.locked():
                    raise web.HTTPTooManyRequests(reason="Stream tests are busy. Try again shortly.")
                from .stream_probe import probe_stream

                async with ex.stream_tests:
                    result = await probe_stream(ex.hass, device, entry, camera, stream, kind=kind)
                ex.audit(user, "stream_test", entry.entry_id, channel, f"Stream {stream.id} · {kind} · {result['state']}")
                return web.json_response(result)
            if action == "seek_status":
                status, report = await asyncio.gather(seek_capabilities(device, channel, overview=True,
                    engine_reader=lambda: cached_analysis_engines(ex, entry.entry_id, device, channel)),
                                                      cached_seek_channels(ex, entry.entry_id, device))
                status["textSearchEnabled"] = report["enabled"] if report else None
                status["channelReported"] = (channel in report["channels"]
                    if report and report["channels"] is not None else None)
                status["lastSearch"] = ex.seek_outcome(user, entry.entry_id, channel)
                return web.json_response(status)
            if action == "seek_limits":
                return web.json_response(await cached_seek_limits(ex, entry.entry_id, device))
            if action == "search_status":
                return web.json_response(await cached_analysis_engines(ex, entry.entry_id, device, channel))
            if action == "seek_examples":
                return web.json_response({"examples": await seek_examples(device, body.get("language", "English"))})
            if action == "seek_attributes":
                return web.json_response({"attributes": await seek_attributes(
                    device, body.get("target"), body.get("language", "English"))})
            if action == "seek_description":
                return web.json_response({"text": await seek_description(
                    device, body.get("target"), body.get("language", "English"), body.get("selections"))})
            if action in ("ptz", "ptz_status", "ptz_preset"):
                if not permitted(ex.data["policy"], user, channel, "live", policy_address(request), entry.entry_id):
                    raise web.HTTPForbidden()
                if action == "ptz_status":
                    try:
                        await ptz_request(device, "GET", f"PTZCtrl/channels/{channel}/capabilities")
                    except Exception:
                        return web.json_response({"supported": False, "presets": []})
                    ex.ptz_channels.add((entry.entry_id, channel))
                    presets = []
                    try:
                        raw = await device.request("GET", f"PTZCtrl/channels/{channel}/presets", present="xml")
                        presets = [{"id": p.get("id"), "name": p.get("presetName") or p.get("name") or p.get("id")}
                                   for p in xml_items(raw, "PTZPreset") if str(p.get("id", "")).isdigit()
                                   and p.get("enabled", "true").lower() != "false"]
                    except Exception:
                        pass
                    return web.json_response({"supported": True, "presets": presets})
                lock = ex.ptz_locks.setdefault((entry.entry_id, channel), asyncio.Lock())
                if action == "ptz" and body.get("direction") == "joystick":
                    await drive_ptz(ex, device, entry.entry_id, channel, user, body, lock)
                    return web.json_response({"ok": True})
                if (entry.entry_id, channel) in ex.ptz_drives:
                    raise web.HTTPConflict()
                if action == "ptz":
                    await move_ptz(device, channel, body.get("direction"), lock)
                else:
                    preset = int(body["preset"])
                    if not 1 <= preset <= 255:
                        raise ValueError("Invalid preset")
                    async with lock:
                        await ptz_request(device, "PUT", f"PTZCtrl/channels/{channel}/presets/{preset}/goto")
                ex.audit(user, action, entry.entry_id, channel, str(body.get("direction") or body.get("preset") or ""))
                return web.json_response({"ok": True})
            if action in ("events", "viewer_events", "access_revision", "access_events", "capture", "access_frame") and not permitted(
                    ex.data["policy"], user, channel, "playback", policy_address(request), entry.entry_id):
                raise web.HTTPForbidden()
            if action in ("viewer_events", "access_revision"):
                session = ex.active.get(body.get("token"))
                if (not session or session["user"].id != user.id or session["entry"] != entry.entry_id
                        or session["channel"] != channel):
                    raise web.HTTPForbidden()
                if action == "access_revision":
                    from .access_events import access_signature
                    now = datetime.now(UTC).timestamp()
                    matches = ex.access_frames.linked_history(ex.data["access_links"], entry.entry_id, channel,
                                                              now - 172800, now)
                    return web.json_response({"signature": access_signature(matches)})
            if action == "access_frame":
                matches = ex.access_frames.linked_history(ex.data["access_links"], entry.entry_id, channel)
                event = next((e for e in matches if e["id"] == body.get("eventId")), None)
                if not event:
                    raise web.HTTPNotFound()
                if body.get("cachedOnly"):
                    key = ex.access_frames.key(event["id"], entry.entry_id, channel)
                    return web.json_response({"image": ex.access_frames.frames.get(key, {}).get("image")})
                encoded = await ex.access_frames.frame(event, entry, channel)
                ex.audit(user, action, entry.entry_id, channel, event["time"])
                return web.json_response({"image": encoded})
            if action == "capture":
                from .event_frames import extract_frame

                kind = body.get("kind")
                if kind not in ("human", "vehicle", "face"):
                    raise ValueError("Invalid target type")
                moment = parse_time(body["eventTime"])
                end = moment + timedelta(seconds=5)
                row = await recording_at(device, channel, moment, end, moment)
                if not row:
                    raise ValueError("No recording found for this event")
                image = await extract_frame(ex.hass, device, safe_rtsp(device, row["playbackURI"], moment, end), channel)
                token = ex.captured_image(image, user, entry.entry_id, channel, kind, moment.isoformat())
                ex.audit(user, "capture", entry.entry_id, channel,
                         f'{moment.isoformat()} · {str(body.get("purpose") or "Event review")[:128]}')
                return web.json_response({"token": token})
            channels = [channel]
            if action in ("seek", "search"):
                similarity = body.get("similarity", 60)
                if type(similarity) is not int or not 0 <= similarity <= 100:
                    raise ValueError("Invalid similarity threshold")
                requested = body.get("channels", [channel])
                if not isinstance(requested, list) or not 1 <= len(requested) <= 32:
                    raise ValueError("Invalid channel selection")
                channels = list(dict.fromkeys(int(c) for c in requested))
                if channel not in channels:
                    channels.insert(0, channel)
                if any(not device.get_camera_by_id(c) or not permitted(
                        ex.data["policy"], user, c, permission, policy_address(request), entry.entry_id) for c in channels):
                    raise web.HTTPForbidden()
            key = f"{entry.entry_id}:{channel}"
            if action == "marks":
                return web.json_response({"marks": ex.data["marks"].get(key, {})})
            if action == "mark":
                plate = str(body["plate"]).strip()[:32]
                label = str(body["label"]).strip()[:64]
                if not plate:
                    raise ValueError("Plate required")
                save_plate_mark(ex, user, entry.entry_id, channel, plate, label)
                return web.json_response({"ok": True})
            if action == "nvr_plate_list":
                offset = body.get("offset", 0)
                group = body.get("group")
                query = str(body.get("query") or "").strip().casefold()[:32]
                if (type(offset) is not int or not 0 <= offset <= 30000
                        or (group is not None and (type(group) is not int or group not in (0, 1)))):
                    raise ValueError("Invalid plate list filter")
                from .plate_list import plate_entries, plate_list_revision
                requested_scope = body.get("scope", "auto")
                if requested_scope not in ("auto", "channel", "recorder"):
                    raise ValueError("Invalid plate list scope")
                # A camera's mark permission never grants access to a recorder-wide list.
                if not user.is_admin and requested_scope != "channel":
                    raise web.HTTPForbidden()
                try:
                    channel_rows = (await search_channel_plate_list(device, channel)
                                    if requested_scope != "recorder" else None)
                except httpx.HTTPStatusError as err:
                    if err.response.status_code == 403:
                        raise DeviceSearchError("The recorder denied access to the selected camera's plate list. "
                                                "Check its plate-list permissions or select the recorder-wide list.") from None
                    raise
                if requested_scope == "channel" and channel_rows is None:
                    raise DeviceSearchError("The recorder does not support reviewing the selected camera's plate list.")
                scope = "channel" if channel_rows is not None else "recorder"
                if channel_rows is None:
                    data = await export_recorder_plates(device)
                    entries = await ex.hass.async_add_executor_job(plate_entries, data)
                    channel_rows = [{"plate": p.upper(), "group": g} for p, g in entries.items()]
                rows = sorted((r for r in channel_rows if query in r["plate"].casefold()
                               and (group is None or r["group"] == group)), key=lambda r: r["plate"])
                revision = await ex.hass.async_add_executor_job(plate_list_revision, rows)
                if body.get("sync") is True and body.get("revision") == revision:
                    return web.json_response({"revision": revision, "unchanged": True})
                ex.audit(user, action, entry.entry_id, channel, f"List review · {query}")
                return web.json_response({"rows": rows[offset:offset + 100], "total": len(rows),
                                          "nextOffset": offset + 100 if offset + 100 < len(rows) else None,
                                          "scope": scope, "revision": revision})
            if action in ("nvr_mark", "mark_and_nvr"):
                if action == "mark_and_nvr" and not permitted(
                        ex.data["policy"], user, channel, "mark", policy_address(request), entry.entry_id):
                    raise web.HTTPForbidden()
                plate = str(body["plate"]).strip().upper()
                group = int(body["group"])
                if not plate or len(plate) > 32 or any(ord(c) < 32 for c in plate) or group not in (0, 1):
                    raise ValueError("Invalid plate or group")
                label = str(body.get("label") or "").strip()[:64]
                lock = ex.plate_locks.setdefault(entry.entry_id, asyncio.Lock())
                scope = body.get("scope", "recorder")
                if scope not in ("recorder", "channel"):
                    raise ValueError("Invalid plate list scope")
                if not user.is_admin and scope != "channel":
                    raise web.HTTPForbidden()
                detail = f"{plate} · {'allow' if group else 'block'} · {scope}"
                ex.audit(user, "nvr_mark_attempt", entry.entry_id, channel, detail)
                async with lock:
                    try:
                        if scope == "channel":
                            await update_recorder_plate(ex.hass, device, plate, group, channel=channel)
                        else:
                            await update_recorder_plate(ex.hass, device, plate, group)
                    except web.HTTPConflict:
                        ex.audit(user, "nvr_mark_conflict", entry.entry_id, channel, detail)
                        raise
                    except (httpx.HTTPError, web.HTTPBadGateway, ET.ParseError):
                        ex.audit(user, "nvr_mark_unverified", entry.entry_id, channel, detail)
                        ex.hass.bus.async_fire(f"{DOMAIN}_plate_mark", {
                            "entry_id": entry.entry_id, "channel": channel,
                        })
                        return web.json_response({"error": "Recorder update could not be verified. Check the NVR list before retrying."}, status=502)
                    except ValueError:
                        ex.audit(user, "nvr_mark_failed", entry.entry_id, channel, detail)
                        raise
                ex.audit(user, action, entry.entry_id, channel, detail)
                if action == "mark_and_nvr":
                    save_plate_mark(ex, user, entry.entry_id, channel, plate, label or ("Allowlist" if group else "Blocklist"))
                else:
                    ex.hass.bus.async_fire(f"{DOMAIN}_plate_mark", {
                        "entry_id": entry.entry_id, "channel": channel,
                    })
                return web.json_response({"ok": True})
            if action == "native_live":
                if getattr(entry, "options", {}).get("panel_only", False):
                    raise web.HTTPNotFound()
                from .transcode import quality_stream, stream_quality

                registry = er.async_get(ex.hass)
                entity_id = None
                streams = camera.streams
                if streams:
                    preferred = quality_stream(streams, body.get("quality", "auto"))
                    # Secondary entities are disabled by default in the HA registry.
                    # Try the main entity when the requested entity is not loaded.
                    streams = [preferred] + [s for s in streams if s is not preferred and s.enabled]
                for stream in streams:
                    unique_id = slugify(f"{device.device_info.serial_no.lower()}_{stream.id}")
                    candidate = registry.async_get_entity_id("camera", DOMAIN, unique_id)
                    if candidate and ex.hass.states.get(candidate):
                        entity_id = candidate
                        selected_stream = stream
                        break
                if not entity_id:
                    raise web.HTTPNotFound()
                token = ex.watch(user, entry.entry_id, channel, "live", None, body.get("purpose"),
                                 address=policy_address(request))
                return web.json_response({"entity_id": entity_id, "token": token,
                                          "quality": stream_quality(selected_stream),
                                          "audio": getattr(selected_stream, "audio", None),
                                          "hasSub": any(getattr(s, "type_id", None) == 2 and s.enabled for s in camera.streams)})
            if action in ("live", "prepare_live"):
                if not camera.streams:
                    raise ValueError("No stream")
                from .transcode import needs_h264, quality_stream, stream_quality

                stream = quality_stream(camera.streams, body.get("quality", "auto"))
                compatibility = body.get("compatible")
                if compatibility == "auto":
                    convert = needs_h264(stream.codec)
                else:
                    convert = bool(compatibility)
                native = body.get("nativeHevc") is True and compatibility == "auto" and needs_h264(stream.codec)
                warm = action == "prepare_live"
                # Never start a software encoder for speculation.
                if warm and convert and not native:
                    return web.json_response({"prepared": False})
                key = (entry.entry_id, channel, stream.id, convert, native)
                feed = None
                if warm or body.get("continuous") is True:
                    ptz = (entry.entry_id, channel) in ex.ptz_channels or "ptz" in (camera.name or "").lower()
                    feed = ex.video_pool.acquire(key, device, channel, stream, convert, native, ptz,
                                                 warm=warm, priority=body.get("priority") is True)
                if warm:
                    return web.json_response({"prepared": feed is not None})
                pipe = feed is not None
                worker = None if pipe else await ex.live_worker(entry, device, channel, stream, convert)
                token = ex.watch(user, entry.entry_id, channel, "live", worker, body.get("purpose"),
                                 address=policy_address(request))
                ex.audit(user, action, entry.entry_id, channel)
                ex.active[token]["low_latency"] = body.get("lowLatency") is True
                if pipe:
                    ex.active[token]["feed"] = feed
                # Shared viewers join at the newest independent live fragment.
                early = (body.get("earlyParts") is True and ex.active[token]["low_latency"]
                         and getattr(getattr(worker, "_stream_settings", None), "ll_hls", False))
                ex.active[token]["early_parts"] = early
                return web.json_response({"url": ex.stream_url(token), "token": token, "earlyParts": early, "continuous": pipe,
                                          "quality": stream_quality(stream), "audio": getattr(stream, "audio", None),
                                          "hasSub": any(getattr(s, "type_id", None) == 2 and s.enabled for s in camera.streams)})
            if action == "viewer_events":
                # Explicit windows allow the viewer to page through older history.
                if "start" in body or "end" in body:
                    start, end = parse_time(body["start"]), parse_time(body["end"])
                else:
                    now = datetime.now(UTC).timestamp()
                    end = datetime.fromtimestamp((int(now) // 60 + 1) * 60, UTC)
                    start = end - timedelta(hours=1)
            else:
                start, end = parse_time(body["start"]), parse_time(body["end"])
            max_days = 7 if action in ("seek", "search", "plates", "events", "access_events") else 1
            if end <= start or end - start > timedelta(days=max_days):
                raise ValueError(f"Choose a time range of up to {max_days} day(s)")
            detail = f"{start.isoformat()} – {end.isoformat()}"
            if action == "search":
                ref = ex.images.get(body.get("imageToken"))
                if (not ref or ref["user"] != user.id or ref["entry"] != entry.entry_id
                        or ref["expires"] < monotonic() or not ref.get("target")):
                    raise ValueError("Select a recent search result")
                if not permitted(ex.data["policy"], user, ref["channel"], ref["permission"],
                                 policy_address(request), ref["entry"]):
                    raise web.HTTPForbidden()
                if "image" in ref or ref.get("requires_playback"):
                    if not permitted(ex.data["policy"], user, ref["channel"], "playback",
                                     policy_address(request), ref["entry"]):
                        raise web.HTTPForbidden()
                if "image" in ref:
                    from .event_frames import normalized_rect
                    ref = {**ref, "target": {**ref["target"],
                           "rect": normalized_rect(body.get("rect", ref["target"]["rect"]))}}
            if action == "seek":
                detail += f' · {str(body.get("type", "all"))[:32]} · {str(body.get("text", ""))[:128]}'
            elif action == "plates" and body.get("plate"):
                detail += f' · Plate filter {str(body["plate"])[:32]}'
            if action == "search":
                detail = f"Image {ref['target'].get('imageUUID') or 'recorded frame'} · {detail}"
            if purpose := str(body.get("purpose") or "").strip()[:128]:
                detail = f"{detail} · {purpose}"
            search_detail = detail
            search_record = None
            if action in ("seek", "search", "plates"):
                image_ref = ref if action == "search" else None
                search_record = search_audit(action, body, start, end, channels, image_ref)
            if action != "viewer_events":
                for selected in channels:
                    ex.audit(user, action, entry.entry_id, selected, detail, search=search_record)
            if action in ("plates", "seek", "search"):
                monitor_token = str(uuid4())
                ex.foreground_searches[monitor_token] = {
                    "user": user, "entry": entry.entry_id, "channels": channels,
                    "permission": permission, "detail": search_detail[:512],
                    "started_at": datetime.now(UTC).isoformat(), "search": search_record,
                }
            if action in ("events", "viewer_events", "access_events"):
                from .access_events import access_signature
                linked = ex.access_frames.linked_history(ex.data["access_links"], entry.entry_id, channel,
                                                        start.timestamp(), end.timestamp())
                result = []
                next_page = None
                if action in ("events", "viewer_events"):
                    try:
                        if (isinstance(body.get("page"), dict) and type(body["page"].get("offset")) is int
                                and body["page"] == {"offset": 0}):
                            result, next_page = await ex.cached_events(entry, device, channel, start, end,
                                                                       quick=True, first_page=True)
                        elif "page" in body:
                            result, next_page = await indexed_events(device, channel, start, end, 1, body["page"])
                        else:
                            result = await ex.cached_events(entry, device, channel, start, end,
                                                            quick=action == "viewer_events" or body.get("quick") is True)
                    except Exception as err:
                        if not linked:
                            raise
                        _LOGGER.debug("Recorder event search unavailable (%s)", type(err).__name__)
                    if action == "viewer_events" and body.get("markersOnly") is True:
                        # Timeline markers need no image references or preview tokens.
                        result = [{key: event[key] for key in ("time", "type", "source", "accessEventId")
                                   if key in event} for event in result]
                    else:
                        ex.attach_images(result, user, entry.entry_id, channel, permission, require_playback=True)
                        ex.attach_recorded_previews(result, user, entry.entry_id, channel, permission)
                for event in linked if not (body.get("page") or {}).get("offset") else []:
                    label = event["type"] + (" · " + event["outcome"] if event.get("outcome", "unknown") != "unknown" else "")
                    result.append({"time": event["time"], "type": label, "accessEventId": event["id"],
                                   "source": "AK Access Control", "deviceName": event["device_name"],
                                   **({"actor": event["actor"]} if event.get("actor") else {})})
                if action == "events":
                    result = filter_indexed_events(result, body.get("eventTypeFilter", ""))
                return web.json_response({"result": result, "accessSignature": access_signature(linked),
                                          "nextPage": next_page})
            elif action in ("recordings", "play"):
                key = (entry.entry_id, channel)
                cached = None
                if action == "play" and body.get("eventTime") and not body.get("page"):
                    until, rows = ex.recording_index.get(key, (0, []))
                    if until > monotonic():
                        cached = select_recording_row(rows, body["eventTime"])
                if cached:
                    result, recording_next = [cached], None
                else:
                    result, recording_next = await recording_page(device, channel, start, end, body.get("page"))
                    if action == "recordings" and result and not (body.get("page") or {}).get("offset"):
                        # Copy before removing private playback URIs from the response.
                        if len(ex.recording_index) >= 64 and key not in ex.recording_index:
                            ex.recording_index.pop(next(iter(ex.recording_index)))
                        ex.recording_index[key] = monotonic() + 60, [dict(row) for row in result[:100]]
                if action == "play":
                    uri = select_recording(result, body.get("eventTime"))
                    seen = set()
                    while not uri and recording_next:
                        signature = tuple(item.get("playbackURI") for item in result)
                        if signature in seen:
                            raise ValueError("Recorder repeated a recording page")
                        seen.add(signature)
                        result, recording_next = await recording_page(device, channel, start, end, recording_next)
                        uri = select_recording(result, body.get("eventTime"))
                    if not uri:
                        raise ValueError("No recording found")
                    segment = next(item for item in result if item.get("playbackURI") == uri)
                    start = max(start, parse_time(segment["startTime"]))
                    end = min(end, parse_time(segment["endTime"]))
                    playback_from = playback_start(start, end, body.get("eventTime"))
                    # The recorder accepts whole seconds. Avoid waiting for a second of
                    # pre-roll before decoding the selected instant on interactive seeks.
                    interactive = body.get("lowLatency") is True and bool(body.get("eventTime"))
                    if interactive:
                        playback_from = max(start, parse_time(body["eventTime"]).replace(microsecond=0))
                    source, relay = await device.async_playback_source(safe_rtsp(device, uri, playback_from, end), channel)
                    # Recorder search metadata can report a different codec from the RTSP track.
                    convert = bool(body.get("compatible"))
                    # Recorded audio can differ from the current live stream settings.
                    # The relay maps audio optionally, so silent recordings still work.
                    offset = (parse_time(body["eventTime"]) - playback_from).total_seconds() if body.get("eventTime") else 0
                    direct = interactive and body.get("continuous") is True
                    worker = await ex.play(source, relay, transcode=convert, audio=True,
                                           recording=True, short_lead=interactive or 0 < offset <= 1,
                                           defer=direct)
                    media = f"{playback_from.isoformat()} – {end.isoformat()}"
                    token = ex.watch(user, entry.entry_id, channel, "playback", worker, body.get("purpose"),
                                     media, playback_range=(playback_from, end), address=policy_address(request),
                                     position=parse_time(body["eventTime"]) if body.get("eventTime") else playback_from)
                    if direct:
                        ex.active[token]["pipe"] = (None, source, convert)
                        track = nvr_track_request(device, channel, uri, playback_from, end)
                        if track and body.get("indexedOnly") is not True:
                            ex.active[token]["nvr_track"] = (device, track)
                        ex.active[token]["native_hevc"] = not convert
                    if interactive and getattr(getattr(worker, "_stream_settings", None), "ll_hls", False):
                        ex.active[token]["early_parts"] = True
                    return web.json_response({"url": ex.stream_url(token), "token": token,
                                              "earlyParts": ex.active[token].get("early_parts", False),
                                              "continuous": direct,
                                              "playbackStart": playback_from.isoformat(),
                                              "playbackEnd": end.isoformat(),
                                              "offset": max(0, offset)})
                for item in result:
                    item.pop("playbackURI", None)
                return web.json_response({"result": result, "nextPage": recording_next})
            elif action == "plates":
                plate_warning = None
                plate_filter = str(body.get("plate", "")).strip().casefold()[:32]
                page = body.get("page")
                scope = (user.id, entry.entry_id, channel, start, end, plate_filter)
                ex.plate_pages = {k: v for k, v in ex.plate_pages.items() if v[0] > monotonic()}
                if page is not None:
                    saved = ex.plate_pages.get(page.get("id")) if isinstance(page, dict) and isinstance(page.get("id"), str) else None
                    if (not isinstance(page, dict) or not isinstance(page.get("id"), str)
                            or not saved or saved[1] != scope or type(page.get("offset")) is not int
                            or not 0 < page["offset"] <= saved[2]):
                        raise ValueError("Search page expired. Run the search again.")
                next_page = None
                labels = {p.strip().casefold(): label for p, label in ex.data["marks"].get(key, {}).items()}
                result = [] if page else [{"licensePlate": p["plate"], "picTime": p["time"],
                           "label": labels.get(p["plate"].strip().casefold(), ""),
                           "snapshotToken": p.get("snapshot")}
                          for p in reversed(ex.data["plates"])
                          if p.get("entry_id") == entry.entry_id and p.get("channel_id") == channel
                          and start <= parse_time(p["time"]) <= end
                          and plate_filter in p["plate"].casefold()]
                if body.get("retainedOnly") is True:
                    if page is not None:
                        raise ValueError("Retained alerts do not support recorder pagination")
                else:
                    try:
                        found, next_page, plate_warning = await plate_history(device, channel, start, end, page)
                        result.extend(found)
                        if next_page:
                            if len(ex.plate_pages) >= 1024:
                                ex.plate_pages.pop(next(iter(ex.plate_pages)))
                            previous = ex.plate_pages.get(next_page["id"], (0, None, 0))[2]
                            ex.plate_pages[next_page["id"]] = (monotonic() + 300, scope, max(previous, next_page["offset"]))
                    except DeviceSearchError:
                        if page:
                            raise
                        if not result:
                            raise
                        plate_warning = "Recorder history unavailable. Showing retained alerts only."
                if plate_filter:
                    result = [item for item in result if plate_filter in
                              str(item.get("licensePlate", item.get("plateNo", ""))).casefold()]
                def in_range(item):
                    stamp = item.get("picTime") or item.get("captureTime")
                    if not stamp:
                        return True
                    try:
                        return start <= parse_time(stamp) <= end
                    except ValueError:
                        return True
                result = merge_plate_events([item for item in result if in_range(item)])
                ex.attach_images(result, user, entry.entry_id, channel, permission)
                for item in result:
                    if item.get("image", {}).get("previewToken"):
                        item["previewToken"] = item.pop("image")["previewToken"]
                for item in result:
                    item.pop("picURL", None)
                    plate = item.get("licensePlate") or item.get("plateNo")
                    if plate:
                        item["label"] = labels.get(str(plate).strip().casefold(), "")
            elif action == "seek":
                detail = str(body.get("text", "")).strip()
                language = body.get("language", "English")
                limits = await cached_seek_limits(ex, entry.entry_id, device)
                if not detail or len(detail) > limits["maxText"]:
                    raise ValueError(f"Enter a description of up to {limits['maxText']} characters")
                if len(channels) > limits["maxChannels"]:
                    raise ValueError(f"This recorder supports up to {limits['maxChannels']} cameras per AcuSeek search")
                if not isinstance(language, str) or not re.fullmatch(r"[A-Za-z][A-Za-z _-]{0,39}", language):
                    raise ValueError("Invalid search language")
                payload = {"channelList": channels, "startTime": start.isoformat(timespec="seconds"),
                           "endTime": end.isoformat(timespec="seconds"), "text": detail, "language": language, "similarity": similarity}
                if body.get("exampleKey") is not None and language != "English":
                    examples = await seek_examples(device, language)
                    example = next((item for item in examples if item["key"] == body["exampleKey"]
                                    and item["text"] == detail), None)
                    if not example:
                        raise ValueError("Search example changed")
                    payload.update(scenario="exampleTerm", key=example["key"])
                if body.get("type") in ("human", "vehicle", "nonmotorVehicle", "item", "animal"):
                    payload["type"] = [body["type"]]
                if body.get("background") is True:
                    token = ex.start_search(user, lambda: ex.tracked_text_search(
                        user, entry.entry_id, channels, device, payload, similarity),
                                            entry.entry_id, channel, channels, permission,
                                            address=policy_address(request), detail=search_detail, audit_search=search_record)
                    return web.json_response({"status": "running", "token": token})
                result = await ex.tracked_text_search(user, entry.entry_id, channels, device, payload, similarity)
            elif action == "search":
                if body.get("background") is True:
                    token = ex.start_search(user, lambda: picture_search(device, ref, channels, start, end, similarity),
                                            entry.entry_id, channel, channels, permission, ref.get("target"), ref,
                                            address=policy_address(request), detail=search_detail, audit_search=search_record)
                    return web.json_response({"status": "running", "token": token})
                result = await picture_search(device, ref, channels, start, end, similarity)
            else:
                raise ValueError("Unknown action")
            if action in ("seek", "search"):
                target = ref.get("target") if action == "search" else None
                result = normalize_search_rows(result, set(channels), target.get("type") if target else None)
                result = restrict_search_results(result, set(channels))
                ex.attach_images(result, user, entry.entry_id, channel, permission, target, set(channels))
            return web.json_response({"result": result, **({"nextPage": next_page, "warning": plate_warning}
                                      if action == "plates" else {})})
        except web.HTTPException:
            raise
        except SearchBusyError as err:
            return web.json_response({"error": str(err)}, status=429)
        except DeviceSearchError as err:
            return web.json_response({"error": str(err)}, status=502)
        except httpx.TimeoutException:
            return web.json_response({"error": "The recorder timed out processing the request."}, status=504)
        except httpx.HTTPError:
            return web.json_response({"error": "The recorder connection failed during the request."}, status=502)
        except (ValueError, KeyError, TypeError, ET.ParseError, AttributeError):
            return web.json_response({"error": "Invalid request or no matching recording"}, status=400)
        except Exception as err:
            _LOGGER.warning("CCTV explorer request failed (%s)", type(err).__name__)
            return web.json_response({"error": "Device request failed or unsupported"}, status=502)
        finally:
            if monitor_token is not None:
                ex.foreground_searches.pop(monitor_token, None)


class ExplorerPreviewView(HomeAssistantView):
    """Serve cached camera tiles under the same live-view policy."""

    url = "/api/hik_assistant/explorer/preview/{entry}/{channel}"
    name = "api:hik_assistant:explorer:preview"
    requires_auth = True

    def __init__(self, explorer):
        self.explorer = explorer

    async def get(self, request, entry, channel):
        ex = self.explorer
        user = request[KEY_HASS_USER]
        if not channel.isdigit():
            raise web.HTTPNotFound()
        channel = int(channel)
        if not permitted(ex.data["policy"], user, channel, "live", policy_address(request), entry):
            raise web.HTTPForbidden()
        config = ex.hass.config_entries.async_get_entry(entry)
        if not config or config.domain != DOMAIN or not getattr(config, "runtime_data", None):
            raise web.HTTPNotFound()
        if request.query.get("fresh") == "1":
            ex.prune()
            token = request.headers.get("X-Hik-Session", "")
            session = ex.active.get(token)
            if (not session or session["user"].id != user.id or session["kind"] != "live"
                    or session["entry"] != entry or session["channel"] != channel):
                raise web.HTTPForbidden()
            try:
                image = await ex.live_snapshot(config, channel)
            except Exception:
                raise web.HTTPServiceUnavailable() from None
            return web.Response(body=image, content_type="image/jpeg", headers={"Cache-Control": "no-store"})
        try:
            image, stamp = await ex.preview(config, channel)
        except (ValueError, TimeoutError, httpx.HTTPError):
            raise web.HTTPServiceUnavailable() from None
        except Exception:
            raise web.HTTPServiceUnavailable() from None
        ex.audit_preview(user, entry, channel)
        cached = ex.preview_cache.get((entry, channel))
        refreshing = bool(ex.preview_tasks.get((entry, channel)) or (cached and cached[2] != stamp))
        return web.Response(body=image, content_type="image/jpeg", headers={
            "Cache-Control": "no-store", "X-Preview-Time": stamp,
            "X-Preview-Refreshing": "1" if refreshing else "0",
        })


class ExplorerImageView(HomeAssistantView):
    """Serve only images referenced by an authorized search result."""

    url = "/api/hik_assistant/explorer/image/{token}"
    name = "api:hik_assistant:explorer:image"
    requires_auth = True

    def __init__(self, explorer):
        self.explorer = explorer

    async def get(self, request, token):
        ex = self.explorer
        user = request[KEY_HASS_USER]
        ref = ex.images.get(token)
        if not ref or ref["expires"] < monotonic() or ref["user"] != user.id:
            raise web.HTTPNotFound()
        if not permitted(ex.data["policy"], user, ref["channel"], ref["permission"], policy_address(request), ref["entry"]):
            raise web.HTTPForbidden()
        if ref.get("requires_playback") and not permitted(
                ex.data["policy"], user, ref["channel"], "playback", policy_address(request), ref["entry"]):
            raise web.HTTPForbidden()
        if "snapshot" in ref:
            snapshot = ex.snapshots.get(ref["snapshot"])
            if not snapshot or snapshot["entry"] != ref["entry"] or snapshot["channel"] != ref["channel"]:
                raise web.HTTPNotFound()
            return web.Response(body=snapshot["image"], content_type="image/jpeg", headers={"Cache-Control": "no-store"})
        if "image" in ref:
            if not permitted(ex.data["policy"], user, ref["channel"], "playback", policy_address(request), ref["entry"]):
                raise web.HTTPForbidden()
            return web.Response(body=ref["image"], content_type="image/jpeg", headers={"Cache-Control": "no-store"})
        entry = ex.hass.config_entries.async_get_entry(ref["entry"])
        if not entry or not hasattr(entry, "runtime_data"):
            raise web.HTTPNotFound()
        device = entry.runtime_data
        if "recorded_time" in ref:
            if "path" not in ref:
                return await self.recorded_response(entry, ref)
        try:
            if not device._auth_method:
                await device._detect_auth_method()
            async with device._session.stream("GET", device.host + ref["path"],
                    auth=device._auth_method, timeout=15, follow_redirects=False) as response:
                if response.status_code != 200 or not response.headers.get("content-type", "").startswith("image/"):
                    raise web.HTTPNotFound()
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > 8 * 1024 * 1024:
                        raise web.HTTPRequestEntityTooLarge(max_size=8 * 1024 * 1024, actual_size=len(data))
                return web.Response(body=bytes(data), content_type=response.headers["content-type"].split(";")[0],
                                    headers={"Cache-Control": "no-store"})
        except web.HTTPException:
            if "recorded_time" in ref:
                return await self.recorded_response(entry, ref)
            raise
        except Exception:
            if "recorded_time" in ref:
                return await self.recorded_response(entry, ref)
            raise web.HTTPBadGateway() from None

    async def recorded_response(self, entry, ref):
        """Serve a recording frame when the recorder has no usable picture."""
        try:
            image = await self.explorer.recorded_previews.frame(entry, ref["channel"], ref["recorded_time"])
        except Exception as err:
            _LOGGER.debug("Recorded event preview unavailable (%s)", type(err).__name__)
            raise web.HTTPNotFound() from None
        return web.Response(body=image, content_type="image/jpeg", headers={"Cache-Control": "no-store"})


class ExplorerClipView(HomeAssistantView):
    """Serve notification clips with the same permissions as playback."""

    url = "/api/hik_assistant/explorer/clip/{token}"
    name = "api:hik_assistant:explorer:clip"
    requires_auth = True

    def __init__(self, explorer):
        self.explorer = explorer

    async def get(self, request, token):
        ex = self.explorer
        ref = ex.clips.get(token)
        if not ref:
            raise web.HTTPNotFound()
        clip, entry, channel, _, stamp = ref
        selection = getattr(request, "query", {})
        if (("entry" in selection or "channel" in selection)
                and (selection.get("entry") != entry or selection.get("channel") != str(channel))):
            raise web.HTTPNotFound()
        user = request[KEY_HASS_USER]
        if not permitted(ex.data["policy"], user, channel, "playback", policy_address(request), entry):
            raise web.HTTPForbidden()
        from .event_clips import clip_byte_range

        size = len(clip)
        requested = request.headers.get("Range")
        # Without a validator an If-Range request must receive the full representation.
        if request.headers.get("If-Range"):
            requested = None
        try:
            start, end = clip_byte_range(requested, size)
        except ValueError:
            raise web.HTTPRequestRangeNotSatisfiable(headers={"Content-Range": f"bytes */{size}"}) from None
        if ex.clips.first_view(user.id, token):
            if stamp:
                ex.audit(user, "clip_fetch", entry, channel, f"Notification event {stamp}")
            else:
                ex.audit(user, "clip_fetch", entry, channel)
        headers = {"Cache-Control": "no-store", "Accept-Ranges": "bytes"}
        if requested:
            headers["Content-Range"] = f"bytes {start}-{end - 1}/{size}"
        return web.Response(body=clip[start:end], status=206 if requested else 200,
                            content_type="video/mp4", headers=headers)


class ExplorerSnapshotView(HomeAssistantView):
    """Serve retained event images under the explorer access policy."""

    url = "/api/hik_assistant/explorer/snapshot/{token}"
    name = "api:hik_assistant:explorer:snapshot"
    requires_auth = True

    def __init__(self, explorer):
        self.explorer = explorer

    async def get(self, request, token):
        ex = self.explorer
        ref = ex.snapshots.get(token)
        if not ref:
            raise web.HTTPNotFound()
        user = request[KEY_HASS_USER]
        # Retained event images reveal historical footage, even when requested
        # from a notification. Apply the same policy as recording playback.
        if not permitted(ex.data["policy"], user, ref["channel"], "playback", policy_address(request), ref["entry"]):
            raise web.HTTPForbidden()
        ex.audit(user, "snapshot_view", ref["entry"], ref["channel"])
        return web.Response(body=ref["image"], content_type="image/jpeg", headers={"Cache-Control": "no-store"})


def standard_live_playlist(text):
    """Expose complete segments to clients that do not need low-latency HLS."""
    if "#EXT-X-PART-INF:" not in text:
        return text
    prefixes = ("#EXT-X-PART:", "#EXT-X-PART-INF:", "#EXT-X-SERVER-CONTROL:",
                "#EXT-X-PRELOAD-HINT:", "#EXT-X-RENDITION-REPORT:", "#EXT-X-START:")
    return "\n".join(line for line in text.splitlines() if not line.startswith(prefixes)) + "\n"


def client_live_playlist(text, low_latency=False):
    """Preserve partial segments for clients that explicitly request them."""
    return text if low_latency else standard_live_playlist(text)


def native_playlist(text, token, sign):
    """Convert an HA playlist to signed, permission-checked full segments."""
    resource = r"(?:\./)?(?:playlist\.m3u8|init\.mp4|segment/\d+(?:\.\d+)?\.m4s)"

    def signed(path):
        path = path.removeprefix("./")
        return sign(f"/api/hik_assistant/stream/{token}/{path}")

    lines = []
    for line in text.splitlines():
        if line.startswith(("#EXT-X-PART:", "#EXT-X-PART-INF:", "#EXT-X-SERVER-CONTROL:",
                            "#EXT-X-PRELOAD-HINT:", "#EXT-X-RENDITION-REPORT:")):
            continue
        if re.fullmatch(resource, line):
            line = signed(line)
        elif line.startswith("#EXT-X-MAP:"):
            line = re.sub(r'URI="(' + resource + r')"', lambda m: f'URI="{signed(m[1])}"', line)
        lines.append(line)
    return "\n".join(lines) + "\n"


def live_start(track):
    """Join an existing producer at a recent keyframe without crossing discontinuities."""
    segments = track.get_segments()
    if not segments or segments[0].stream_id != segments[-1].stream_id:
        return None
    age = 0
    for segment in reversed(segments):
        for index in reversed(range(len(segment.parts))):
            part = segment.parts[index]
            if part.has_keyframe:
                return segment.sequence, index
            age += part.duration
            if age > 3:
                return None
    if len(segments) == 1 and not segments[0].parts:
        return segments[0].sequence, 0
    return None


def append_live_parts(response, segment, index):
    """Send ready fragments together, limiting copying and never waiting to fill a batch."""
    chunks = [response.body]
    size = len(response.body)
    while index < len(segment.parts) and len(chunks) < 9:
        data = segment.parts[index].data
        if size + len(data) > 1024 * 1024:
            break
        chunks.append(data)
        size += len(data)
        index += 1
    if len(chunks) > 1:
        response.body = b"".join(chunks)
    if segment.complete and index == len(segment.parts):
        return segment.sequence + 1, 0
    return segment.sequence, index


class ExplorerStreamView(HomeAssistantView):
    """Serve HLS only to the authenticated user who opened the session."""

    url = r"/api/hik_assistant/stream/{token}/{resource:.*}"
    name = "api:hik_assistant:explorer:stream"
    requires_auth = True

    def __init__(self, explorer):
        self.explorer = explorer

    async def get(self, request, token, resource):
        from homeassistant.components.stream import hls

        ex = self.explorer
        ex.prune()
        session = ex.active.get(token)
        user = request[KEY_HASS_USER]
        if not session or session["user"].id != user.id:
            raise web.HTTPNotFound()
        permission = "live" if session["kind"] == "live" else "playback"
        if not permitted(ex.data["policy"], user, session["channel"], permission, policy_address(request), session["entry"]):
            raise web.HTTPForbidden()
        if (resource == "live.mp4" and session["kind"] in ("live", "playback")
                and ("pipe" in session or "feed" in session)):
            from .live_pipe import serve

            address = policy_address(request)

            def allowed():
                return (ex.active.get(token) is session and monotonic() - session["seen"] <= 30
                        and user.is_active and permitted(ex.data["policy"], user, session["channel"],
                                                         permission, address, session["entry"]))

            if "feed" in session:
                return await session.pop("feed").serve(request, allowed)
            return await serve(request, ex.hass, session, allowed)
        if session.get("worker") is None:
            raise web.HTTPNotFound()
        sequence = part = ""
        if resource == "master_playlist.m3u8":
            # The standard player addresses every fragment by index. Never
            # return bundled fragments after switching back to HLS.
            session["early_parts"] = False
            view = hls.HlsMasterPlaylistView()
        elif resource == "playlist.m3u8":
            view = hls.HlsPlaylistView()
        elif resource == "init.mp4":
            view = hls.HlsInitView()
        elif match := re.fullmatch(r"segment/(\d+)\.(\d+)\.m4s", resource):
            sequence, part = match.groups()
            view = hls.HlsPartView()
        elif match := re.fullmatch(r"segment/(\d+)\.m4s", resource):
            sequence = match.group(1)
            view = hls.HlsSegmentView()
        else:
            raise web.HTTPNotFound()
        session["seen"] = monotonic()
        await session["worker"].start()
        # Let interactive recordings and fresh live streams consume the same authenticated fMP4 parts
        # before the master playlist has a complete keyframe interval.
        track = None
        if session.get("early_parts") and (resource == "init.mp4" or part):
            track = session["worker"].add_provider("hls")
            if resource == "init.mp4" and not track.sequences:
                await track.recv()
        response = await view.handle(request, session["worker"], sequence, part)
        if track is not None and response.status == 200:
            if resource == "init.mp4":
                first = next(iter(track.get_segments()), None)
                if first:
                    with suppress(Exception):
                        start = live_start(track) if session["kind"] == "live" else (0, 0)
                        if start and (session["kind"] == "live" or first.sequence == 0):
                            codecs = hls.get_codec_string(first.init)
                            response.headers["Content-Type"] = f'video/mp4; codecs="{codecs}"'
                            if session["kind"] == "live":
                                start = append_live_parts(response, track.get_segment(start[0]), start[1])
                            response.headers["Link"] = f'<segment/{start[0]}.{start[1]}.m4s>; rel="next"'
            elif segment := track.get_segment(int(sequence)):
                index = int(part) + 1
                number = segment.sequence
                if session["kind"] == "live":
                    number, index = append_live_parts(response, segment, index)
                elif segment.complete and index == len(segment.parts):
                    number, index = number + 1, 0
                response.headers["Link"] = f'<{number}.{index}.m4s>; rel="next"'
        if (session["kind"] == "live" and resource == "playlist.m3u8"
                and response.status == 200 and not session.get("native")):
            response = web.Response(
                text=client_live_playlist(response.body.decode(), session.get("low_latency", False)),
                content_type="application/vnd.apple.mpegurl",
            )
        if session.get("native") and resource.endswith(".m3u8") and response.status == 200:
            from homeassistant.components.http.auth import async_sign_path

            refresh_id = request.get(KEY_HASS_REFRESH_TOKEN_ID)
            if not refresh_id:
                raise web.HTTPForbidden()
            playlist = native_playlist(response.body.decode(), token, lambda path: async_sign_path(
                ex.hass, path, timedelta(hours=12), refresh_token_id=refresh_id))
            response = web.Response(text=playlist, content_type="application/vnd.apple.mpegurl")
        if session.get("native") and resource.startswith("segment/") and response.status == 200:
            if session.get("playing_since") is None:
                ex.watch_activity(session, True)
        response.headers["Cache-Control"] = "no-store"
        return response


def save_plate_mark(explorer, user, entry, channel, plate, label):
    """Save a review label and notify connected dashboard sessions."""
    marks = explorer.data["marks"].setdefault(f"{entry}:{channel}", {})
    plate = plate.strip().upper()
    for existing in list(marks):
        if existing.strip().casefold() == plate.casefold():
            del marks[existing]
    if label:
        marks[plate] = label
    explorer.audit(user, "mark", entry, channel, f"{plate} · {label or 'removed'}")
    explorer.hass.bus.async_fire(f"{DOMAIN}_plate_mark", {"entry_id": entry, "channel": channel})


async def search_channel_plate_list(device, channel):
    """Read the channel list, or return None when the device explicitly lacks the endpoint."""
    from .plate_list import parse_plate_search, plate_search_request

    if not device._auth_method:
        await device._detect_auth_method()
    url = device.get_isapi_url(f"Traffic/channels/{channel}/searchLPListAudit")
    search_id, rows, total = str(uuid4()), [], None
    seen = set()
    pages = 0
    while total is None or len(rows) < total:
        pages += 1
        if pages > 300:
            raise ValueError("Channel plate list exceeds the page limit")
        response = await device._session.post(
            url, content=plate_search_request(search_id, len(rows), 500), auth=device._auth_method,
            headers={"Content-Type": "application/xml"}, timeout=30, follow_redirects=False,
        )
        if not rows and response.status_code in (403, 404, 405):
            unsupported = response.status_code in (404, 405)
            if not unsupported:
                with suppress(ET.ParseError):
                    root = ET.fromstring(response.content)
                    unsupported = any(n.tag.rsplit("}", 1)[-1] == "subStatusCode"
                                      and (n.text or "").casefold() == "notsupport" for n in root.iter())
            if unsupported:
                return None
        response.raise_for_status()
        page, current_total = await asyncio.to_thread(parse_plate_search, response.content)
        if total is not None and current_total != total:
            raise web.HTTPConflict(reason="Channel plate list changed. Refresh and try again.")
        total = current_total
        if not page and len(rows) < total:
            raise ValueError("Incomplete channel plate list")
        for row in page:
            plate = row["plate"].casefold()
            if plate in seen:
                raise ValueError("Duplicate channel plate list entry")
            seen.add(plate)
        rows.extend(page)
        if len(rows) > total:
            raise ValueError("Invalid channel plate list")
    return rows


async def export_recorder_plates(device, channel=None):
    """Download the selected XLS plate list without changing it."""
    if not device._auth_method:
        await device._detect_auth_method()
    path = f"Traffic/channels/{int(channel)}/licensePlateAuditData" if channel is not None else "Traffic/plateList"
    url = device.get_isapi_url(path)
    response = await device._session.get(url, auth=device._auth_method, timeout=30, follow_redirects=False)
    response.raise_for_status()
    if len(response.content) > 32 * 1024 * 1024:
        raise ValueError("Plate list too large")
    return response.content

async def update_recorder_plate(hass, device, plate, group, channel=None):
    """Import a single explicit change after checking the exported list again."""
    from .plate_list import plate_entries, read_plate_list, update_plate_list

    async def export():
        if channel is None:
            return await export_recorder_plates(device)
        return await export_recorder_plates(device, channel)

    original = await export()
    path = f"Traffic/channels/{int(channel)}/licensePlateAuditData" if channel is not None else "Traffic/plateList"
    url = device.get_isapi_url(path)
    existing = await hass.async_add_executor_job(plate_entries, original)
    if existing.get(plate.strip().casefold()) == group:
        return
    updated, rows = await hass.async_add_executor_job(update_plate_list, original, plate, group)
    expected = await hass.async_add_executor_job(plate_entries, updated)
    latest = await export()
    latest_rows = (await hass.async_add_executor_job(read_plate_list, latest))[3]
    if latest_rows != rows:
        raise web.HTTPConflict(reason="Recorder plate list changed. Refresh and try again.")
    try:
        response = await device._session.put(url, content=updated, auth=device._auth_method,
            headers={"Content-Type": "application/octet-stream"}, timeout=60, follow_redirects=False)
        response.raise_for_status()
        if response.content:
            root = ET.fromstring(response.content)
            status = next((n.text for n in root.iter() if n.tag.rsplit("}", 1)[-1] == "statusCode"), None)
            if status != "1":
                raise ValueError("Recorder rejected the plate list")
        verified = await export()
        entries = await hass.async_add_executor_job(plate_entries, verified)
        if entries != expected:
            raise ValueError("Recorder update could not be verified")
    except (httpx.HTTPError, ValueError, ET.ParseError):
        # A timeout or malformed readback can occur after the recorder accepted the PUT.
        # Never retry the write automatically when its outcome is unknown.
        raise web.HTTPBadGateway(reason="Recorder update could not be verified.") from None


async def search_text_by_channel(device, payload, similarity):
    """Recover a failed combined model request with bounded camera-specific tasks."""
    semaphore = asyncio.Semaphore(2)

    async def search(channel):
        async with semaphore:
            try:
                result = await text_search(device, {**payload, "channelList": [channel]}, similarity)
                return channel, normalize_search_rows(result, {channel}), None
            except (DeviceSearchError, httpx.HTTPError) as err:
                return channel, None, err

    try:
        async with asyncio.timeout(300):
            results = await asyncio.gather(*(search(channel) for channel in payload["channelList"]))
    except TimeoutError:
        raise DeviceSearchError("Camera-specific AcuSeek recovery exceeded five minutes.") from None
    if all(error is not None for _, _, error in results):
        raise results[0][2]
    combined = {"runStatus": "completed", "progress": 100, "matchResults": [],
                "totalMatches": 0, "failedChannels": []}
    for channel, result, error in results:
        if error is not None:
            message = str(error)[:300] if isinstance(error, DeviceSearchError) else "The recorder request failed."
            combined["failedChannels"].append({"channel": channel, "message": message})
            continue
        rows = result.get("matchResults") or []
        combined["totalMatches"] += max(len(rows), int(result.get("totalMatches") or 0))
        remaining = SEARCH_RESULT_LIMIT - len(combined["matchResults"])
        combined["matchResults"].extend(rows[:remaining])
        if result.get("resultsIncomplete"):
            combined["resultsIncomplete"] = True
    combined["resultLimit"] = SEARCH_RESULT_LIMIT
    combined["resultLimitReached"] = combined["totalMatches"] > SEARCH_RESULT_LIMIT
    return combined


async def text_search(device, payload, similarity=60):
    """Poll an AcuSeek task and release it after collecting its results."""
    async def release(task_id):
        with suppress(Exception):
            async with asyncio.timeout(10):
                await json_request(device, "ContentMgmt/DeleteAsynSearchByTextTask", {"taskID": task_id})

    try:
        task = await submit_search_task(
            lambda: json_request(device, "ContentMgmt/AsynSearchByTextTask", payload), release)
    except AcuSeekModelError as err:
        channels = payload.get("channelList") or []
        if channels:
            try:
                status = await seek_capabilities(device, channels[0], overview=True)
            except (httpx.HTTPError, ValueError, AttributeError):
                raise err from None
            engines = status.get("engines")
            modes = ", ".join(f"{e.get('mode') or 'unknown'} ({e.get('state') or 'unknown'})"
                              for e in engines) if engines else "unavailable"
            overview = status.get("engineOverview") or []
            assignment_hint = (" The recorder reports no channels linked to its open-search engine. "
                               "Check Event Center → Engine Settings → AcuSeek."
                               if any(e.get("mode") == "openSearch" and e.get("linkedChannels") == 0
                                      for e in overview) else "")
            raise AcuSeekModelError(
                f"{err} Recorder consent: {status.get('consent', 'unknown')}. "
                f"First selected camera engines: {modes}.{assignment_hint}"
            ) from None
        raise
    task_id = task.get("taskID")
    if not valid_search_task_id(task_id):
        raise DeviceSearchError("Recorder did not start the AcuSeek task.")
    try:
        async with asyncio.timeout(300):
            while True:
                result = await json_request(device, "ContentMgmt/SearchTextTaskStatus",
                    {"taskID": task_id, "searchResultPosition": 1, "maxResults": 100, "similarity": similarity})
                if result.get("runStatus") == "idleModeling":
                    raise DeviceSearchError("Recorder is building its search models. Try again when modeling finishes.")
                if str(result.get("runStatus", "")).lower() in ("failed", "error", "cancelled", "canceled"):
                    raise DeviceSearchError("Recorder stopped the AcuSeek task. Check the NVR's search status.")
                if result.get("runStatus") == "completed" or result.get("progress") == 100:
                    # Some recorders report completion before exposing the first result page.
                    # Fetch it once more at position 1 before declaring the search incomplete.
                    if not result.get("matchResults") and int(result.get("totalMatches", 0)) > 0:
                        first_page = await json_request(device, "ContentMgmt/SearchTextTaskStatus",
                            {"taskID": task_id, "searchResultPosition": 1,
                             "maxResults": 100, "similarity": similarity})
                        result["matchResults"] = first_page.get("matchResults") or []
                    if result.get("matchResults") is None:
                        result["matchResults"] = []
                    result["resultLimitReached"] = int(result.get("totalMatches", 0)) > SEARCH_RESULT_LIMIT
                    result["resultLimit"] = SEARCH_RESULT_LIMIT
                    target = min(int(result.get("totalMatches", 0)), SEARCH_RESULT_LIMIT)
                    matches = result["matchResults"]
                    if not isinstance(matches, list):
                        raise DeviceSearchError("Recorder returned an invalid AcuSeek result page.")
                    seen_pages = {json.dumps(matches, sort_keys=True, separators=(",", ":"))} if matches else set()
                    while len(matches) < target:
                        position = len(matches) + 1
                        if position == 1:
                            result["resultsIncomplete"] = True
                            break
                        page = await json_request(device, "ContentMgmt/SearchTextTaskStatus",
                            {"taskID": task_id, "searchResultPosition": position,
                             "maxResults": min(100, target - len(matches)), "similarity": similarity})
                        rows = page.get("matchResults") or []
                        if not isinstance(rows, list):
                            raise DeviceSearchError("Recorder returned an invalid AcuSeek result page.")
                        fingerprint = json.dumps(rows, sort_keys=True, separators=(",", ":"))
                        if not rows or fingerprint in seen_pages:
                            result["resultsIncomplete"] = True
                            break
                        seen_pages.add(fingerprint)
                        matches.extend(rows[:target - len(matches)])
                    return result
                await asyncio.sleep(2)
    except TimeoutError:
        raise DeviceSearchError("Recorder search did not finish within five minutes.") from None
    finally:
        await release(task_id)


async def setup_explorer(hass):
    """Register the panel once per Home Assistant instance."""
    if f"{DOMAIN}_explorer" in hass.data:
        return
    from homeassistant.setup import async_setup_component
    if not await async_setup_component(hass, "panel_custom", {}):
        raise RuntimeError("Custom panel support unavailable")
    ex = Explorer(hass)
    await ex.load()
    from homeassistant.const import EVENT_HOMEASSISTANT_STOP
    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, lambda _event: ex.search_jobs.close())
    from homeassistant.helpers.event import async_track_time_interval

    @callback
    def clean_snapshots(_now):
        ex.snapshots.cleanup()
        ex.clips.cleanup()

    async_track_time_interval(hass, clean_snapshots, timedelta(hours=1))
    from .access_events import AccessFrames
    ex.access_frames = AccessFrames(hass, ex)
    await ex.access_frames.setup()
    hass.data[f"{DOMAIN}_explorer"] = ex
    hass.http.register_view(ExplorerView(ex))
    hass.http.register_view(ExplorerPreviewView(ex))
    hass.http.register_view(ExplorerImageView(ex))
    hass.http.register_view(ExplorerSnapshotView(ex))
    hass.http.register_view(ExplorerClipView(ex))
    hass.http.register_view(ExplorerStreamView(ex))
    await hass.http.async_register_static_paths([
        StaticPathConfig("/hik-assistant-static", hass.config.path("custom_components", DOMAIN, "frontend"), False)
    ])
    from homeassistant.components import frontend
    integration = await async_get_integration(hass, DOMAIN)
    revision = quote(str(integration.version or "dev"), safe="")
    frontend.add_extra_js_url(hass, f"/hik-assistant-static/realtime.js?v={revision}")
    frontend.add_extra_js_url(hass, f"/hik-assistant-static/camera-card.js?v={revision}")
    await panel_custom.async_register_panel(hass, frontend_url_path="hik-assistant",
        webcomponent_name="hik-assistant-panel", module_url=f"/hik-assistant-static/panel.js?v={revision}",
        sidebar_title="Hik Assistant", sidebar_icon="mdi:cctv", require_admin=False)
