"""Tests for CCTV notification presence gating without sending real notifications."""

from types import SimpleNamespace
import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.hik_assistant.presence import (
    all_away, notification_cooldown_key, notification_event_frame, notification_identity, notification_permissions, notification_recorded_image, notification_services,
    recorded_event_image, setup_presence,
)


async def test_push_resolves_registered_users_and_remote_permissions():
    users = {
        "live": SimpleNamespace(id="live", is_admin=False, is_active=True),
        "local": SimpleNamespace(id="local", is_admin=False, is_active=True),
        "admin": SimpleNamespace(id="admin", is_admin=True, is_active=True),
    }
    registrations = {key: SimpleNamespace(data={"device_name": key, "user_id": key}) for key in users}
    hass = SimpleNamespace(data={"mobile_app": {"config_entries": registrations}},
                           auth=SimpleNamespace(async_get_user=AsyncMock(side_effect=users.get)))
    policy = {"enforce_panel_only": True, "local_networks": ["127.0.0.0/8"], "users": {
        "live": {"rec:1": {"remote": ["live"]}},
        "local": {"rec:1": {"local": ["live", "playback"]}},
    }}
    assert await notification_permissions(hass, policy, "notify.mobile_app_live", "rec", 1) == {"live"}
    assert await notification_permissions(hass, policy, "notify.mobile_app_local", "rec", 1) == set()
    assert await notification_permissions(hass, policy, "notify.mobile_app_admin", "rec", 1) == {"live", "playback"}
    assert await notification_permissions(hass, policy, "notify.group", "rec", 1) == set()
    registrations["duplicate"] = SimpleNamespace(data={"device_name": "admin", "user_id": "live"})
    assert await notification_permissions(hass, policy, "notify.mobile_app_admin", "rec", 1) == set()


async def test_push_strips_recordings_for_live_only_recipient():
    user = SimpleNamespace(id="u", is_admin=False, is_active=True)
    policy = {"enforce_panel_only": True, "users": {"u": {"rec:1": {"remote": ["live"]}}}}
    hass = SimpleNamespace(
        states=SimpleNamespace(get=lambda _: SimpleNamespace(state="not_home")),
        bus=SimpleNamespace(async_listen=Mock(return_value=lambda: None)),
        services=SimpleNamespace(async_call=AsyncMock()), auth=SimpleNamespace(async_get_user=AsyncMock(return_value=user)),
        data={"hik_assistant_explorer": SimpleNamespace(data={"policy": policy}),
              "mobile_app": {"config_entries": {"id": SimpleNamespace(data={"device_name": "Phone", "user_id": "u"})}}},
    )
    entry = SimpleNamespace(entry_id="rec", domain="hik_assistant", options={"presence_entities": ["person.a"],
        "notify_service": "notify.mobile_app_phone", "notification_video": False}, async_on_unload=Mock())
    setup_presence(hass, entry, SimpleNamespace(get_camera_by_id=lambda _: None))
    await hass.bus.async_listen.call_args.args[1](SimpleNamespace(data={"entry_id": "rec", "channel_id": 1,
        "time": "2026-01-01T12:00:00Z", "snapshot": "token"}))
    data = hass.services.async_call.await_args.args[2]["data"]
    assert "image" not in data and "attachment" not in data and "video" not in data
    assert "view=live" in data["url"]
    assert [action["title"] for action in data["actions"]] == ["Live view"]


