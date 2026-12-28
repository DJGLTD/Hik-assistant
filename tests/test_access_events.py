"""Tests for the optional AK Access Control bridge."""

from types import SimpleNamespace
from datetime import UTC, datetime, timedelta
import asyncio
from contextlib import suppress
import json
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.hik_assistant.access_events import (
    AccessFrames, access_event_types, access_signature, history_events, linked_events, normalize_event,
)


async def test_ak_live_hint_refreshes_paired_history_without_waiting_for_poll(hass, monkeypatch):
    now = datetime.now(UTC).timestamp()
    events = [raw(_key="old", _t=now - 10)]
    hass.data["akuvox_ac"] = {"access_history": SimpleNamespace(snapshot=lambda: events)}
    camera = SimpleNamespace(name="Gate camera")
    entry = SimpleNamespace(entry_id="nvr", domain="hik_assistant", runtime_data=SimpleNamespace(
        get_camera_by_id=lambda channel: camera))
    monkeypatch.setattr(hass.config_entries, "async_get_entry", lambda _: entry)
    links = [{"device": "door", "entry": "nvr", "channel": 2}]
    frames = AccessFrames(hass, SimpleNamespace(data={"access_links": links}))
    await frames.setup()
    received = []
    from custom_components.hik_assistant.const import HIKVISION_EVENT
    unsubscribe = hass.bus.async_listen(HIKVISION_EVENT, lambda event: received.append(event.data))
    try:
        hass.bus.async_fire("akuvox_inbound_call", {"entry_id": "unpaired"})
        await asyncio.sleep(0.05)
        assert frames.hint_task is None
        events.append(raw(_key="new", _t=now))
        hass.bus.async_fire("akuvox_non_key_access_granted", {"entry_id": "door", "PIN": "secret"})
        await asyncio.sleep(0.05)
        assert len(received) == 1
        assert received[0]["access_event_id"] == normalize_event(events[1])["id"]
        assert "PIN" not in received[0]
        frames.notify_new_access_events(links, now)
        assert len(received) == 1
    finally:
        unsubscribe()
        frames.stop()
        if frames.hint_task:
            with suppress(asyncio.CancelledError):
                await frames.hint_task


def raw(**changes):
    return {"_key": "door:123", "_device_id": "door", "_device": "Gate",
            "_category": "access", "_t": 1700000000, "Type": "Card",
            "CardNo": "secret", "PIN": "1234", **changes}


def test_only_new_paired_events_are_forwarded_for_notifications(monkeypatch):
    """Pairing and restarts must not notify about retained access history."""
    monkeypatch.setattr("custom_components.hik_assistant.access_events.Store", lambda *args: None)
    events = [raw(_key="old", _t=1000)]
    camera = SimpleNamespace(name="Gate camera")
    entry = SimpleNamespace(domain="hik_assistant", runtime_data=SimpleNamespace(
        get_camera_by_id=lambda channel: camera if channel == 2 else None))
    hass = SimpleNamespace(data={"akuvox_ac": {"access_history": SimpleNamespace(snapshot=lambda: events)}},
        config_entries=SimpleNamespace(async_get_entry=lambda _: entry),
        bus=SimpleNamespace(async_fire=Mock()))
    frames = AccessFrames(hass, SimpleNamespace())
    links = [{"device": "door", "entry": "nvr", "channel": 2, "category": "access", "type": "Card"}]
    frames.notify_new_access_events(links, 1001)
    hass.bus.async_fire.assert_not_called()
    events.extend([raw(_key="new", _t=1002), raw(_key="other", _device_id="other", _t=1002)])
    frames.notify_new_access_events(links, 1003)
    frames.notify_new_access_events(links, 1004)
    hass.bus.async_fire.assert_called_once()
    payload = hass.bus.async_fire.call_args.args[1]
    assert payload["event_id"] == "access" and payload["event_label"] == "Card"
    assert payload["channel_id"] == 2 and payload["camera_name"] == "Gate camera"
    assert payload["access_event_id"] == normalize_event(events[1])["id"]
    assert "CardNo" not in payload and "PIN" not in payload
    frames.notify_new_access_events([], 1005)
    events.append(raw(_key="before-repair", _t=1005))
    frames.notify_new_access_events(links, 1006)
    hass.bus.async_fire.assert_called_once()


