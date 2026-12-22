"""Isolated synthetic Home Assistant fixture. Never install in production."""
from pathlib import Path
from datetime import datetime, timedelta, timezone
from aiohttp import web
from homeassistant.components import panel_custom, frontend
from homeassistant.components.http import HomeAssistantView, StaticPathConfig

DEVICES = [{"id": "recorder", "name": "Test recorder", "cameras": [
    {"id": n, "name": name, "permissions": ["live", "playback", "ptz", "anpr", "mark", "plate_list", "acuseek", "acusearch"]}
    for n, name in enumerate(["North entrance", "Courtyard", "Loading bay", "East gate"], 1)
]}]

class Identity(HomeAssistantView):
    url = "/api/hik_ui_fixture/identity"
    name = "api:hik_ui_fixture:identity"
    requires_auth = False

    async def get(self, request):
        return self.json({"fixture": "hik-assist-ui-v1"})

class Explorer(HomeAssistantView):
    url = "/api/hik_assistant/explorer"
    name = "api:hik_ui_fixture:explorer"

    async def post(self, request):
        body = await request.json()
        action = body.get("action")
        if action == "native_live":
            return self.json({"error": "Synthetic HLS fixture"}, status_code=400)
        now = datetime.now(timezone.utc)
        today = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        results = {
            "devices": {"devices": DEVICES, "user_id": "test"},
            "clip_watch": {"token": "synthetic-clip-watch"},
            "events": {"result": [{"time": today, "type": "peopleDetection"}]},
            "viewer_events": {"result": [
                {"time": (now - timedelta(minutes=minutes)).isoformat(), "type": kind, "source": source}
                for minutes, kind, source in [(5, "Access granted", "AK Access Control"),
                    (12, "Intrusion", "Hikvision"), (20, "Person detected", "Hikvision"),
                    (27, "Vehicle detected", "Hikvision")]
            ]},
            "access_events": {"result": []},
            "access_revision": {"signature": "test"},
            "recordings": {"result": [{"startTime": today, "endTime": now.isoformat()}]},
            "live": {"url": "/api/hik_assistant/stream/live.m3u8", "token": "synthetic-live", "audio": False, "quality": "sub"},
            "play": {"url": "/api/hik_assistant/stream/play.m3u8", "token": "synthetic-play", "playbackStart": today},
            "ptz_status": {"supported": True, "presets": []},
            "settings": {"policy": {}, "active": [], "cameras": []},
            "active_viewers": {"active": [], "searches": []},
        }
        return self.json(results.get(action, {"ok": True, "result": []}))

class Preview(HomeAssistantView):
    url = "/api/hik_assistant/explorer/preview/{entry}/{channel}"
    name = "api:hik_ui_fixture:preview"

    async def get(self, request, entry, channel):
        return web.FileResponse(Path(request.app["hass"].config.path("media", "scene.jpg")),
                                headers={"X-Preview-Time": "2026-01-01T12:00:00Z"})

class Stream(HomeAssistantView):
    url = "/api/hik_assistant/stream/{name}"
    name = "api:hik_ui_fixture:stream"

    async def get(self, request, name):
        if Path(name).name != name or not name.endswith((".m3u8", ".ts", ".mp4")):
            raise web.HTTPNotFound()
        return web.FileResponse(request.app["hass"].config.path("media", name))

async def async_setup(hass, config):
    """Register the real panel against synthetic endpoints."""
    hass.http.register_view(Identity())
    hass.http.register_view(Explorer())
    hass.http.register_view(Preview())
    hass.http.register_view(Stream())
    await hass.http.async_register_static_paths([StaticPathConfig("/hik-assistant-static", hass.config.path("frontend"), False)])
    frontend.add_extra_js_url(hass, "/hik-assistant-static/camera-card.js")
    await panel_custom.async_register_panel(hass, frontend_url_path="hik-assistant",
        webcomponent_name="hik-assistant-panel", module_url="/hik-assistant-static/panel.js",
        sidebar_title="Hik Assistant", sidebar_icon="mdi:cctv", require_admin=False)
    return True