async def test_playback_only_push_never_includes_current_snapshot(monkeypatch):
    user = SimpleNamespace(id="u", is_admin=False, is_active=True)
    policy = {"enforce_panel_only": True, "users": {"u": {"rec:1": {"remote": ["playback"]}}}}
    explorer = SimpleNamespace(data={"policy": policy}, snapshot=Mock(return_value="current"))
    hass = SimpleNamespace(
        states=SimpleNamespace(get=lambda _: SimpleNamespace(state="not_home")),
        bus=SimpleNamespace(async_listen=Mock(return_value=lambda: None)),
        services=SimpleNamespace(async_call=AsyncMock()), auth=SimpleNamespace(async_get_user=AsyncMock(return_value=user)),
        data={"hik_assistant_explorer": explorer,
              "mobile_app": {"config_entries": {"id": SimpleNamespace(data={"device_name": "Phone", "user_id": "u"})}}},
    )
    entry = SimpleNamespace(entry_id="rec", domain="hik_assistant", options={"presence_entities": ["person.a"],
        "notify_service": "notify.mobile_app_phone", "notification_video": False, "panel_only": True}, async_on_unload=Mock())
    camera = SimpleNamespace(streams=[SimpleNamespace(id=101)])
    device = SimpleNamespace(get_camera_by_id=lambda _: camera, device_info=SimpleNamespace(serial_no="serial"),
                             get_camera_image=AsyncMock(return_value=b"jpeg"))
    monkeypatch.setattr("custom_components.hik_assistant.presence.er.async_get",
                        lambda _: SimpleNamespace(async_get_entity_id=lambda *_: None))
    monkeypatch.setattr("custom_components.hik_assistant.presence.notification_event_frame", AsyncMock(return_value=None))
    setup_presence(hass, entry, device)
    await hass.bus.async_listen.call_args.args[1](SimpleNamespace(data={"entry_id": "rec", "channel_id": 1,
        "time": "2026-01-01T12:00:00Z"}))
    for call in hass.services.async_call.await_args_list:
        data = call.args[2]["data"]
        assert "image" not in data and "attachment" not in data
        assert [action["title"] for action in data["actions"]] == ["Play event"]


async def test_recent_notification_retries_until_recording_is_indexed(monkeypatch):
    capture = AsyncMock(side_effect=[ValueError("not indexed"), None, b"jpeg"])
    monkeypatch.setattr("custom_components.hik_assistant.presence.notification_recorded_image", capture)
    stamp = datetime.now(UTC).isoformat()
    assert await notification_event_frame(None, None, None, {}, stamp, (0, 0, 0)) == b"jpeg"
    assert capture.await_count == 3


async def test_old_notification_does_not_wait_for_indexing(monkeypatch):
    capture = AsyncMock(return_value=None)
    monkeypatch.setattr("custom_components.hik_assistant.presence.notification_recorded_image", capture)
    stamp = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    assert await notification_event_frame(None, None, None, {}, stamp, (0, 0, 0)) is None
    capture.assert_awaited_once()


def test_notification_identity_preserves_individual_event_links():
    event = {"event_id": "motion", "detection_target": "human"}
    group, tag = notification_identity("entry", 1, event, "2026-01-01T12:00:00Z")
    assert notification_identity("entry", 1, event, "2026-01-01T12:00:00Z") == (group, tag)
    next_group, next_tag = notification_identity("entry", 1, event, "2026-01-01T12:00:01Z")
    assert next_group == group
    assert next_tag != tag
    assert notification_identity("entry", 1, {"event_id": "person"}, "2026-01-01T12:00:00Z")[1] != tag
    assert notification_identity("entry", 1, {"access_event_id": "a"}, "same")[1] != notification_identity(
        "entry", 1, {"access_event_id": "b"}, "same")[1]


def test_access_notification_cooldown_is_per_device_and_event_type():
    event = {"event_id": "access", "access_device_id": "gate", "event_label": "Opened"}
    key = notification_cooldown_key(1, event)
    assert key == notification_cooldown_key(1, {**event, "access_event_id": "another"})
    assert key != notification_cooldown_key(1, {**event, "access_device_id": "door"})
    assert key != notification_cooldown_key(1, {**event, "event_label": "Denied"})
    assert notification_cooldown_key(1, {"event_id": "motion"}) == (1, "motion", None)


