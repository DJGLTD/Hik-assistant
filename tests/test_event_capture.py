"""Background event screenshot capture and retention."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.hik_assistant.event_capture import setup_event_capture
from custom_components.hik_assistant.event_snapshots import EventSnapshots, snapshot_stamp
from custom_components.hik_assistant.recorded_previews import RecordedPreviews
from custom_components.hik_assistant import explorer as explorer_module
from homeassistant.components.http.const import KEY_HASS_USER
from aiohttp import web


def test_snapshot_index_scopes_normalized_timestamps():
    snapshots = EventSnapshots(Mock())
    stamp = "2026-01-01T12:00:00Z"
    token = snapshots.put(b"\xff\xd8jpeg", "rec", 1, stamp)
    snapshots.put(b"\xff\xd8other", "other", 1, stamp)
    snapshots.put(b"\xff\xd8other", "rec", 2, stamp)
    assert snapshots.event_index("rec", 1) == {snapshot_stamp(stamp): token}
    assert snapshot_stamp("2026-01-01T13:00:00+01:00") == snapshot_stamp(stamp)
    assert snapshot_stamp("2026-01-01T12:00:00") is None
    assert snapshot_stamp("invalid") is None


async def test_capture_deduplicates_and_unsubscribes_on_unload():
    snapshots = EventSnapshots(Mock())
    capture = AsyncMock(return_value=b"\xff\xd8jpeg")
    explorer = SimpleNamespace(snapshots=snapshots,
        recorded_previews=SimpleNamespace(frame=capture),
        snapshot=lambda image, entry, channel, stamp: snapshots.put(image, entry, channel, stamp))
    unsubscribe = Mock()
    hass = SimpleNamespace(bus=SimpleNamespace(async_listen=Mock(return_value=unsubscribe), async_fire=Mock()),
                           async_create_background_task=lambda coro, name: asyncio.create_task(coro))
    entry = SimpleNamespace(entry_id="rec", async_on_unload=Mock())
    device = SimpleNamespace(get_camera_by_id=lambda channel: object() if channel == 1 else None)
    setup_event_capture(hass, entry, device, explorer)
    receive = hass.bus.async_listen.call_args.args[1]
    stamp = datetime.now(UTC).isoformat()
    event = SimpleNamespace(data={"entry_id": "rec", "channel_id": 1, "time": stamp})
    receive(event)
    receive(event)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    capture.assert_awaited_once_with(entry, 1, snapshot_stamp(stamp), retry=False)
    assert snapshot_stamp(stamp) in snapshots.event_index("rec", 1)
    hass.bus.async_fire.assert_called_once_with("hik_assistant_event_image_ready", {"entry_id": "rec", "channel_id": 1})
    receive(event)
    stop = entry.async_on_unload.call_args.args[0]
    stop()
    unsubscribe.assert_called_once()
    receive(event)
    assert capture.await_count == 1


async def test_capture_ignores_unrelated_old_and_unscoped_events():
    explorer = SimpleNamespace(snapshots=EventSnapshots(Mock()),
        recorded_previews=SimpleNamespace(frame=AsyncMock()))
    create = Mock()
    hass = SimpleNamespace(bus=SimpleNamespace(async_listen=Mock(return_value=Mock())),
                           async_create_background_task=create)
    entry = SimpleNamespace(entry_id="rec", async_on_unload=Mock())
    setup_event_capture(hass, entry, SimpleNamespace(get_camera_by_id=lambda _: object()), explorer)
    receive = hass.bus.async_listen.call_args.args[1]
    now = datetime.now(UTC)
    base = {"entry_id": "rec", "channel_id": 1, "time": now.isoformat()}
    for changes in ({"entry_id": "other"}, {"time": (now - timedelta(minutes=5)).isoformat()},
                    {"channel_id": None}, {"snapshot": "already"}, {"event_id": "access"}):
        receive(SimpleNamespace(data={**base, **changes}))
    create.assert_not_called()


async def test_close_entry_cancels_shared_extraction_without_negative_cache(monkeypatch):
    started = asyncio.Event()
    async def wait_forever(*args):
        started.set()
        await asyncio.Future()
    monkeypatch.setattr("custom_components.hik_assistant.presence.recorded_event_image", wait_forever)
    previews = RecordedPreviews(None)
    entry = SimpleNamespace(entry_id="rec", runtime_data=object())
    task = asyncio.create_task(previews.frame(entry, 1, "time"))
    await started.wait()
    previews.close_entry("rec")
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not previews.pending and not previews.cache


async def test_retry_bypasses_only_failed_preview_cache(monkeypatch):
    capture = AsyncMock(side_effect=[None, b"\xff\xd8jpeg"])
    monkeypatch.setattr("custom_components.hik_assistant.presence.recorded_event_image", capture)
    previews = RecordedPreviews(None)
    entry = SimpleNamespace(entry_id="rec", runtime_data=object())
    with pytest.raises(ValueError):
        await previews.frame(entry, 1, "time")
    with pytest.raises(ValueError):
        await previews.frame(entry, 1, "time")
    assert await previews.frame(entry, 1, "time", retry=True) == b"\xff\xd8jpeg"
    assert await previews.frame(entry, 1, "time", retry=True) == b"\xff\xd8jpeg"
    assert capture.await_count == 2


async def test_retained_event_preview_enforces_playback_and_camera_scope(monkeypatch):
    monkeypatch.setattr(explorer_module, "Store", Mock())
    ex = explorer_module.Explorer(None)
    ex.data["policy"] = {}
    stamp = "2026-01-01T12:00:00Z"
    ex.snapshots.put(b"\xff\xd8jpeg", "rec", 1, stamp)
    user = SimpleNamespace(id="alice", is_admin=False)
    events = [{"time": stamp, "type": "motion"}]
    ex.attach_recorded_previews(events, user, "rec", 1, "playback")
    token = events[0]["image"]["previewToken"]
    assert events[0]["image"]["revision"] == ex.snapshots.event_index("rec", 1)[snapshot_stamp(stamp)]
    view = explorer_module.ExplorerImageView(ex)
    class Request(dict):
        headers = {}
        remote = "127.0.0.1"
    request = Request({KEY_HASS_USER: user})
    with pytest.raises(web.HTTPForbidden):
        await view.get(request, token)
    ex.data["policy"] = {"local_networks": ["127.0.0.0/8"], "users": {
        "alice": {"rec:1": {"local": ["playback"]}}}}
    response = await view.get(request, token)
    assert response.body == b"\xff\xd8jpeg"
    ex.images[token]["channel"] = 2
    ex.data["policy"]["users"]["alice"]["rec:2"] = {"local": ["playback"]}
    with pytest.raises(web.HTTPNotFound):
        await view.get(request, token)