def test_event_types_are_grouped_by_device_and_category():
    events = [normalize_event(raw()), normalize_event(raw(_key="second")),
              normalize_event(raw(_key="third", _device_id="intercom", _category="call", Type="Ring"))]
    assert access_event_types(events) == [
        {"device": "door", "category": "access", "type": "Card"},
        {"device": "intercom", "category": "call", "type": "Ring"},
    ]


def test_normalization_omits_credentials_and_rejects_bad_timestamps():
    event = normalize_event(raw())
    assert event["device"] == "door"
    assert event["time"] == "2023-11-14T22:13:20+00:00"
    assert "secret" not in str(event) and "1234" not in str(event)
    assert normalize_event(raw(_t=float("nan"))) is None
    assert normalize_event(raw(_device_id=None)) is None
    assert normalize_event(raw())["id"] == event["id"]
    assert normalize_event(raw(Type=None, Event="Gate opened", Result="Granted"))["type"] == "Gate opened"


def test_actor_uses_display_names_and_refreshes_existing_events():
    original = normalize_event(raw())
    named = normalize_event(raw(LinkedUserName=" Alex  Example ", UserName="Other"))
    assert named["actor"] == "Alex Example"
    assert named["id"] == original["id"]
    assert access_signature([original]) != access_signature([named])
    assert normalize_event(raw(HomeAssistantUserName="Sam"))["actor"] == "Sam"
    assert normalize_event(raw(Name="Jo Smith"))["actor"] == "Jo Smith"
    assert "actor" not in normalize_event(raw(Name="Caller", _category="call"))
    for value in ("1234", "secret", "Unknown", "PIN 1234", "sip:test@example", {}, "ABCD"):
        assert "actor" not in normalize_event(raw(UserName=value, Credential="ABCD", UserID="Sam"))


def test_history_is_optional_and_filtered():
    hass = SimpleNamespace(data={})
    assert history_events(hass) == []
    history = SimpleNamespace(snapshot=lambda: [raw(), raw(_key="other", _t=1700000100)])
    hass.data["akuvox_ac"] = {"access_history": history}
    assert len(history_events(hass, 1700000050, 1700000200)) == 1


def test_history_requests_only_recent_ak_rows_when_supported():
    snapshot = Mock(return_value=[raw(_t=1700000100)])
    hass = SimpleNamespace(data={"akuvox_ac": {"access_history": SimpleNamespace(snapshot=snapshot)}})
    assert len(history_events(hass, 1700000050, 1700000200)) == 1
    snapshot.assert_called_once_with(min_timestamp=1700000050)


def test_unpaired_notifications_do_not_read_ak_history(monkeypatch):
    monkeypatch.setattr("custom_components.hik_assistant.access_events.Store", lambda *args: None)
    frames = AccessFrames(SimpleNamespace(), None)
    frames.notification_links = {("old",)}
    frames.notification_seen = {"old": 1000}
    frames.history = Mock(side_effect=AssertionError("Unexpected history read"))
    frames.notify_new_access_events([], 1001)
    assert not frames.notification_links and not frames.notification_seen
    frames.history.assert_not_called()


def test_linked_history_skips_unpaired_cameras_and_shares_snapshot(monkeypatch):
    monkeypatch.setattr("custom_components.hik_assistant.access_events.Store", lambda *args: None)
    frames = AccessFrames(SimpleNamespace(), None)
    frames.history = Mock(return_value=[normalize_event(raw()), normalize_event(raw(_key="later", _t=1700000100))])
    links = [{"device": "door", "entry": "nvr", "channel": 2}]
    assert frames.linked_history(links, "nvr", 1) == []
    frames.history.assert_not_called()
    assert len(frames.linked_history(links, "nvr", 2, 1700000050, 1700000200)) == 1
    assert len(frames.linked_history(links, "nvr", 2)) == 2
    frames.history.assert_called_once()


def test_links_require_matching_device_camera_category_and_type():
    events = [normalize_event(raw())]
    link = {"device": "door", "entry": "nvr", "channel": 2, "category": "access", "type": "Card"}
    assert linked_events(events, [link], "nvr", 2) == events
    for changes in ({"device": "other"}, {"category": "call"}, {"type": "PIN"}):
        assert linked_events(events, [{**link, **changes}], "nvr", 2) == []
    assert linked_events(events, [link], "nvr", 1) == []
    assert linked_events(events, [link], "other", 2) == []
    assert linked_events(events, [{**link, "type": "all", "category": "all"}], "nvr", 2) == events


