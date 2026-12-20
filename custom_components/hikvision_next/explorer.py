"""Authenticated CCTV explorer and device search adapters."""

import asyncio
from contextlib import suppress
from datetime import UTC, datetime, timedelta
import ipaddress
import logging
from time import monotonic
from urllib.parse import quote, urlsplit, urlunsplit
from uuid import uuid4
from xml.etree import ElementTree as ET

from aiohttp import web
from homeassistant.components import panel_custom
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.components.http.const import KEY_HASS_USER
from homeassistant.helpers.storage import Store

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
PERMISSIONS = {"live", "playback", "anpr", "acusearch", "acuseek", "mark"}
NAMESPACE = "http://www.isapi.org/ver20/XMLSchema"


def permitted(policy, user, channel, permission, address, entry=""):
    """Evaluate a channel permission using the request peer address."""
    if permission not in PERMISSIONS:
        return False
    rule = policy.get("users", {}).get(user.id)
    if rule is None:
        return user.is_admin
    try:
        peer = ipaddress.ip_address(address)
        local = any(peer in ipaddress.ip_network(n, strict=False) for n in policy.get("local_networks", []))
    except (ValueError, TypeError):
        local = False
    scopes = rule.get(f"{entry}:{channel}", {})
    return permission in scopes.get("local" if local else "remote", [])


def parse_time(value):
    """Require timezone-aware timestamps."""
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        raise ValueError("Timezone required")
    return moment.astimezone(UTC)


def recording_query(channel, start, end):
    """Build a bounded recording search."""
    root = ET.Element("CMSearchDescription", version="1.0", xmlns=NAMESPACE)
    ET.SubElement(root, "searchID").text = str(uuid4())
    ET.SubElement(ET.SubElement(root, "trackList"), "trackID").text = str(channel * 100 + 1)
    span = ET.SubElement(ET.SubElement(root, "timeSpanList"), "timeSpan")
    ET.SubElement(span, "startTime").text = start.isoformat().replace("+00:00", "Z")
    ET.SubElement(span, "endTime").text = end.isoformat().replace("+00:00", "Z")
    ET.SubElement(root, "maxResults").text = "100"
    ET.SubElement(root, "searchResultPostion").text = "0"
    ET.SubElement(ET.SubElement(root, "metadataList"), "metadataDescriptor").text = "recordType.meta.hikvision.com/CMR"
    return ET.tostring(root, encoding="unicode")


def xml_items(raw, tag):
    """Flatten matching XML items for review."""
    root = ET.fromstring(raw)
    return [{child.tag.rsplit("}", 1)[-1]: child.text or ""
             for child in item.iter() if len(child) == 0}
            for item in root.iter() if item.tag.rsplit("}", 1)[-1] == tag]


async def json_request(device, path, payload):
    """Send a JSON request without logging search terms."""
    if not device._auth_method:
        await device._detect_auth_method()
    response = await device._session.post(
        device.get_isapi_url(path + "?format=json"), auth=device._auth_method,
        json=payload, timeout=60,
    )
    response.raise_for_status()
    return response.json()


def safe_rtsp(device, uri):
    """Restrict the RTSP destination to the configured recorder."""
    parsed = urlsplit(uri)
    host = device.device_info.ip_address
    if ":" in host:
        host = f"[{host}]"
    port = device.rtsp_port_forced or device.protocols.rtsp_port
    user = quote(device.username, safe="")
    password = quote(device.password, safe="")
    return urlunsplit(("rtsp", f"{user}:{password}@{host}:{port}", parsed.path, parsed.query, ""))