async def test_access_notification_shares_paired_frame_capture(monkeypatch):
    import base64

    item = {"id": "event", "device": "door", "category": "access", "type": "Card"}
    frame = AsyncMock(return_value=base64.b64encode(b"jpeg").decode())
    explorer = SimpleNamespace(data={"access_links": [{"device": "door", "entry": "nvr", "channel": 2}]},
        access_frames=SimpleNamespace(history=lambda: [item], frame=frame))
    hass = SimpleNamespace(data={"hik_assistant_explorer": explorer})
    entry = SimpleNamespace(domain="hik_assistant", entry_id="nvr")
    fallback = AsyncMock(return_value=b"fallback")
    monkeypatch.setattr("custom_components.hik_assistant.presence.recorded_event_image", fallback)
    event = {"access_event_id": "event", "channel_id": 2}
    assert await notification_recorded_image(hass, entry, None, event, "time") == b"jpeg"
    frame.assert_awaited_once_with(item, entry, 2)
    fallback.assert_not_awaited()
    event["channel_id"] = 3
    assert await notification_recorded_image(hass, entry, None, event, "time") == b"fallback"
    assert frame.await_count == 1


def test_notification_services_migrate_and_validate_selections():
    assert notification_services({"notify_service": "notify.mobile_app_old"}) == ("notify.mobile_app_old",)
    assert notification_services({"notify_service": "notify.mobile_app_old", "notify_services": []}) == ()
    assert notification_services({"notify_services": ["notify.mobile_app_b", "notify.mobile_app_a",
        "notify.mobile_app_b", "script.run", "notify.bad/name"]}) == ("notify.mobile_app_a", "notify.mobile_app_b")


async def test_multiple_notification_services_are_independent_and_deduplicated():
    failures = 1
    async def send(domain, service, data, blocking):
        nonlocal failures
        if service == "mobile_app_b" and failures:
            failures -= 1
            raise ValueError("offline")

    hass = SimpleNamespace(
        states=SimpleNamespace(get=lambda _: SimpleNamespace(state="not_home")),
        bus=SimpleNamespace(async_listen=Mock(return_value=lambda: None)),
        services=SimpleNamespace(async_call=AsyncMock(side_effect=send)), data={},
    )
    entry = SimpleNamespace(entry_id="entry", options={"presence_entities": ["person.a"],
        "notify_services": ["notify.mobile_app_a", "notify.mobile_app_b", "notify.mobile_app_a"]},
        async_on_unload=Mock())
    setup_presence(hass, entry, SimpleNamespace(get_camera_by_id=lambda _: None))
    listener = hass.bus.async_listen.call_args.args[1]
    event = SimpleNamespace(data={"entry_id": "entry", "channel_id": 1, "event_id": "motion"})
    await listener(event)
    await listener(event)
    await listener(event)
    assert [call.args[1] for call in hass.services.async_call.await_args_list] == [
        "mobile_app_a", "mobile_app_b", "mobile_app_b"]


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        ({"person.a": "not_home", "device_tracker.b": "away"}, True),
        ({"person.a": "home", "device_tracker.b": "away"}, False),
        ({"person.a": "not_home", "device_tracker.b": "unknown"}, False),
        ({"person.a": "not_home"}, False),
    ],
)
def test_all_away_requires_known_away_states(states, expected):
    """Suppress alerts when any selected presence is home or unknown."""
    hass = SimpleNamespace(states=SimpleNamespace(get=lambda key: (
        SimpleNamespace(state=states[key]) if key in states else None
    )))
    assert all_away(hass, ["person.a", "device_tracker.b"]) is expected
    assert not all_away(hass, [])