def test_access_outcomes_distinguish_results_and_call_directions():
    granted = normalize_event(raw(Result="Access granted"))
    denied = normalize_event(raw(_key="denied", Result="Access denied"))
    missed = normalize_event(raw(_key="call", _category="call", Type="Call", CallType="Missed"))
    unknown = normalize_event(raw(_key="unknown", Result="unrecognized"))
    assert [e["outcome"] for e in (granted, denied, missed, unknown)] == ["granted", "denied", "missed", "unknown"]
    link = {"device": "door", "entry": "nvr", "channel": 2, "type": "Card"}
    assert linked_events([granted, denied], [{**link, "outcome": "granted"}], "nvr", 2) == [granted]
    assert linked_events([granted, denied], [link], "nvr", 2) == [granted, denied]
    assert linked_events([missed], [{**link, "type": "Call", "outcome": "missed"}], "nvr", 2) == [missed]
    assert "secret" not in str(granted)


def test_access_signature_ignores_order_and_duplicates():
    first = normalize_event(raw())
    second = normalize_event(raw(_key="second"))
    assert access_signature([first, second]) == access_signature([second, first, first])
    assert access_signature([first]) != access_signature([first, second])


def test_archive_retains_only_paired_events_and_respects_retention(hass, monkeypatch):
    frames = AccessFrames(hass, SimpleNamespace())
    monkeypatch.setattr(frames.event_store, "async_delay_save", Mock())
    event = normalize_event(raw())
    unrelated = normalize_event(raw(_key="other", _device_id="other"))
    link = {"device": "door", "entry": "nvr", "channel": 2, "type": "Card"}
    frames._archive([event, unrelated], [link], 1700000010)
    assert frames.history() == [event]
    assert linked_events(frames.history(), [], "nvr", 2) == []
    assert linked_events(frames.history(), [link], "nvr", 2) == [event]
    frames.event_store.async_delay_save.assert_called_once()
    frames._archive([], [], 1700000010 + 31 * 86400)
    assert frames.history() == []


async def test_archive_restored_without_ak(hass, monkeypatch):
    event = normalize_event(raw())
    frames = AccessFrames(hass, SimpleNamespace(data={"access_links": []}))
    monkeypatch.setattr(frames.store, "async_load", AsyncMock(return_value={}))
    monkeypatch.setattr(frames.event_store, "async_load", AsyncMock(return_value={event["id"]: event}))
    monkeypatch.setattr("custom_components.hik_assistant.access_events.async_track_time_interval",
                        lambda *args: lambda: None)
    await frames.setup()
    assert frames.history(1699999999, 1700000001) == [event]
    assert frames.history(1700000001) == []


async def test_cached_frame_is_reused_without_recorder_access(hass):
    frames = AccessFrames(hass, SimpleNamespace())
    event = normalize_event(raw())
    entry = SimpleNamespace(entry_id="nvr", runtime_data=None)
    frames.frames[frames.key(event["id"], "nvr", 2)] = {"image": "an-image"}
    assert await frames.frame(event, entry, 2) == "an-image"


async def test_capture_requires_a_recording_at_the_event_time(hass):
    frames = AccessFrames(hass, SimpleNamespace())
    device = SimpleNamespace(get_camera_by_id=lambda channel: True, request=AsyncMock(return_value="<root/>"))
    entry = SimpleNamespace(entry_id="nvr", runtime_data=device)
    with pytest.raises(ValueError, match="No recording"):
        await frames.frame(normalize_event(raw()), entry, 2)
    assert not frames.frames


async def test_linked_event_captures_and_caches_recorded_frame(hass, monkeypatch):
    from custom_components.hik_assistant import event_frames, explorer

    event = normalize_event(raw())
    recording = """<root><searchMatchItem>
      <startTime>2023-11-14T22:00:00Z</startTime>
      <endTime>2023-11-14T23:00:00Z</endTime>
      <playbackURI>rtsp://recorder/Streaming/tracks/201</playbackURI>
    </searchMatchItem></root>"""
    device = SimpleNamespace(get_camera_by_id=lambda channel: channel == 2,
                             request=AsyncMock(return_value=recording))
    entry = SimpleNamespace(entry_id="nvr", runtime_data=device)
    monkeypatch.setattr(explorer, "safe_rtsp", lambda *args: "recorded-source")
    capture = AsyncMock(return_value=b"jpeg")
    monkeypatch.setattr(event_frames, "extract_frame", capture)
    frames = AccessFrames(hass, SimpleNamespace())
    image = await frames.frame(event, entry, 2)
    assert image == "anBlZw=="
    assert await frames.frame(event, entry, 2) == image
    capture.assert_awaited_once_with(hass, device, "recorded-source", 2)


