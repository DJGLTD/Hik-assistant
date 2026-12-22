"""Check the administrator's live viewer monitor."""

from types import SimpleNamespace
from unittest.mock import Mock

from aiohttp import web
import pytest

from custom_components.hik_assistant import explorer


def test_active_viewers_includes_camera_and_position():
    monitor = explorer.Explorer.__new__(explorer.Explorer)
    monitor.prune = Mock()
    camera = SimpleNamespace(name="North entrance")
    device = SimpleNamespace(get_camera_by_id=lambda _: camera)
    monitor.hass = SimpleNamespace(config_entries=SimpleNamespace(
        async_get_entry=lambda _: SimpleNamespace(runtime_data=device)))
    monitor.active = {"token": {"user": SimpleNamespace(name="Alex"), "entry": "nvr", "channel": 2,
        "kind": "playback", "purpose": "Review", "started_at": "2026-12-21T12:00:00Z",
        "position": "2026-12-21T11:00:00Z", "playing_since": None, "played_seconds": 12}}
    viewer, = monitor.active_viewers()
    monitor.prune.assert_called_once()
    assert viewer["camera_name"] == "North entrance" and viewer["user"] == "Alex"
    assert viewer["position"] == "2026-12-21T11:00:00Z" and not viewer["playing"]
    assert "12s viewed" in viewer["viewing"]


async def test_active_viewers_requires_admin():
    monitor = SimpleNamespace(active_viewers=Mock(return_value=[]), active_searches=Mock(return_value=[]))
    view = explorer.ExplorerView(monitor)

    class Request(dict):
        async def json(self):
            return {"action": "active_viewers"}

    with pytest.raises(web.HTTPForbidden):
        await view.post(Request({explorer.KEY_HASS_USER: SimpleNamespace(is_admin=False)}))
    monitor.active_viewers.assert_not_called()
    response = await view.post(Request({explorer.KEY_HASS_USER: SimpleNamespace(is_admin=True)}))
    assert response.status == 200


def test_monitor_excludes_finished_searches():
    monitor = explorer.Explorer.__new__(explorer.Explorer)
    device = SimpleNamespace(get_camera_by_id=lambda _: SimpleNamespace(name="Gate"))
    monitor.hass = SimpleNamespace(config_entries=SimpleNamespace(
        async_get_entry=lambda _: SimpleNamespace(runtime_data=device)))
    job = {"user": SimpleNamespace(name="Alex"), "entry": "nvr", "channels": [1],
           "permission": "acuseek", "detail": "Person · onsite", "started_at": "now"}
    monitor.search_jobs = SimpleNamespace(jobs={
        "running": {**job, "task": SimpleNamespace(done=lambda: False)},
        "finished": {**job, "task": SimpleNamespace(done=lambda: True)},
    })
    monitor.foreground_searches = {"request": {**job, "permission": "anpr"}}
    search, foreground = monitor.active_searches()
    assert search["user"] == "Alex" and search["camera_names"] == ["Gate"]
    assert search["detail"] == "Person · onsite"
    assert foreground["permission"] == "anpr"