@pytest.mark.parametrize("presence,service,expected", [
    ("home", "notify.mobile_app_test", False),
    ("unknown", "notify.mobile_app_test", False),
    ("not_home", "", False),
    ("not_home", "notify.mobile_app_test", True),
])
async def test_notification_targets_only_configured_service(presence, service, expected):
    """Exercise routing with a mocked service and no real push delivery."""
    hass = SimpleNamespace(
        states=SimpleNamespace(get=lambda _: SimpleNamespace(state=presence)),
        bus=SimpleNamespace(async_listen=Mock(return_value=lambda: None)),
        services=SimpleNamespace(async_call=AsyncMock()),
        data={},
    )
    entry = SimpleNamespace(entry_id="entry", options={
        "presence_entities": ["person.a"], "notify_service": service,
    }, async_on_unload=Mock())
    setup_presence(hass, entry, SimpleNamespace(get_camera_by_id=lambda _: None))
    listener = hass.bus.async_listen.call_args.args[1]
    await listener(SimpleNamespace(data={"entry_id": "entry", "channel_id": 1, "event_id": "motion"}))
    if expected:
        assert hass.services.async_call.await_args.args[:2] == ("notify", "mobile_app_test")
        assert hass.services.async_call.await_count == 1
    else:
        hass.services.async_call.assert_not_awaited()


async def test_notification_without_event_time_only_offers_live_view():
    hass = SimpleNamespace(
        states=SimpleNamespace(get=lambda _: SimpleNamespace(state="not_home")),
        bus=SimpleNamespace(async_listen=Mock(return_value=lambda: None)),
        services=SimpleNamespace(async_call=AsyncMock()), data={},
    )
    entry = SimpleNamespace(entry_id="entry", options={
        "presence_entities": ["person.a"], "notify_service": "notify.mobile_app_test",
    }, async_on_unload=Mock())
    setup_presence(hass, entry, SimpleNamespace(get_camera_by_id=lambda _: None))
    await hass.bus.async_listen.call_args.args[1](SimpleNamespace(data={
        "entry_id": "entry", "channel_id": 1, "event_id": "motion",
    }))
    data = hass.services.async_call.await_args.args[2]["data"]
    assert "view=live" in data["url"]
    assert [action["title"] for action in data["actions"]] == ["Live view"]


async def test_notification_frame_uses_matching_recording_channel(monkeypatch):
    """Extract the event frame using only the requested channel."""
    raw = """<root><searchMatchItem><startTime>2026-01-01T11:00:00Z</startTime>
    <endTime>2026-01-01T13:00:00Z</endTime><playbackURI>rtsp://nvr/Streaming/tracks/201</playbackURI>
    </searchMatchItem><searchMatchItem><startTime>2026-01-01T11:00:00Z</startTime>
    <endTime>2026-01-01T13:00:00Z</endTime><playbackURI>rtsp://nvr/Streaming/tracks/101</playbackURI>
    </searchMatchItem></root>"""
    device = SimpleNamespace(request=AsyncMock(return_value=raw),
        device_info=SimpleNamespace(ip_address="192.0.2.1"), rtsp_port_forced=554,
        username="test", password="test")
    extract = AsyncMock(return_value=b"jpeg")
    monkeypatch.setattr("custom_components.hik_assistant.event_frames.extract_frame", extract)
    assert await recorded_event_image(None, device, 1, "2026-01-01T12:00:00Z") == b"jpeg"
    assert "/Streaming/tracks/101" in extract.await_args.args[2]
    assert extract.await_args.args[3] == 1