async def test_simultaneous_requests_share_one_capture(hass, monkeypatch):
    frames = AccessFrames(hass, SimpleNamespace())
    capture = AsyncMock(return_value="image")
    monkeypatch.setattr(frames, "_capture", capture)
    event = normalize_event(raw())
    entry = SimpleNamespace(entry_id="nvr")
    assert await asyncio.gather(frames.frame(event, entry, 2), frames.frame(event, entry, 2)) == ["image", "image"]
    capture.assert_awaited_once()


async def test_background_batch_continues_after_failure(hass, monkeypatch):
    now = datetime.now(UTC)
    events = [raw(_key=f"event:{i}", _t=(now - timedelta(seconds=20 + i)).timestamp()) for i in range(10)]
    hass.data["akuvox_ac"] = {"access_history": SimpleNamespace(snapshot=lambda: events)}
    entry = SimpleNamespace(entry_id="nvr", domain="hik_assistant")
    monkeypatch.setattr(hass.config_entries, "async_get_entry", lambda key: entry)
    link = {"device": "door", "entry": "nvr", "channel": 2}
    frames = AccessFrames(hass, SimpleNamespace(data={"access_links": [link]}))
    calls = []

    async def capture(event, entry, channel):
        calls.append(event["id"])
        if len(calls) == 1:
            raise ValueError("Recording unavailable")
        frames.frames[frames.key(event["id"], entry.entry_id, channel)] = {"image": "jpeg"}

    monkeypatch.setattr(frames, "frame", capture)
    await frames.tick(now)
    assert len(calls) == 8
    await frames.tick(now + timedelta(seconds=5))
    assert len(calls) == 10
    assert len(set(calls)) == 10


async def test_notifications_continue_while_recorded_frames_are_slow(hass, monkeypatch):
    now = datetime.now(UTC)
    events = [raw(_key="old", _t=(now - timedelta(seconds=20)).timestamp())]
    hass.data["akuvox_ac"] = {"access_history": SimpleNamespace(snapshot=lambda: events)}
    camera = SimpleNamespace(name="Gate camera")
    entry = SimpleNamespace(entry_id="nvr", domain="hik_assistant",
                            runtime_data=SimpleNamespace(get_camera_by_id=lambda _: camera))
    monkeypatch.setattr(hass.config_entries, "async_get_entry", lambda _: entry)
    fire = Mock()
    link = {"device": "door", "entry": "nvr", "channel": 2}
    frames = AccessFrames(hass, SimpleNamespace(data={"access_links": [link]}))
    frames.hass = SimpleNamespace(data=hass.data, config_entries=hass.config_entries,
                                  bus=SimpleNamespace(async_fire=fire))
    monkeypatch.setattr(frames.event_store, "async_delay_save", Mock())
    started, finish = asyncio.Event(), asyncio.Event()

    async def slow_frame(*args):
        started.set()
        await finish.wait()
        return "jpeg"

    monkeypatch.setattr(frames, "frame", slow_frame)
    batch = asyncio.create_task(frames.tick(now))
    try:
        await asyncio.wait_for(started.wait(), 2)
        events.append(raw(_key="new", _t=(now + timedelta(seconds=5)).timestamp()))
        await frames.tick(now + timedelta(seconds=5))
        fire.assert_called_once()
        assert fire.call_args.args[1]["access_event_id"] == normalize_event(events[1])["id"]
        assert not batch.done()
    finally:
        finish.set()
        await batch