class Explorer:
    """Persistent policies, review marks and bounded activity history."""

    def __init__(self, hass):
        self.hass = hass
        self.store = Store(hass, 1, f"{DOMAIN}.explorer")
        self.data = {}
        self.streams = set()
        self.active = {}
        self.images = {}

    async def load(self):
        self.data = await self.store.async_load() or {"policy": {}, "marks": {}, "audit": []}

    def save(self):
        self.store.async_delay_save(lambda: self.data, 1)

    def audit(self, user, action, entry, channel, detail=""):
        self.data["audit"].append({
            "time": datetime.now(UTC).isoformat(), "user": user.id,
            "name": user.name, "action": action, "entry": entry,
            "channel": channel, "detail": str(detail)[:256],
        })
        self.data["audit"] = self.data["audit"][-1000:]
        self.save()

    def prune(self):
        """Expire activity when a browser stops reporting."""
        for token, session in list(self.active.items()):
            if monotonic() - session["seen"] > 30 or monotonic() - session["started"] > 300:
                del self.active[token]
                self.audit(session["user"], "watch_end", session["entry"], session["channel"])

    def watch(self, user, entry, channel, kind):
        token = str(uuid4())
        self.active[token] = {"user": user, "entry": entry, "channel": channel,
                              "kind": kind, "seen": monotonic(), "started": monotonic()}
        self.audit(user, "watch_start", entry, channel, kind)
        return token

    def attach_images(self, value, user, entry, channel, permission):
        """Replace device image paths with short-lived, user-bound references."""
        now = monotonic()
        self.images = {k: v for k, v in self.images.items() if v["expires"] > now}
        def visit(node):
            if isinstance(node, list):
                for item in node:
                    visit(item)
            elif isinstance(node, dict):
                for key, item in list(node.items()):
                    if key == "filePath" and isinstance(item, str):
                        path = urlsplit(item).path
                        node.pop(key)
                        if path.startswith("/ISAPI/"):
                            token = str(uuid4())
                            self.images[token] = {"user": user.id, "entry": entry, "channel": channel,
                                "permission": permission, "path": path, "expires": now + 300}
                            node["previewToken"] = token
                    else:
                        visit(item)
        visit(value)

    async def play(self, source):
        from homeassistant.components import stream
        from homeassistant.components.camera import get_dynamic_camera_stream_settings
        from homeassistant.setup import async_setup_component
        if not await async_setup_component(self.hass, "stream", {}):
            raise ValueError("Stream integration unavailable")
        settings = await get_dynamic_camera_stream_settings(self.hass, "camera.hik_assistant")
        worker = stream.create_stream(self.hass, source, options={}, dynamic_stream_settings=settings)
        worker.add_provider("hls")
        await worker.start()
        self.streams.add(worker)

        async def stop():
            await worker.stop()
            self.streams.discard(worker)

        from homeassistant.helpers.event import async_call_later
        async_call_later(self.hass, 300, lambda _: self.hass.async_create_task(stop()))
        return worker.endpoint_url("hls")