async def test_notification_falls_back_when_recorded_frame_unavailable(monkeypatch):
    """Send the configured service a current snapshot if recording is unavailable."""
    monkeypatch.setattr("custom_components.hik_assistant.presence.recorded_event_image",
                        AsyncMock(side_effect=ValueError("unavailable")))
    explorer = SimpleNamespace(snapshot=Mock(return_value="token"))
    hass = SimpleNamespace(
        states=SimpleNamespace(get=lambda _: SimpleNamespace(state="not_home")),
        bus=SimpleNamespace(async_listen=Mock(return_value=lambda: None)),
        services=SimpleNamespace(async_call=AsyncMock()),
        data={"hik_assistant_explorer": explorer},
    )
    entry = SimpleNamespace(entry_id="entry", domain="hik_assistant", options={
        "presence_entities": ["person.a"], "notify_service": "notify.mobile_app_test",
    }, async_on_unload=Mock())
    camera = SimpleNamespace(streams=[SimpleNamespace(id=101)])
    device = SimpleNamespace(get_camera_by_id=lambda _: camera,
        device_info=SimpleNamespace(serial_no="serial"), get_camera_image=AsyncMock(return_value=b"jpeg"))
    monkeypatch.setattr("custom_components.hik_assistant.presence.er.async_get",
                        lambda _: SimpleNamespace(async_get_entity_id=lambda *_: None))
    setup_presence(hass, entry, device)
    await hass.bus.async_listen.call_args.args[1](SimpleNamespace(data={
        "entry_id": "entry", "channel_id": 1, "time": "2026-01-01T12:00:00Z",
    }))
    payload = hass.services.async_call.await_args.args[2]
    assert payload["data"]["image"].endswith("/token")
    assert payload["data"]["attachment"] == {"url": payload["data"]["image"], "content-type": "jpeg"}
    assert "view=playback" in payload["data"]["url"]
    assert payload["data"]["actions"][1]["uri"].endswith("view=live")
    assert payload["data"]["group"] != payload["data"]["tag"]
    assert "Current snapshot" in payload["data"]["subtitle"]


async def test_alert_precedes_slow_recorded_image(monkeypatch):
    started, finish = asyncio.Event(), asyncio.Event()

    async def capture(*args):
        started.set()
        await finish.wait()
        return b"jpeg"

    monkeypatch.setattr("custom_components.hik_assistant.presence.notification_recorded_image", capture)
    monkeypatch.setattr("custom_components.hik_assistant.presence.er.async_get",
                        lambda _: SimpleNamespace(async_get_entity_id=lambda *args: None))
    hass = SimpleNamespace(
        states=SimpleNamespace(get=lambda _: SimpleNamespace(state="not_home")),
        bus=SimpleNamespace(async_listen=Mock()),
        services=SimpleNamespace(async_call=AsyncMock()),
        data={"hik_assistant_explorer": SimpleNamespace(snapshot=Mock(return_value="token"))},
    )
    entry = SimpleNamespace(entry_id="entry", domain="hik_assistant", options={
        "presence_entities": ["person.a"], "notify_service": "notify.mobile_app_test",
    }, async_on_unload=Mock())
    device = SimpleNamespace(device_info=SimpleNamespace(serial_no="test"),
                             get_camera_by_id=lambda _: SimpleNamespace(streams=[SimpleNamespace(id=1)]))
    setup_presence(hass, entry, device)
    listener = hass.bus.async_listen.call_args.args[1]
    task = asyncio.create_task(listener(SimpleNamespace(data={
        "entry_id": "entry", "channel_id": 1, "time": datetime.now(UTC).isoformat(),
    })))
    try:
        await asyncio.wait_for(started.wait(), 2)
        hass.services.async_call.assert_awaited_once()
        assert "image" not in hass.services.async_call.await_args.args[2]["data"]
    finally:
        finish.set()
        await task
    assert hass.services.async_call.await_count == 2
    first, second = [call.args[2]["data"] for call in hass.services.async_call.await_args_list]
    assert first["tag"] == second["tag"]
    assert second["image"].endswith("/token")