async def test_background_backfills_historical_linked_events(hass, monkeypatch):
    now = datetime.now(UTC)
    event = raw(_t=(now - timedelta(hours=6)).timestamp())
    hass.data["akuvox_ac"] = {"access_history": SimpleNamespace(snapshot=lambda: [event])}
    entry = SimpleNamespace(entry_id="nvr", domain="hik_assistant")
    monkeypatch.setattr(hass.config_entries, "async_get_entry", lambda key: entry)
    link = {"device": "door", "entry": "nvr", "channel": 2}
    frames = AccessFrames(hass, SimpleNamespace(data={"access_links": [link]}))
    monkeypatch.setattr(frames.event_store, "async_delay_save", Mock())
    capture = AsyncMock(return_value="jpeg")
    monkeypatch.setattr(frames, "frame", capture)
    await frames.tick(now)
    capture.assert_awaited_once()
    assert capture.await_args.args[0]["id"] == normalize_event(event)["id"]


async def test_preview_pairing_does_not_save_link(hass, monkeypatch):
    from aiohttp import web
    from custom_components.hik_assistant import explorer

    event = raw()
    hass.data["akuvox_ac"] = {"access_history": SimpleNamespace(snapshot=lambda: [event])}
    config = SimpleNamespace(entry_id="nvr", domain="hik_assistant",
                             runtime_data=SimpleNamespace(get_camera_by_id=lambda channel: channel == 2))
    monkeypatch.setattr(hass.config_entries, "async_entries", lambda domain=None: [])
    monkeypatch.setattr(hass.config_entries, "async_get_entry", lambda key: config if key == "nvr" else None)
    ex = SimpleNamespace(hass=hass, data={"access_links": []}, audit=Mock(),
                         access_frames=SimpleNamespace(history=lambda: [normalize_event(event)],
                                                       frame=AsyncMock(return_value="anBlZw==")))
    link = {"device": "door", "entry": "nvr", "channel": 2}

    class Request(dict):
        async def json(self):
            return {"action": "test_access_link", "link": link}

    request = Request({explorer.KEY_HASS_USER: SimpleNamespace(is_admin=False)})
    view = explorer.ExplorerView(ex)
    with pytest.raises(web.HTTPForbidden):
        await view.post(request)
    request[explorer.KEY_HASS_USER] = SimpleNamespace(is_admin=True)
    response = await view.post(request)
    data = json.loads(response.text)
    assert data["event"]["device"] == "door" and data["image"] == "anBlZw=="
    assert ex.data["access_links"] == []
    ex.access_frames.frame.assert_awaited_once()


async def test_automatic_viewer_updates_require_matching_session(hass, monkeypatch):
    from aiohttp import web
    from custom_components.hik_assistant import explorer

    user = SimpleNamespace(id="admin", is_admin=True)
    device = SimpleNamespace(get_camera_by_id=lambda channel: True)
    config = SimpleNamespace(entry_id="nvr", domain="hik_assistant", runtime_data=device)
    monkeypatch.setattr(hass.config_entries, "async_get_entry", lambda key: config)
    monkeypatch.setattr(explorer, "indexed_events", AsyncMock(return_value=[]))
    ex = SimpleNamespace(hass=hass, data={"policy": {}, "access_links": []}, audit=Mock(),
                         cached_events=AsyncMock(return_value=[]), attach_images=Mock(), attach_recorded_previews=Mock(),
                         access_frames=AccessFrames(hass, None),
                         active={"token": {"user": user, "entry": "nvr", "channel": 2}})

    class Request(dict):
        remote = "127.0.0.1"
        markers = False

        async def json(self):
            return {"action": self.action, "entry": "nvr", "channel": 2, "token": self.token,
                    "markersOnly": self.markers}

    request = Request({explorer.KEY_HASS_USER: user})
    request.action, request.token = "access_revision", "wrong"
    view = explorer.ExplorerView(ex)
    with pytest.raises(web.HTTPForbidden):
        await view.post(request)
    request.token = "token"
    response = await view.post(request)
    assert json.loads(response.text)["signature"] == access_signature([])
    request.action = "viewer_events"
    response = await view.post(request)
    assert json.loads(response.text)["result"] == []
    ex.audit.assert_not_called()
    ex.attach_images.reset_mock()
    ex.attach_recorded_previews.reset_mock()
    ex.cached_events.return_value = [{"time": "2026-01-01T12:00:00Z", "type": "peopleDetection",
                                      "image": {"filePath": "/private"}}]
    request.markers = True
    response = await view.post(request)
    assert json.loads(response.text)["result"] == [{"time": "2026-01-01T12:00:00Z", "type": "peopleDetection"}]
    ex.attach_images.assert_not_called()
    ex.attach_recorded_previews.assert_not_called()