class ExplorerView(HomeAssistantView):
    """Authenticated panel API."""

    url = "/api/hikvision_next/explorer"
    name = "api:hikvision_next:explorer"
    requires_auth = True

    def __init__(self, explorer):
        self.explorer = explorer

    async def post(self, request):
        user = request[KEY_HASS_USER]
        ex = self.explorer
        try:
            body = await request.json()
            action = body["action"]
            if action == "settings":
                if not user.is_admin:
                    raise web.HTTPForbidden()
                ex.prune()
                active = [{"user": s["user"].name, "entry": s["entry"], "channel": s["channel"],
                           "kind": s["kind"]} for s in ex.active.values()]
                cameras = []
                for entry in ex.hass.config_entries.async_entries(DOMAIN):
                    device = getattr(entry, "runtime_data", None)
                    for camera in getattr(device, "cameras", []):
                        cameras.append({"key": f"{entry.entry_id}:{camera.id}",
                                        "name": f"{entry.title} · {camera.name}"})
                return web.json_response({"policy": ex.data["policy"], "audit": ex.data["audit"],
                                          "active": active, "cameras": cameras})
            if action in ("heartbeat", "watch_end"):
                ex.prune()
                token = body["token"]
                session = ex.active.get(token)
                if not session or session["user"].id != user.id:
                    raise web.HTTPForbidden()
                if action == "watch_end":
                    del ex.active[token]
                    ex.audit(user, "watch_end", session["entry"], session["channel"])
                else:
                    permission = "live" if session["kind"] == "live" else "playback"
                    if not permitted(ex.data["policy"], user, session["channel"], permission,
                                     request.remote, session["entry"]):
                        raise web.HTTPForbidden()
                    session["seen"] = monotonic()
                return web.json_response({"ok": True})
            if action == "save_policy":
                if not user.is_admin:
                    raise web.HTTPForbidden()
                policy = body["policy"]
                if not isinstance(policy, dict) or not isinstance(policy.get("users", {}), dict):
                    raise ValueError("Invalid policy")
                for network in policy.get("local_networks", []):
                    ipaddress.ip_network(network, strict=False)
                for channels in policy.get("users", {}).values():
                    for scopes in channels.values():
                        for scope in ("local", "remote"):
                            if not set(scopes.get(scope, [])).issubset(PERMISSIONS):
                                raise ValueError("Invalid permission")
                ex.data["policy"] = policy
                ex.audit(user, action, "", 0)
                return web.json_response({"ok": True})
            if action == "devices":
                devices = []
                for entry in ex.hass.config_entries.async_entries(DOMAIN):
                    device = getattr(entry, "runtime_data", None)
                    if not device or not hasattr(device, "cameras"):
                        continue
                    cameras = [{"id": c.id, "name": c.name} for c in device.cameras
                               if any(permitted(ex.data["policy"], user, c.id, p, request.remote, entry.entry_id)
                                      for p in PERMISSIONS)]
                    if cameras:
                        devices.append({"id": entry.entry_id, "name": entry.title, "cameras": cameras})
                return web.json_response({"devices": devices, "user_id": user.id})
            entry = ex.hass.config_entries.async_get_entry(body["entry"])
            if not entry or entry.domain != DOMAIN or not hasattr(entry, "runtime_data"):
                raise ValueError("Device unavailable")
            device = entry.runtime_data
            channel = int(body["channel"])
            camera = device.get_camera_by_id(channel)
            if not camera:
                raise ValueError("Unknown channel")
            permission = {"seek": "acuseek", "search": "acusearch", "plates": "anpr",
                          "mark": "mark", "marks": "anpr", "recordings": "playback",
                          "play": "playback", "live": "live"}.get(action)
            if not permitted(ex.data["policy"], user, channel, permission, request.remote, entry.entry_id):
                raise web.HTTPForbidden()
            key = f"{entry.entry_id}:{channel}"
            if action == "marks":
                return web.json_response({"marks": ex.data["marks"].get(key, {})})
            if action == "mark":
                plate = str(body["plate"]).strip()[:32]
                label = str(body["label"]).strip()[:64]
                if not plate:
                    raise ValueError("Plate required")
                marks = ex.data["marks"].setdefault(key, {})
                if label:
                    marks[plate] = label
                else:
                    marks.pop(plate, None)
                ex.audit(user, action, entry.entry_id, channel, plate)
                ex.hass.bus.async_fire(f"{DOMAIN}_plate_mark", {
                    "entry_id": entry.entry_id, "channel": channel,
                })
                return web.json_response({"ok": True})
            if action == "live":
                if not camera.streams:
                    raise ValueError("No stream")
                source = await device.async_stream_source(camera.streams[0])
                url = await ex.play(source)
                ex.audit(user, action, entry.entry_id, channel)
                return web.json_response({"url": url, "token": ex.watch(user, entry.entry_id, channel, "live")})
            start, end = parse_time(body["start"]), parse_time(body["end"])
            if end <= start or end - start > timedelta(days=1):
                raise ValueError("Choose a time range of up to 24 hours")
            ex.audit(user, action, entry.entry_id, channel,
                     str(body.get("text", body.get("imageUUID", ""))) if action in ("seek", "search") else start.isoformat())
            if action in ("recordings", "play"):
                raw = await device.request("POST", "ContentMgmt/search", present="xml",
                                           data=recording_query(channel, start, end))
                result = xml_items(raw, "searchMatchItem")
                if action == "play":
                    uri = next((item["playbackURI"] for item in result if item.get("playbackURI")), None)
                    if not uri:
                        raise ValueError("No recording found")
                    url = await ex.play(safe_rtsp(device, uri))
                    return web.json_response({"url": url, "token": ex.watch(user, entry.entry_id, channel, "playback")})
                for item in result:
                    item.pop("playbackURI", None)
            elif action == "plates":
                root = ET.Element("AfterTime", version="2.0", xmlns=NAMESPACE)
                ET.SubElement(root, "picTime").text = start.isoformat().replace("+00:00", "Z")
                raw = await device.request("POST", f"Traffic/channels/{channel}/vehicleDetect/plates",
                                           present="xml", data=ET.tostring(root, encoding="unicode"))
                result = xml_items(raw, "Plate")
                plate_filter = str(body.get("plate", "")).strip().casefold()[:32]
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
                result = [item for item in result if in_range(item)]
                for item in result:
                    item.pop("picURL", None)
            elif action == "seek":
                detail = str(body.get("text", ""))[:128]
                if not detail:
                    raise ValueError("Search text required")
                payload = {"channelList": [channel], "startTime": start.isoformat(),
                           "endTime": end.isoformat(), "text": detail, "language": "English",
                           "type": [body.get("type", "all")], "similarity": 60}
                result = await text_search(device, payload)
            elif action == "search":
                # Picture search varies by firmware. Preserve the selected image identifier.
                detail = str(body["imageUUID"])[:128]
                if not detail:
                    raise ValueError("Image UUID required")
                result = await json_request(device, "SDT/Management/Task/Picture/sync",
                    {"imageUUID": detail, "channelList": [channel],
                     "startTime": start.isoformat(), "endTime": end.isoformat()})
            else:
                raise ValueError("Unknown action")
            if action in ("seek", "search"):
                ex.attach_images(result, user, entry.entry_id, channel, permission)
            return web.json_response({"result": result})
        except web.HTTPException:
            raise
        except (ValueError, KeyError, TypeError, ET.ParseError, AttributeError):
            return web.json_response({"error": "Invalid request or no matching recording"}, status=400)
        except Exception as err:
            _LOGGER.warning("CCTV explorer request failed (%s)", type(err).__name__)
            return web.json_response({"error": "Device request failed or unsupported"}, status=502)