async def test_unload_cancels_pending_notification_capture(monkeypatch):
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def capture(*args):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    monkeypatch.setattr("custom_components.hik_assistant.presence.notification_event_frame", capture)
    monkeypatch.setattr("custom_components.hik_assistant.presence.er.async_get",
                        lambda _: SimpleNamespace(async_get_entity_id=lambda *args: None))
    hass = SimpleNamespace(
        states=SimpleNamespace(get=lambda _: SimpleNamespace(state="not_home")),
        bus=SimpleNamespace(async_listen=Mock(return_value=lambda: None)),
        services=SimpleNamespace(async_call=AsyncMock()),
        data={"hik_assistant_explorer": SimpleNamespace(snapshot=Mock())},
    )
    entry = SimpleNamespace(entry_id="entry", domain="hik_assistant", options={
        "presence_entities": ["person.a"], "notify_service": "notify.mobile_app_test",
        "notification_video": False,
    }, async_on_unload=Mock())
    device = SimpleNamespace(device_info=SimpleNamespace(serial_no="test"),
                             get_camera_by_id=lambda _: SimpleNamespace(streams=[SimpleNamespace(id=1)]))
    setup_presence(hass, entry, device)
    listener = hass.bus.async_listen.call_args.args[1]
    event = SimpleNamespace(data={"entry_id": "entry", "channel_id": 1,
                                  "time": datetime.now(UTC).isoformat()})
    task = asyncio.create_task(listener(event))
    await asyncio.wait_for(started.wait(), 2)
    unload = entry.async_on_unload.call_args.args[0]
    unload()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert cancelled.is_set()
    await listener(event)
    hass.services.async_call.assert_awaited_once()


@pytest.mark.parametrize("change", ["presence", "service", "channel"])
async def test_notification_rechecks_policy_after_frame_extraction(monkeypatch, change):
    state = SimpleNamespace(state="not_home")
    hass = SimpleNamespace(
        states=SimpleNamespace(get=lambda _: state),
        bus=SimpleNamespace(async_listen=Mock(return_value=lambda: None)),
        services=SimpleNamespace(async_call=AsyncMock()), data={},
    )
    entry = SimpleNamespace(entry_id="entry", domain="hik_assistant", options={
        "presence_entities": ["person.a"], "notify_service": "notify.mobile_app_test",
    }, async_on_unload=Mock())
    async def extract(*args):
        if change == "presence":
            state.state = "home"
        elif change == "service":
            entry.options["notify_service"] = ""
        else:
            entry.options["notification_channels"] = ["2"]
        return b"jpeg"
    monkeypatch.setattr("custom_components.hik_assistant.presence.recorded_event_image", extract)
    monkeypatch.setattr("custom_components.hik_assistant.presence.er.async_get",
                        lambda _: SimpleNamespace(async_get_entity_id=lambda *args: None))
    hass.data["hik_assistant_explorer"] = SimpleNamespace(snapshot=Mock(return_value="token"))
    device = SimpleNamespace(device_info=SimpleNamespace(serial_no="test"),
                             get_camera_by_id=lambda _: SimpleNamespace(streams=[SimpleNamespace(id=1)]))
    setup_presence(hass, entry, device)
    listener = hass.bus.async_listen.call_args.args[1]
    event = SimpleNamespace(data={"entry_id": "entry", "channel_id": 1, "time": "2026-01-01T12:00:00Z"})
    await listener(event)
    # The initial alert is sent before frame extraction. A policy change
    # prevents the image update from being delivered.
    hass.services.async_call.assert_awaited_once()
    assert "image" not in hass.services.async_call.await_args.args[2]["data"]
    hass.services.async_call.reset_mock()
    state.state = "not_home"
    entry.options.update(notify_service="notify.mobile_app_test", notification_channels=["1"],
                         notification_cooldown=0)
    monkeypatch.setattr("custom_components.hik_assistant.presence.recorded_event_image", AsyncMock(return_value=b"jpeg"))
    await listener(event)
    assert hass.services.async_call.await_count == 2
    initial, updated = [call.args[2]["data"] for call in hass.services.async_call.await_args_list]
    assert "image" not in initial
    assert updated["image"].endswith("/token")
    assert initial["tag"] == updated["tag"]
    assert updated["alert_once"] is True