class ExplorerImageView(HomeAssistantView):
    """Serve only images referenced by an authorized search result."""

    url = "/api/hikvision_next/explorer/image/{token}"
    name = "api:hikvision_next:explorer:image"
    requires_auth = True

    def __init__(self, explorer):
        self.explorer = explorer

    async def get(self, request, token):
        ex = self.explorer
        user = request[KEY_HASS_USER]
        ref = ex.images.get(token)
        if not ref or ref["expires"] < monotonic() or ref["user"] != user.id:
            raise web.HTTPNotFound()
        if not permitted(ex.data["policy"], user, ref["channel"], ref["permission"], request.remote, ref["entry"]):
            raise web.HTTPForbidden()
        entry = ex.hass.config_entries.async_get_entry(ref["entry"])
        if not entry or not hasattr(entry, "runtime_data"):
            raise web.HTTPNotFound()
        device = entry.runtime_data
        if not device._auth_method:
            await device._detect_auth_method()
        try:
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
            raise
        except Exception:
            raise web.HTTPBadGateway() from None


async def text_search(device, payload):
    """Poll an AcuSeek task and release it after collecting the first page."""
    task = await json_request(device, "ContentMgmt/AsynSearchByTextTask", payload)
    task_id = task["taskID"]
    try:
        for _ in range(60):
            result = await json_request(device, "ContentMgmt/SearchTextTaskStatus",
                {"taskID": task_id, "searchResultPosition": 1, "maxResults": 100, "similarity": 60})
            if result.get("runStatus") in ("completed", "idleModeling") or result.get("progress") == 100:
                return result
            await asyncio.sleep(1)
        return result
    finally:
        with suppress(Exception):
            await json_request(device, "ContentMgmt/DeleteAsynSearchByTextTask", {"taskID": task_id})


async def setup_explorer(hass):
    """Register the panel once per Home Assistant instance."""
    if f"{DOMAIN}_explorer" in hass.data:
        return
    from homeassistant.setup import async_setup_component
    if not await async_setup_component(hass, "panel_custom", {}):
        raise RuntimeError("Custom panel support unavailable")
    ex = Explorer(hass)
    await ex.load()
    hass.data[f"{DOMAIN}_explorer"] = ex
    hass.http.register_view(ExplorerView(ex))
    hass.http.register_view(ExplorerImageView(ex))
    await hass.http.async_register_static_paths([
        StaticPathConfig("/hik-assistant-static", hass.config.path("custom_components", DOMAIN, "frontend"), False)
    ])
    await panel_custom.async_register_panel(hass, frontend_url_path="hik-assistant",
        webcomponent_name="hik-assistant-panel", module_url="/hik-assistant-static/panel.js",
        sidebar_title="Hik Assistant", sidebar_icon="mdi:cctv", require_admin=False)