async def test_notification_filters_and_cooldown():
    """Only selected camera events are delivered, with repeats suppressed."""
    hass = SimpleNamespace(
        states=SimpleNamespace(get=lambda _: SimpleNamespace(state="not_home")),
        bus=SimpleNamespace(async_listen=Mock(return_value=lambda: None)),
        services=SimpleNamespace(async_call=AsyncMock()), data={},
    )
    device = SimpleNamespace(get_camera_by_id=lambda _: None)
    entry = SimpleNamespace(entry_id="entry", domain="hik_assistant", options={
        "presence_entities": ["person.a"], "notify_service": "notify.mobile_app_test",
        "notification_channels": ["2"], "notification_events": ["fielddetection"],
        "notification_cooldown": 30,
    }, async_on_unload=Mock())
    setup_presence(hass, entry, device)
    listener = hass.bus.async_listen.call_args.args[1]
    for channel, event_id in [(1, "fielddetection"), (2, "motiondetection"),
                              (2, "fielddetection"), (2, "fielddetection")]:
        await listener(SimpleNamespace(data={"entry_id": "entry", "channel_id": channel, "event_id": event_id}))
    assert hass.services.async_call.await_count == 1


@pytest.mark.parametrize("available", [True, False])
@pytest.mark.parametrize("enabled", [None, True, False])
async def test_optional_video_attachment(available, enabled):
    """Use a recorded clip when available and retain the image fallback."""
    clips = SimpleNamespace(capture=AsyncMock(return_value=b"clip" if available else None),
                            put=Mock(return_value="clip-token"))
    hass = SimpleNamespace(
        states=SimpleNamespace(get=lambda _: SimpleNamespace(state="not_home")),
        bus=SimpleNamespace(async_listen=Mock(return_value=lambda: None)),
        services=SimpleNamespace(async_call=AsyncMock()),
        data={"hik_assistant_explorer": SimpleNamespace(clips=clips)},
    )
    entry = SimpleNamespace(entry_id="entry", domain="hik_assistant", options={
        "presence_entities": ["person.a"], "notify_service": "notify.mobile_app_test",
        "notification_video_attachment": True,
        **({"notification_video": enabled} if enabled is not None else {}),
    }, async_on_unload=Mock())
    setup_presence(hass, entry, SimpleNamespace(get_camera_by_id=lambda _: None))
    await hass.bus.async_listen.call_args.args[1](SimpleNamespace(data={
        "entry_id": "entry", "channel_id": 1, "time": "2026-01-01T12:00:00Z",
    }))
    payload = hass.services.async_call.await_args.args[2]["data"]
    if enabled is False:
        clips.capture.assert_not_awaited()
        assert "video" not in payload
        return
    clips.capture.assert_awaited_once()
    if available:
        clips.put.assert_called_once_with(b"clip", "entry", 1, "2026-01-01T12:00:00Z")
        assert hass.services.async_call.await_count == 2
        initial = hass.services.async_call.await_args_list[0].args[2]["data"]
        assert initial["tag"] == payload["tag"]
        assert "video" not in initial
        assert payload["video"].endswith("/clip-token")
        assert payload["url"].endswith("&view=playback&clip=clip-token")
        assert payload["clickAction"] == payload["url"]
        assert payload["actions"][0]["uri"] == payload["url"]
        assert payload["actions"][1] == initial["actions"][1]
        assert payload["attachment"]["content-type"] == "mpeg4"
        assert payload["alert_once"] is True
    else:
        assert hass.services.async_call.await_count == 1
        assert "video" not in payload


async def test_video_update_rechecks_presence():
    """An alert already sent must not be updated after someone returns home."""
    state = SimpleNamespace(state="not_home")
    hass = SimpleNamespace(
        states=SimpleNamespace(get=lambda _: state),
        bus=SimpleNamespace(async_listen=Mock(return_value=lambda: None)),
        services=SimpleNamespace(async_call=AsyncMock()), data={},
    )
    async def capture(*args):
        hass.services.async_call.assert_awaited_once()
        state.state = "home"
        return b"clip"

    clips = SimpleNamespace(capture=capture, put=Mock(return_value="clip-token"))
    hass.data["hik_assistant_explorer"] = SimpleNamespace(clips=clips)
    entry = SimpleNamespace(entry_id="entry", domain="hik_assistant", options={
        "presence_entities": ["person.a"], "notify_service": "notify.mobile_app_test",
        "notification_video": True,
    }, async_on_unload=Mock())
    setup_presence(hass, entry, SimpleNamespace(get_camera_by_id=lambda _: None))
    await hass.bus.async_listen.call_args.args[1](SimpleNamespace(data={
        "entry_id": "entry", "channel_id": 1, "time": "2026-01-01T12:00:00Z",
    }))
    hass.services.async_call.assert_awaited_once()


@pytest.mark.parametrize("first", ["image", "video"])
@pytest.mark.parametrize("inline_video", [False, True])
async def test_image_and_video_prepare_concurrently_and_merge(monkeypatch, first, inline_video):
    started = {name: asyncio.Event() for name in ("image", "video")}
    finish = {name: asyncio.Event() for name in started}
    published = {name: asyncio.Event() for name in started}

    async def image(*args):
        started["image"].set()
        await finish["image"].wait()
        return b"jpeg"

    async def video(*args):
        started["video"].set()
        await finish["video"].wait()
        return b"clip"

    async def send(domain, service, payload, **kwargs):
        data = payload["data"]
        for name in published:
            if name in data or (name == "video" and "clip=video-token" in data.get("url", "")):
                published[name].set()

    monkeypatch.setattr("custom_components.hik_assistant.presence.notification_event_frame", image)
    monkeypatch.setattr("custom_components.hik_assistant.presence.er.async_get",
                        lambda _: SimpleNamespace(async_get_entity_id=lambda *args: None))
    explorer = SimpleNamespace(snapshot=Mock(return_value="image-token"),
                               clips=SimpleNamespace(capture=video, put=Mock(return_value="video-token")))
    hass = SimpleNamespace(
        states=SimpleNamespace(get=lambda _: SimpleNamespace(state="not_home")),
        bus=SimpleNamespace(async_listen=Mock()), services=SimpleNamespace(async_call=AsyncMock(side_effect=send)),
        data={"hik_assistant_explorer": explorer})
    entry = SimpleNamespace(entry_id="entry", domain="hik_assistant", options={
        "presence_entities": ["person.a"], "notify_service": "notify.mobile_app_test", "notification_video": True,
        "notification_video_attachment": inline_video,
    }, async_on_unload=Mock())
    device = SimpleNamespace(device_info=SimpleNamespace(serial_no="test"),
                             get_camera_by_id=lambda _: SimpleNamespace(streams=[SimpleNamespace(id=1)]))
    setup_presence(hass, entry, device)
    task = asyncio.create_task(hass.bus.async_listen.call_args.args[1](SimpleNamespace(data={
        "entry_id": "entry", "channel_id": 1, "time": datetime.now(UTC).isoformat(),
    })))
    try:
        await asyncio.wait_for(asyncio.gather(*(event.wait() for event in started.values())), 2)
        finish[first].set()
        await asyncio.wait_for(published[first].wait(), 2)
    finally:
        for event in finish.values():
            event.set()
        await task
    final = hass.services.async_call.await_args.args[2]["data"]
    assert final["image"].endswith("/image-token")
    assert final["url"].endswith("&clip=video-token")
    if inline_video:
        assert final["video"].endswith("/video-token")
        assert final["attachment"]["content-type"] == "mpeg4"
    else:
        assert "video" not in final
        assert final["attachment"]["url"].endswith("/image-token")
        assert final["attachment"]["content-type"] == "jpeg"
