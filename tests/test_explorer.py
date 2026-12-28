"""Tests for CCTV access rules and search construction."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from io import BytesIO
import asyncio
import json
from xml.etree import ElementTree as ET

import httpx
import pytest

from custom_components.hik_assistant import explorer
from custom_components.hik_assistant.explorer import parse_time, permitted, recording_query, xml_items
from custom_components.hik_assistant.presence import all_away


def test_indexed_event_filter_matches_labels_without_changing_order():
    events = [{"type": "motionDetection"}, {"type": "peopleDetection"}, {"type": "Motion alert"}]
    assert explorer.filter_indexed_events(events, " MOTION ") == [events[0], events[2]]
    assert explorer.filter_indexed_events(events, "") == events
    with pytest.raises(ValueError):
        explorer.filter_indexed_events(events, "x" * 65)
    with pytest.raises(ValueError):
        explorer.filter_indexed_events(events, None)


def test_preview_audit_coalesces_requests_per_user_and_camera(monkeypatch):
    from collections import OrderedDict

    service = explorer.Explorer.__new__(explorer.Explorer)
    service.preview_audit = OrderedDict()
    service.audit = Mock()
    clock = [100.0]
    monkeypatch.setattr(explorer, "monotonic", lambda: clock[0])
    first = SimpleNamespace(id="first")
    second = SimpleNamespace(id="second")
    service.audit_preview(first, "rec", 1)
    clock[0] = 160
    service.audit_preview(first, "rec", 1)
    service.audit_preview(first, "rec", 2)
    service.audit_preview(second, "rec", 1)
    assert service.audit.call_count == 3
    service.audit.assert_any_call(first, "preview_requested", "rec", 1, "Camera thumbnail")
    clock[0] = 400
    service.audit_preview(first, "rec", 1)
    assert service.audit.call_count == 4
    for channel in range(5000):
        service.audit_preview(first, "other", channel)
    assert len(service.preview_audit) == 4096


@pytest.mark.asyncio
async def test_first_event_page_shares_search_and_isolates_results(monkeypatch):
    service = explorer.Explorer.__new__(explorer.Explorer)
    service.event_cache = {}
    started, finish = asyncio.Event(), asyncio.Event()

    async def search(device, channel, start, end, max_pages, page=None):
        assert page == {"offset": 0}
        started.set()
        await finish.wait()
        return [{"type": "VMD", "image": {"filePath": "/picture"}}], {"id": "search", "offset": 100}

    recorder_search = AsyncMock(side_effect=search)
    monkeypatch.setattr(explorer, "indexed_events", recorder_search)
    entry = SimpleNamespace(entry_id="recorder")
    args = (entry, object(), 1, "start", "end")
    first = asyncio.create_task(service.cached_events(*args, quick=True, first_page=True))
    await started.wait()
    second = asyncio.create_task(service.cached_events(*args, quick=True, first_page=True))
    await asyncio.sleep(0)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    finish.set()
    events, cursor = await second
    events[0]["image"]["previewToken"] = "user-token"
    other, _ = await service.cached_events(*args, quick=True, first_page=True)
    assert "previewToken" not in other[0]["image"]
    assert cursor["offset"] == 100
    recorder_search.assert_awaited_once()


@pytest.mark.asyncio
async def test_seek_outcomes_are_scoped_to_requesting_user_and_omit_query(monkeypatch):
    service = explorer.Explorer.__new__(explorer.Explorer)
    service.seek_outcomes = {}
    user = SimpleNamespace(id="one")
    other = SimpleNamespace(id="two")
    monkeypatch.setattr(explorer, "text_search", AsyncMock(
        side_effect=explorer.AcuSeekModelError("Recorder model unavailable.")))
    with pytest.raises(explorer.AcuSeekModelError):
        await service.tracked_text_search(user, "entry", [1, 2], object(), {"text": "private"}, 60)
    outcome = service.seek_outcome(user, "entry", 1)
    assert outcome["status"] == "failed"
    assert outcome["message"] == "Recorder model unavailable."
    assert "private" not in str(outcome)
    assert service.seek_outcome(user, "entry", 2) == outcome
    assert service.seek_outcome(other, "entry", 1) is None
    assert service.seek_outcome(user, "other", 1) is None


@pytest.mark.asyncio
async def test_seek_outcome_preserves_newer_search(monkeypatch):
    service = explorer.Explorer.__new__(explorer.Explorer)
    service.seek_outcomes = {}
    user = SimpleNamespace(id="one")
    started, finish = asyncio.Event(), asyncio.Event()

    async def search(device, payload, similarity):
        if payload["slow"]:
            started.set()
            await finish.wait()
            raise explorer.DeviceSearchError("Older search failed.")
        return {"matchResults": []}

    monkeypatch.setattr(explorer, "text_search", search)
    older = asyncio.create_task(service.tracked_text_search(user, "entry", [1], object(), {"slow": True}, 60))
    await started.wait()
    await service.tracked_text_search(user, "entry", [1], object(), {"slow": False}, 60)
    finish.set()
    with pytest.raises(explorer.DeviceSearchError):
        await older
    assert service.seek_outcome(user, "entry", 1)["status"] == "completed"


@pytest.mark.asyncio
async def test_combined_seek_recovers_per_camera_and_tracks_partial_failure(monkeypatch):
    service = explorer.Explorer.__new__(explorer.Explorer)
    service.seek_outcomes = {}
    user = SimpleNamespace(id="one")
    calls = []

    async def search(device, payload, similarity):
        channels = payload["channelList"]
        calls.append(channels)
        if len(channels) > 1 or channels == [2]:
            raise explorer.AcuSeekModelError("Model unavailable.")
        return {"matchResults": [{"channelID": 1}, {"channelID": 99}], "totalMatches": 2}

    monkeypatch.setattr(explorer, "text_search", search)
    result = await service.tracked_text_search(user, "entry", [1, 2], object(), {"channelList": [1, 2]}, 60)
    assert calls == [[1, 2], [1], [2]]
    assert result["matchResults"] == [{"channelID": 1}]
    assert result["failedChannels"] == [{"channel": 2, "message": "Model unavailable."}]
    assert service.seek_outcome(user, "entry", 1)["status"] == "completed"
    assert service.seek_outcome(user, "entry", 2)["status"] == "failed"


@pytest.mark.asyncio
async def test_combined_seek_reports_error_when_all_cameras_fail(monkeypatch):
    async def search(device, payload, similarity):
        raise explorer.AcuSeekModelError("Model unavailable.")

    monkeypatch.setattr(explorer, "text_search", search)
    with pytest.raises(explorer.AcuSeekModelError, match="Model unavailable"):
        await explorer.search_text_by_channel(object(), {"channelList": [1, 2]}, 60)


@pytest.mark.asyncio
async def test_seek_attributes_and_description_use_recorder_options(monkeypatch):
    request = AsyncMock(side_effect=[
        {"termList": [{"type": "human", "terms": [
            {"key": 1, "property": "Tops", "isupportSelectNum": 1,
             "value": [{"key": 1, "value": "Black"}, {"key": 2, "value": "White"}]},
            {"key": 4, "property": "Plate", "customValueType": "licensePlate",
             "value": [{"key": 1, "value": "Other"}]}]}]},
        {"termList": [{"type": "human", "terms": [
            {"key": 1, "property": "Tops", "isupportSelectNum": 1,
             "value": [{"key": 1, "value": "Black"}]}]}]},
        {"text": "Person wearing black"}])
    monkeypatch.setattr(explorer, "json_request", request)
    attributes = await explorer.seek_attributes(object(), "human", "English")
    assert attributes == [{"key": 1, "label": "Tops", "max": 1,
                           "values": [{"key": 1, "label": "Black"}, {"key": 2, "label": "White"}]}]
    assert await explorer.seek_description(object(), "human", "English",
                                           [{"key": 1, "values": [1]}]) == "Person wearing black"
    assert request.await_args_list[-1].args[1:] == (
        "Intelligent/AcuSeek/GenerateAcuSeekText",
        {"type": "human", "language": "english", "terms": [{"key": 1, "value": [{"key": 1}]}]})


@pytest.mark.asyncio
async def test_seek_description_rejects_unadvertised_values(monkeypatch):
    request = AsyncMock(return_value={"termList": [{"type": "vehicle", "terms": [
        {"key": 1, "property": "Color", "value": [{"key": 2, "value": "Blue"}]}]}]})
    monkeypatch.setattr(explorer, "json_request", request)
    with pytest.raises(ValueError, match="attribute values"):
        await explorer.seek_description(object(), "vehicle", "English", [{"key": 1, "values": [99]}])
    assert request.await_count == 1
    with pytest.raises(ValueError, match="target"):
        await explorer.seek_attributes(object(), [], "English")


def test_standard_live_playlist_omits_low_latency_hints():
    playlist = (
        '#EXTM3U\n#EXT-X-TARGETDURATION:6\n'
        '#EXT-X-PART-INF:PART-TARGET=1\n'
        '#EXT-X-SERVER-CONTROL:CAN-BLOCK-RELOAD=YES\n'
        '#EXT-X-START:TIME-OFFSET=-2,PRECISE=YES\n'
        '#EXT-X-PART:DURATION=1,URI="./segment/1.0.m4s"\n'
        '#EXTINF:6,\n./segment/1.m4s\n'
        '#EXT-X-PRELOAD-HINT:TYPE=PART,URI="./segment/2.0.m4s"\n'
    )
    result = explorer.standard_live_playlist(playlist)
    assert "#EXT-X-PART" not in result
    assert "#EXT-X-SERVER-CONTROL" not in result
    assert "#EXT-X-START" not in result
    assert "#EXT-X-PRELOAD-HINT" not in result
    assert "#EXTINF:6,\n./segment/1.m4s" in result
    assert explorer.standard_live_playlist(result) == result
    assert explorer.client_live_playlist(playlist, True) == playlist
    assert explorer.client_live_playlist(playlist, False) == result


def test_access_is_per_user_recorder_camera_and_network():
    user = SimpleNamespace(id="alice", is_admin=False)
    policy = {"local_networks": ["192.168.1.0/24"], "users": {
        "alice": {"rec:1": {"local": ["live", "playback", "acusearch"], "remote": ["live"]}}
    }}
    assert permitted(policy, user, 1, "playback", "192.168.1.5", "rec")
    assert not permitted(policy, user, 1, "playback", "203.0.113.1", "rec")
    assert permitted(policy, user, 1, "live", "203.0.113.1", "rec")
    assert not permitted(policy, user, 1, "acuseek", "192.168.1.5", "rec")
    assert not permitted(policy, user, 1, "live", "192.168.1.5", "other")
    assert not permitted(policy, user, 2, "live", "192.168.1.5", "rec")


def test_unknown_user_defaults_to_admin_only():
    assert not permitted({}, SimpleNamespace(id="a", is_admin=False), 1, "live", "127.0.0.1")
    assert permitted({}, SimpleNamespace(id="a", is_admin=True), 1, "live", "127.0.0.1")


@pytest.mark.asyncio
@pytest.mark.parametrize("permissions,allowed", [
    (["live"], False), (["anpr"], False), (["playback"], True),
])
async def test_retained_event_images_require_playback(permissions, allowed):
    """A live grant cannot retrieve historical notification images."""
    from aiohttp import web

    user = SimpleNamespace(id="alice", is_admin=False)

    class Request(dict):
        remote = "203.0.113.1"
        headers = {}

    request = Request({explorer.KEY_HASS_USER: user})
    ex = SimpleNamespace(
        data={"policy": {"users": {"alice": {"rec:1": {"remote": permissions}}}}},
        snapshots=SimpleNamespace(get=lambda token: {"entry": "rec", "channel": 1, "image": b"jpeg"}),
        audit=Mock(),
    )
    view = explorer.ExplorerSnapshotView(ex)
    if allowed:
        response = await view.get(request, "token")
        assert response.body == b"jpeg"
        ex.audit.assert_called_once()
    else:
        with pytest.raises(web.HTTPForbidden):
            await view.get(request, "token")
        ex.audit.assert_not_called()


def test_policy_change_revokes_only_sessions_without_remaining_access():
    """Revocation also cancels searches with multiple camera scopes."""
    user = SimpleNamespace(id="alice", is_admin=False)
    admin = SimpleNamespace(id="admin", is_admin=True)
    ex = explorer.Explorer.__new__(explorer.Explorer)
    ex.data = {"policy": {"local_networks": ["192.168.1.0/24"], "users": {
        "alice": {"rec:1": {"local": ["live", "acuseek"], "remote": ["live"]}},
    }}}
    ex.search_jobs = SimpleNamespace(jobs={
        "allowed": {"user": user, "address": "192.168.1.5", "scopes": [("rec", 1, "acuseek")]},
        "revoked": {"user": user, "address": "192.168.1.5", "entry": "rec", "channel": 1,
                    "scopes": [("rec", 1, "acuseek"), ("rec", 2, "acuseek")]},
    }, remove=Mock())
    ex.active = {
        "live": {"user": user, "entry": "rec", "channel": 1, "kind": "live", "address": None},
        "playback": {"user": user, "entry": "rec", "channel": 1, "kind": "playback", "worker": "worker",
                     "purpose": "Review"},
        "admin": {"user": admin, "entry": "rec", "channel": 2, "kind": "live"},
    }
    ex.close_stream = Mock()
    ex.audit = Mock()
    ex.recheck_sessions()
    ex.search_jobs.remove.assert_called_once_with("revoked")
    ex.close_stream.assert_called_once_with("worker")
    assert set(ex.active) == {"live", "admin"}
    assert [call.args[1] for call in ex.audit.call_args_list] == ["search_revoked", "watch_revoked"]


@pytest.mark.parametrize("header", ["Forwarded", "X-Forwarded-For", "x-real-ip", "X-Forwarded-Proto"])
def test_forwarded_requests_never_receive_direct_network_permissions(header):
    policy = {"local_networks": ["192.168.1.0/24"], "users": {
        "alice": {"rec:1": {"local": ["playback"], "remote": ["live"]}}
    }}
    user = SimpleNamespace(id="alice", is_admin=False)
    direct = SimpleNamespace(remote="192.168.1.5", headers={})
    forwarded = SimpleNamespace(remote="192.168.1.5", headers={header: "203.0.113.1"})
    assert permitted(policy, user, 1, "playback", explorer.policy_address(direct), "rec")
    assert not permitted(policy, user, 1, "playback", explorer.policy_address(forwarded), "rec")
    assert permitted(policy, user, 1, "live", explorer.policy_address(forwarded), "rec")


def test_cloud_requests_never_receive_direct_network_permissions():
    request = SimpleNamespace(remote="192.168.1.5", headers={})
    token = explorer.cloud_remote.is_cloud_request.set(True)
    try:
        assert explorer.policy_address(request) is None
    finally:
        explorer.cloud_remote.is_cloud_request.reset(token)
    assert explorer.policy_address(request) == "192.168.1.5"


@pytest.mark.parametrize(("address", "onsite"), [
    ("192.168.1.5", True), ("192.168.1.10", False),
    ("::ffff:192.168.1.10", False), ("::ffff:192.168.1.5", True),
    ("2001:db8:1::5", True), ("2001:db8:1::10", False),
    ("203.0.113.1", False), (None, False),
])
def test_proxy_exclusions_override_local_networks(address, onsite):
    policy = {"local_networks": ["192.168.1.0/24", "2001:db8:1::/64"],
              "proxy_networks": ["192.168.1.10/32", "2001:db8:1::10/128"],
              "users": {"alice": {"rec:1": {"local": ["playback"], "remote": ["live"]}}}}
    user = SimpleNamespace(id="alice", is_admin=False)
    assert permitted(policy, user, 1, "playback", address, "rec") is onsite
    assert permitted(policy, user, 1, "live", address, "rec") is not onsite


def test_invalid_proxy_network_fails_closed():
    policy = {"local_networks": ["192.168.1.0/24"], "proxy_networks": ["invalid"],
              "users": {"alice": {"rec:1": {"local": ["playback"], "remote": []}}}}
    assert not permitted(policy, SimpleNamespace(id="alice", is_admin=False), 1, "playback", "192.168.1.5", "rec")


def test_event_history_uses_playback_permission_independently_of_intelligent_search():
    user = SimpleNamespace(id="alice", is_admin=False)
    policy = {"users": {"alice": {"rec:1": {"remote": ["playback"]}}}}
    for action in ("events", "viewer_events", "access_revision", "access_events", "access_frame"):
        assert permitted(policy, user, 1, explorer.ACTION_PERMISSIONS[action], "203.0.113.1", "rec")
        assert not permitted(policy, user, 2, explorer.ACTION_PERMISSIONS[action], "203.0.113.1", "rec")
    assert not permitted(policy, user, 1, explorer.ACTION_PERMISSIONS["capture"], "203.0.113.1", "rec")
    assert not permitted(policy, user, 1, explorer.ACTION_PERMISSIONS["search"], "203.0.113.1", "rec")


def test_buffered_seek_audit_checks_owner_permission_and_range():
    user = SimpleNamespace(id="alice", is_admin=False)
    start = parse_time("2026-01-01T12:00:00Z")
    end = parse_time("2026-01-01T12:10:00Z")
    session = {"user": user, "entry": "rec", "channel": 1, "kind": "playback",
               "playback_range": (start, end), "purpose": "Incident review"}
    ex = SimpleNamespace(active={"token": session}, audit=Mock(), data={"policy": {
        "local_networks": ["192.168.1.0/24"], "users": {
            "alice": {"rec:1": {"local": ["playback"], "remote": []}}}}})
    explorer.Explorer.record_seek(ex, user, "token", "192.168.1.5", "2026-01-01T12:03:00Z")
    assert session["position"] == "2026-01-01T12:03:00+00:00"
    ex.audit.assert_called_once_with(user, "watch_seek", "rec", 1,
                                     "2026-01-01T12:03:00+00:00 · Incident review",
                                     session=explorer.Explorer.session_audit(session))
    with pytest.raises(explorer.web.HTTPForbidden):
        explorer.Explorer.record_seek(ex, SimpleNamespace(id="bob", is_admin=True), "token",
                                      "192.168.1.5", start.isoformat())
    with pytest.raises(explorer.web.HTTPForbidden):
        explorer.Explorer.record_seek(ex, user, "token", "203.0.113.1", start.isoformat())
    with pytest.raises(ValueError):
        explorer.Explorer.record_seek(ex, user, "token", "192.168.1.5", end.isoformat())
    session["kind"] = "live"
    with pytest.raises(explorer.web.HTTPForbidden):
        explorer.Explorer.record_seek(ex, user, "token", "192.168.1.5", start.isoformat())
    assert ex.audit.call_count == 1


def test_reported_playback_position_stays_within_recording():
    session = {"kind": "playback", "playback_range": (parse_time("2026-01-01T12:00:00Z"),
                                                    parse_time("2026-01-01T12:10:00Z"))}
    explorer.Explorer.report_position(session, "2026-01-01T12:03:00Z")
    for invalid in (None, "bad", "2026-01-01T12:10:00Z", "2026-01-01T11:59:59Z", "2026-01-01T12:03:00"):
        explorer.Explorer.report_position(session, invalid)
        assert session["position"] == "2026-01-01T12:03:00+00:00"
    session["kind"] = "live"
    explorer.Explorer.report_position(session, "2026-01-01T12:04:00Z")
    assert session["position"] == "2026-01-01T12:03:00+00:00"


@pytest.mark.parametrize(("code", "message"), [
    ("lowPrivilege", "account lacks permission"),
    ("analysisEnginesAbnormaError", "abnormal analysis engine"),
])
async def test_recorder_search_errors_explain_device_failure(code, message):
    async def handler(request):
        return httpx.Response(403, json={"subStatusCode": code})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        with pytest.raises(explorer.DeviceSearchError, match=message):
            await explorer.json_request(device, "ContentMgmt/AsynSearchByTextTask", {})


def test_recording_search_and_xml_results():
    start = parse_time("2026-01-01T00:00:00Z")
    root = ET.fromstring(recording_query(2, start, start.replace(hour=1)))
    assert next(n.text for n in root.iter() if n.tag.endswith("trackID")) == "201"
    assert xml_items('<root><Plate><licensePlate>ABC</licensePlate></Plate></root>', "Plate") == [
        {"licensePlate": "ABC"}
    ]
    with pytest.raises(ValueError):
        parse_time("2026-01-01T00:00:00")


@pytest.mark.asyncio
async def test_recording_pages_reuse_search_id_and_count_raw_matches():
    start = parse_time("2026-01-01T00:00:00Z")
    end = start.replace(hour=1)
    first = '''<CMSearchResult xmlns="http://www.isapi.org/ver20/XMLSchema">
      <responseStatusStrg>MORE</responseStatusStrg><matchList>
      <searchMatchItem><playbackURI>rtsp://rec/Streaming/tracks/201</playbackURI></searchMatchItem>
      <searchMatchItem><playbackURI>rtsp://rec/Streaming/tracks/101</playbackURI></searchMatchItem>
      </matchList></CMSearchResult>'''
    last = first.replace("MORE", "OK")
    device = SimpleNamespace(request=AsyncMock(side_effect=[first, last]))
    rows, cursor = await explorer.recording_page(device, 2, start, end, {"offset": 0})
    assert len(rows) == 1 and cursor["offset"] == 2
    rows, final = await explorer.recording_page(device, 2, start, end, cursor)
    assert len(rows) == 1 and final is None
    requests = [ET.fromstring(call.kwargs["data"]) for call in device.request.await_args_list]
    fields = [{node.tag.rsplit("}", 1)[-1]: node.text for node in root.iter()} for root in requests]
    assert fields[0]["searchID"] == fields[1]["searchID"] == cursor["id"]
    assert [item["searchResultPostion"] for item in fields] == ["0", "2"]
    with pytest.raises(ValueError):
        await explorer.recording_page(device, 2, start, end, {"id": "bad", "offset": 1})


def test_recording_boundary_selects_following_segment():
    rows = [{"startTime": "2026-01-01T12:00:00Z", "endTime": "2026-01-01T12:01:00Z", "playbackURI": "old"},
            {"startTime": "2026-01-01T12:01:00Z", "endTime": "2026-01-01T12:02:00Z", "playbackURI": "new"}]
    assert explorer.select_recording(rows, "2026-01-01T12:01:00Z") == "new"
    assert explorer.select_recording(rows, "2026-01-01T12:02:00Z") is None


def test_presence_fails_closed():
    states = {"person.a": SimpleNamespace(state="not_home"), "person.b": SimpleNamespace(state="unknown")}
    hass = SimpleNamespace(states=SimpleNamespace(get=states.get))
    assert not all_away(hass, [])
    assert not all_away(hass, ["person.a", "person.b"])
    states["person.b"].state = "home"
    assert not all_away(hass, ["person.a", "person.b"])
    states["person.b"].state = "not_home"
    assert all_away(hass, ["person.a", "person.b"])


async def test_presence_notification_links_to_event_and_live_view():
    from urllib.parse import parse_qs, urlsplit
    from custom_components.hik_assistant.presence import setup_presence

    states = {"person.alice": SimpleNamespace(state="home")}
    listeners = []
    notify = AsyncMock()
    hass = SimpleNamespace(states=SimpleNamespace(get=states.get),
        bus=SimpleNamespace(async_listen=lambda name, fn: listeners.append(fn)),
        services=SimpleNamespace(async_call=notify))
    entry = SimpleNamespace(entry_id="rec", domain="hik_assistant",
        options={"presence_entities": ["person.alice"], "notify_service": "notify.mobile_app_phone"},
        async_on_unload=lambda _: None)
    device = SimpleNamespace(get_camera_by_id=lambda _: None)
    setup_presence(hass, entry, device)
    event = SimpleNamespace(data={"entry_id": "rec", "channel_id": 1, "camera_name": "Entrance",
        "event_id": "fielddetection", "time": "2026-01-01T12:00:00+00:00", "snapshot": "image-token"})
    await listeners[0](event)
    notify.assert_not_awaited()
    states["person.alice"].state = "not_home"
    await listeners[0](event)
    payload = notify.await_args.args[2]["data"]
    assert payload["image"].endswith("/snapshot/image-token")
    playback, live = payload["actions"]
    assert payload["url"] == payload["clickAction"] == playback["uri"]
    assert parse_qs(urlsplit(playback["uri"]).query)["time"] == [event.data["time"]]
    assert parse_qs(urlsplit(live["uri"]).query)["view"] == ["live"]


async def test_text_task_polls_and_releases(monkeypatch):
    request = AsyncMock(side_effect=[
        {"taskID": "task"}, {"runStatus": "completed", "progress": 100}, {"statusCode": 1}
    ])
    monkeypatch.setattr(explorer, "json_request", request)
    result = await explorer.text_search(object(), {"text": "vehicle"})
    assert result["progress"] == 100
    assert request.await_count == 3
    assert request.await_args_list[-1].args[1] == "ContentMgmt/DeleteAsynSearchByTextTask"


async def test_text_search_allows_slow_recorders(monkeypatch):
    """AcuSeek can take more than a minute to finish on the recorder."""
    request = AsyncMock(side_effect=[
        {"taskID": "slow"}, *[{"progress": 0}] * 75,
        {"runStatus": "completed", "progress": 100}, {},
    ])
    monkeypatch.setattr(explorer, "json_request", request)
    monkeypatch.setattr(explorer.asyncio, "sleep", AsyncMock())
    assert (await explorer.text_search(object(), {"text": "person"}))["progress"] == 100
    assert request.await_args_list[-1].args[1] == "ContentMgmt/DeleteAsynSearchByTextTask"


async def test_seek_capabilities_reads_consent_and_limits():
    async def handler(request):
        if "capabilities" in request.url.path:
            return httpx.Response(200, json={"AsynSearchByTextTaskCap": {
                "language": {"@opt": ["English"]}, "type": {"@opt": ["human"]},
                "channelList": {"@max": 8}, "text": {"@max": 128}}})
        if "analysisEngines" in request.url.path:
            return httpx.Response(200, content=b"<AnalysisEngineList><AnalysisEngine>"
                b"<mode>openSearch</mode><state>analyzing</state><ChannelInfoList>"
                b"<ChannelInfo><id>1</id></ChannelInfo></ChannelInfoList></AnalysisEngine>"
                b"</AnalysisEngineList>")
        if "AcuSeekInfo" in request.url.path:
            return httpx.Response(200, json={"version": "V10.20.10"})
        return httpx.Response(200, json={"authorizeState": "authorized"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        result = await explorer.seek_capabilities(device, 1)
    assert result == {"consent": "authorized", "version": "V10.20.10", "languages": ["English"], "types": ["human"],
                      "maxChannels": 8, "maxText": 128,
                      "engines": [{"mode": "openSearch", "state": "analyzing"}]}


async def test_seek_capabilities_reads_independent_endpoints_concurrently():
    import asyncio

    started = set()
    ready = asyncio.Event()

    async def handler(request):
        path = request.url.path
        started.add(path)
        if len(started) == 4:
            ready.set()
        await asyncio.wait_for(ready.wait(), 2)
        if "capabilities" in path:
            return httpx.Response(200, json={"AsynSearchByTextTaskCap": {}})
        if "AuthorizeParam" in path:
            return httpx.Response(403)
        if "AcuSeekInfo" in path:
            return httpx.Response(200, json={"version": "V1"})
        return httpx.Response(200, content=b"<AnalysisEngineList/>")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        result = await explorer.seek_capabilities(device, 1)
    assert len(started) == 4
    assert result["consent"] == "unavailable"
    assert result["version"] == "V1"


async def test_seek_channel_report_is_shared_and_scoped_to_recorder():
    calls = []
    async def handler(request):
        calls.append(request.url.path)
        await asyncio.sleep(0)
        return httpx.Response(200, json={"enabled": True, "channelList": [1, "2", "invalid"]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        service = SimpleNamespace(seek_channel_cache={})
        first, second = await asyncio.gather(explorer.cached_seek_channels(service, "rec", device),
                                             explorer.cached_seek_channels(service, "rec", device))
        assert first == second == {"enabled": True, "channels": {1, 2}}
        assert len(calls) == 1
        await explorer.cached_seek_channels(service, "other", device)
        assert len(calls) == 2


async def test_seek_channel_report_unavailable_does_not_hide_other_status():
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(403))) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        service = SimpleNamespace(seek_channel_cache={})
        assert await explorer.cached_seek_channels(service, "rec", device) is None


async def test_seek_limits_are_bounded_and_cached_per_recorder(monkeypatch):
    async def handler(request):
        return httpx.Response(200, json={"AsynSearchByTextTaskCap": {
            "channelList": {"@max": 4}, "text": {"@max": 80},
            "language": {"@opt": ["English", "French", "French", "../../bad", None]}}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        assert await explorer.seek_limits(device) == {"maxChannels": 4, "maxText": 80,
                                                     "languages": ["English", "French"]}
    fetch = AsyncMock(return_value={"maxChannels": 4, "maxText": 80})
    monkeypatch.setattr(explorer, "seek_limits", fetch)
    state = SimpleNamespace(seek_limit_cache={})
    assert await explorer.cached_seek_limits(state, "a", object()) == {"maxChannels": 4, "maxText": 80}
    await explorer.cached_seek_limits(state, "a", object())
    await explorer.cached_seek_limits(state, "b", object())
    assert fetch.await_count == 2


async def test_seek_examples_use_recorder_keys(monkeypatch):
    request = AsyncMock(return_value={"exampleList": [
        {"example": "Véhicule noir", "key": 3}, {"example": "invalid", "key": -1},
        {"example": "missing key"}]})
    monkeypatch.setattr(explorer, "json_request", request)
    assert await explorer.seek_examples(object(), "French") == [{"text": "Véhicule noir", "key": 3}]
    assert request.await_args.args[1:] == ("Intelligent/AcuSeek/SearchExampleKeyword", {"language": "French"})
    with pytest.raises(ValueError):
        await explorer.seek_examples(object(), "../../invalid")


def test_engine_states_are_scoped_to_channel():
    raw = b"<AnalysisEngineList><AnalysisEngine><mode>openSearch</mode><state>analyzing</state>" \
          b"<ChannelInfoList><ChannelInfo><id>1</id></ChannelInfo></ChannelInfoList>" \
          b"</AnalysisEngine></AnalysisEngineList>"
    assert explorer.analysis_engine_states(raw, 2) == []


def test_engine_overview_reports_unlinked_search_engine():
    raw = b"<AnalysisEngineList><AnalysisEngine><mode>openSearch</mode><state>analyzing</state>" \
          b"</AnalysisEngine><AnalysisEngine><mode>VMDHumanVehicle</mode><state>analyzing</state>" \
          b"<ChannelInfoList><ChannelInfo><id>1</id></ChannelInfo><ChannelInfo><id>1</id></ChannelInfo>" \
          b"</ChannelInfoList></AnalysisEngine></AnalysisEngineList>"
    assert explorer.analysis_engine_overview(raw) == [
        {"mode": "openSearch", "state": "analyzing", "linkedChannels": 0},
        {"mode": "VMDHumanVehicle", "state": "analyzing", "linkedChannels": 1},
    ]
    assert explorer.analysis_engine_states(raw, 1) == [{"mode": "VMDHumanVehicle", "state": "analyzing"}]


async def test_analysis_engines_unavailable_is_distinct_from_unassigned():
    async def handler(request):
        if request.url.host == "offline":
            return httpx.Response(503)
        return httpx.Response(200, content=b"<AnalysisEngineList/>")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/" + path)
        assert await explorer.analysis_engines(device, 1) == []
        device.get_isapi_url = lambda path: "http://offline/" + path
        assert await explorer.analysis_engines(device, 1) is None


@pytest.mark.parametrize(("response", "expected"), [
    (httpx.Response(200, json={"enable": False}), False),
    (httpx.Response(200, json={"enable": True}), True),
    (httpx.Response(403), None),
    (httpx.Response(200, json={"enable": "unknown"}), None),
])
async def test_stream_diagnostics_never_exposes_codes(response, expected):
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: response)) as client:
        stream = SimpleNamespace(id="101", codec="H.264", enabled=True)
        camera = SimpleNamespace(id=1, streams=[stream])
        entry = SimpleNamespace(options={"verification_code": "private", "camera_verification_codes": {"1": ""}})
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"), live_relays={},
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        result = await explorer.stream_diagnostics(device, entry, camera)
    assert result["encryptionEnabled"] is expected
    assert result["codeConfigured"] is False
    assert result["codeSource"] == "clear"
    assert result["streams"][0]["audio"] is None
    assert "private" not in str(result)


async def test_seek_model_error_is_actionable():
    async def handler(request):
        return httpx.Response(500, json={"subStatusCode": "deviceError", "errorCode": 805306369,
                                         "errorMsg": "get model data err!!!"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        with pytest.raises(explorer.DeviceSearchError, match="could not load AcuSeek model data"):
            await explorer.json_request(device, "ContentMgmt/AsynSearchByTextTask", {"text": "person"})


async def test_seek_model_error_includes_reported_engine_state(monkeypatch):
    monkeypatch.setattr(explorer, "json_request", AsyncMock(side_effect=explorer.AcuSeekModelError("Model data unavailable.")))
    monkeypatch.setattr(explorer, "seek_capabilities", AsyncMock(return_value={
        "consent": "authorized", "engines": [{"mode": "openSearch", "state": "analyzing"}]
    }))
    with pytest.raises(explorer.AcuSeekModelError, match=r"consent: authorized.*openSearch \(analyzing\)"):
        await explorer.text_search(object(), {"channelList": [1], "text": "person"})


async def test_seek_model_error_reports_unassigned_open_search(monkeypatch):
    monkeypatch.setattr(explorer, "json_request", AsyncMock(side_effect=explorer.AcuSeekModelError("Model unavailable.")))
    monkeypatch.setattr(explorer, "seek_capabilities", AsyncMock(return_value={
        "consent": "authorized", "engines": [],
        "engineOverview": [{"mode": "openSearch", "state": "analyzing", "linkedChannels": 0}],
    }))
    with pytest.raises(explorer.AcuSeekModelError, match="no channels linked to its open-search engine"):
        await explorer.text_search(object(), {"channelList": [1], "text": "person"})


async def test_seek_model_error_survives_unavailable_diagnostics(monkeypatch):
    monkeypatch.setattr(explorer, "json_request", AsyncMock(side_effect=explorer.AcuSeekModelError("Model data unavailable.")))
    monkeypatch.setattr(explorer, "seek_capabilities", AsyncMock(side_effect=ValueError()))
    with pytest.raises(explorer.AcuSeekModelError, match="Model data unavailable"):
        await explorer.text_search(object(), {"channelList": [1], "text": "person"})


async def test_engine_status_shares_recorder_request_across_channels():
    import asyncio

    calls = []
    raw = b"""<AnalysisEngineList><AnalysisEngine><mode>openSearch</mode>
      <state>analyzing</state><ChannelInfo><id>2</id></ChannelInfo>
      </AnalysisEngine></AnalysisEngineList>"""

    async def handler(request):
        calls.append(request.url.path)
        await asyncio.sleep(0)
        return httpx.Response(200, content=raw)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        cache = SimpleNamespace(engine_status_cache={})
        first, second = await asyncio.gather(
            explorer.cached_analysis_engines(cache, "rec", device, 1),
            explorer.cached_analysis_engines(cache, "rec", device, 2),
        )
        assert first["engines"] == []
        assert second["engines"] == [{"mode": "openSearch", "state": "analyzing"}]
        assert first["engineOverview"] == second["engineOverview"]
        await explorer.cached_analysis_engines(cache, "rec", device, 1)
        await explorer.cached_analysis_engines(cache, "other", device, 1)
    assert calls == ["/ISAPI/Intelligent/analysisEngines"] * 2


def test_engine_report_unavailable_on_invalid_document():
    assert explorer.engine_report(b"invalid XML", 1, overview=True) == {
        "engines": None, "engineOverview": None,
    }


async def test_recorder_error_with_successful_http_status_is_reported():
    async def handler(request):
        return httpx.Response(200, json={"statusCode": 6, "subStatusCode": "badParameters"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        with pytest.raises(explorer.DeviceSearchError, match="badParameters"):
            await explorer.json_request(device, "ContentMgmt/AsynSearchByTextTask", {})


async def test_cancelled_text_submission_releases_late_task(monkeypatch):
    import asyncio

    started, finish = asyncio.Event(), asyncio.Event()
    calls = []

    async def request(device, path, payload):
        calls.append((path, payload))
        if path == "ContentMgmt/AsynSearchByTextTask":
            started.set()
            await finish.wait()
            return {"taskID": "late-task"}
        return {}

    monkeypatch.setattr(explorer, "json_request", request)
    task = asyncio.create_task(explorer.text_search(object(), {"text": "person"}))
    await started.wait()
    task.cancel()
    await asyncio.sleep(0)
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert calls[-1] == ("ContentMgmt/DeleteAsynSearchByTextTask", {"taskID": "late-task"})


async def test_cancelled_picture_submission_releases_late_task():
    import asyncio

    started, finish = asyncio.Event(), asyncio.Event()
    calls = []

    async def handler(request):
        calls.append(request.method)
        if request.method == "POST":
            started.set()
            await finish.wait()
            return httpx.Response(200, json={"taskID": "late-picture"})
        assert request.url.params["taskID"] == "late-picture"
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        ref = {"image": b"\xff\xd8test", "target": {"type": "vehicle",
               "rect": {"x": 0, "y": 0, "width": 1000, "height": 1000}}}
        task = asyncio.create_task(explorer.picture_search(device, ref, [1],
            parse_time("2026-01-01T12:00:00Z"), parse_time("2026-01-01T13:00:00Z")))
        await started.wait()
        task.cancel()
        await asyncio.sleep(0)
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert calls == ["POST", "DELETE"]


async def test_failed_text_search_releases_task(monkeypatch):
    request = AsyncMock(side_effect=[{"taskID": "task1"}, {"runStatus": "failed"}, {}])
    monkeypatch.setattr(explorer, "json_request", request)
    with pytest.raises(explorer.DeviceSearchError, match="stopped the AcuSeek task"):
        await explorer.text_search(object(), {"text": "person"})
    assert request.await_args_list[-1].args[1:] == (
        "ContentMgmt/DeleteAsynSearchByTextTask", {"taskID": "task1"})


@pytest.mark.parametrize("task_id", [None, "", "../invalid", {}, []])
async def test_text_search_rejects_invalid_task_ids(monkeypatch, task_id):
    request = AsyncMock(return_value={"taskID": task_id})
    monkeypatch.setattr(explorer, "json_request", request)
    with pytest.raises(explorer.DeviceSearchError, match="did not start"):
        await explorer.text_search(object(), {"text": "person"})
    assert request.await_count == 1


async def test_text_search_collects_multiple_pages(monkeypatch):
    request = AsyncMock(side_effect=[
        {"taskID": "task"},
        {"runStatus": "completed", "totalMatches": 101, "matchResults": [{"channelID": 1}] * 100},
        {"matchResults": [{"channelID": 2}]},
        {},
    ])
    monkeypatch.setattr(explorer, "json_request", request)
    result = await explorer.text_search(object(), {"text": "person"})
    assert len(result["matchResults"]) == 101
    assert request.await_args_list[2].args[2]["searchResultPosition"] == 101


async def test_text_search_refetches_missing_first_page(monkeypatch):
    """Completion metadata can arrive before the recorder exposes its first page."""
    request = AsyncMock(side_effect=[
        {"taskID": "task"},
        {"runStatus": "completed", "totalMatches": 2},
        {"matchResults": [{"channelID": 1}, {"channelID": 2}]},
        {},
    ])
    monkeypatch.setattr(explorer, "json_request", request)
    result = await explorer.text_search(object(), {"text": "person"}, 80)
    assert result["matchResults"] == [{"channelID": 1}, {"channelID": 2}]
    assert not result.get("resultsIncomplete")
    assert request.await_args_list[2].args[2]["searchResultPosition"] == 1
    assert request.await_args_list[2].args[2]["similarity"] == 80
    assert request.await_args_list[-1].args[1] == "ContentMgmt/DeleteAsynSearchByTextTask"


async def test_text_search_reports_unavailable_first_page(monkeypatch):
    request = AsyncMock(side_effect=[{"taskID": "task"},
        {"runStatus": "completed", "totalMatches": 3, "matchResults": []}, {"matchResults": []}, {}])
    monkeypatch.setattr(explorer, "json_request", request)
    result = await explorer.text_search(object(), {"text": "person"})
    assert result["resultsIncomplete"] is True
    assert result["matchResults"] == []


@pytest.mark.parametrize("total,limited", [(5000, False), (5001, True)])
async def test_text_search_reports_result_limit(monkeypatch, total, limited):
    request = AsyncMock(side_effect=[{"taskID": "task"},
        {"runStatus": "completed", "totalMatches": total, "matchResults": [{"id": i} for i in range(100)]},
        *[{"matchResults": [{"id": i} for i in range(page * 100, (page + 1) * 100)]}
          for page in range(1, 50)], {}])
    monkeypatch.setattr(explorer, "json_request", request)
    result = await explorer.text_search(object(), {"text": "person"})
    assert result["resultLimitReached"] is limited
    assert result["resultLimit"] == 5000
    assert request.await_args_list[-2].args[2]["searchResultPosition"] == 4901


async def test_text_search_reports_missing_page(monkeypatch):
    request = AsyncMock(side_effect=[{"taskID": "task"},
        {"runStatus": "completed", "totalMatches": 201, "matchResults": [{"channelID": 1}]},
        {"matchResults": []}, {}])
    monkeypatch.setattr(explorer, "json_request", request)
    result = await explorer.text_search(object(), {"text": "person"})
    assert result["resultsIncomplete"] is True


async def test_text_search_stops_when_recorder_repeats_a_page(monkeypatch):
    rows = [{"id": i} for i in range(100)]
    request = AsyncMock(side_effect=[{"taskID": "task"},
        {"runStatus": "completed", "totalMatches": 300, "matchResults": rows},
        {"matchResults": rows}, {}])
    monkeypatch.setattr(explorer, "json_request", request)
    result = await explorer.text_search(object(), {"text": "person"})
    assert result["matchResults"] == rows
    assert result["resultsIncomplete"] is True
    assert request.await_args_list[-1].args[1] == "ContentMgmt/DeleteAsynSearchByTextTask"


async def test_text_search_forwards_similarity_to_each_page(monkeypatch):
    """Use the selected similarity consistently while polling and paging."""
    request = AsyncMock(side_effect=[{"taskID": "task"},
        {"runStatus": "completed", "totalMatches": 101, "matchResults": [{"channelID": 1}] * 100},
        {"matchResults": []}, {}])
    monkeypatch.setattr(explorer, "json_request", request)
    await explorer.text_search(object(), {"text": "vehicle"}, 85)
    assert request.await_args_list[1].args[2]["similarity"] == 85
    assert request.await_args_list[2].args[2]["similarity"] == 85


async def test_text_search_collects_short_recorder_pages(monkeypatch):
    request = AsyncMock(side_effect=[
        {"taskID": "task"},
        {"runStatus": "completed", "totalMatches": 5, "matchResults": [{"id": 1}, {"id": 2}]},
        {"matchResults": [{"id": 3}, {"id": 4}]},
        {"matchResults": [{"id": 5}]},
        {},
    ])
    monkeypatch.setattr(explorer, "json_request", request)
    result = await explorer.text_search(object(), {"text": "person"})
    assert [row["id"] for row in result["matchResults"]] == [1, 2, 3, 4, 5]
    assert [call.args[2]["searchResultPosition"] for call in request.await_args_list[1:4]] == [1, 3, 5]


def test_search_results_respect_selected_channels():
    result = {"matchResults": [{"channelID": "1"}, {"channelID": 2}, {"channelID": 3}]}
    assert explorer.restrict_search_results(result, {1, 3}) == {
        "matchResults": [{"channelID": "1"}, {"channelID": 3}]}


def test_picture_results_normalize_channel_and_type():
    result = explorer.normalize_search_rows({"targets": [
        {"channel": "2", "rect": {"x": 10}, "picUrl": "/picture?id=1"},
        {"monitorPointIndexCode": "3"}, {"picUrl": "/picture?id=2"},
    ]}, {2}, "face")
    assert result["targets"] == [{"channel": "2", "channelID": 2, "targetType": "face",
                                  "rect": {"x": 10}, "targetRect": {"x": 10},
                                  "picUrl": "/picture?id=1"}]


def test_encrypted_nal_round_trip():
    from aiohikvision.services.crypto import cipher_key
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from custom_components.hik_assistant.live_relay import H264Decryptor

    plain = b"\x65" + bytes(range(1, 48))
    cipher = Cipher(algorithms.AES(cipher_key("ABCDEF")), modes.ECB()).encryptor()
    wrapped = plain[:1] + cipher.update(plain) + cipher.finalize()
    assert H264Decryptor("ABCDEF").nal(wrapped) == plain


def test_encrypted_hevc_fragment_round_trip():
    from aiohikvision.services.crypto import cipher_key
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from custom_components.hik_assistant.live_relay import H265Decryptor

    header = bytes([19 << 1, 1])
    body = bytes(range(35))
    cipher = Cipher(algorithms.AES(cipher_key("ABCDEF")), modes.ECB()).encryptor()
    encrypted = cipher.update(body[:32]) + cipher.finalize() + body[32:]
    def packet(sequence, fragment, extension=False):
        rtp = bytes([0x90 if extension else 0x80, 96]) + sequence.to_bytes(2, "big") + b"12345678"
        if extension:
            rtp += b"\x40\x00\x00\x01abcd"
        rtp += bytes([49 << 1, 1]) + fragment
        return b"$\x00" + len(rtp).to_bytes(2, "big") + rtp
    decryptor = H265Decryptor("ABCDEF")
    first = packet(1, bytes([0x80 | 19]) + encrypted[:16], True)
    last = packet(2, bytes([0x40 | 19]) + encrypted[16:])
    assert decryptor.feed(first) == []
    frames = decryptor.feed(last)
    assert frames[0][-16:] + frames[1][-19:] == body
    cipher = Cipher(algorithms.AES(cipher_key("ABCDEF")), modes.ECB()).encryptor()
    wrapped = header + cipher.update(body[:32]) + cipher.finalize() + body[32:]
    assert decryptor.nal(wrapped) == header + body


async def test_transcode_relay_checks_token_and_streams(monkeypatch):
    from custom_components.hik_assistant.transcode import TranscodeRelay

    relay = TranscodeRelay("ffmpeg", "rtsp://127.0.0.1/source")
    reader = SimpleNamespace(readuntil=AsyncMock(return_value=b"GET /wrong HTTP/1.1\r\n\r\n"))
    writer = SimpleNamespace(write=Mock(), drain=AsyncMock(), close=Mock(), wait_closed=AsyncMock())
    process = SimpleNamespace(returncode=0, stdout=SimpleNamespace(read=AsyncMock(side_effect=[b"ts", b""])),
                              stderr=SimpleNamespace(read=AsyncMock(return_value=b"")))
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    await relay._accept(reader, writer)
    spawn.assert_not_awaited()
    reader.readuntil.return_value = f"GET /{relay.token} HTTP/1.1\r\n\r\n".encode()
    await relay._accept(reader, writer)
    assert spawn.await_args.args[0] == "ffmpeg"
    assert "-c:v" in spawn.await_args.args and "libx264" in spawn.await_args.args
    assert writer.write.call_args.args[0] == b"ts"


def test_playback_uses_recorder_and_requested_window():
    device = SimpleNamespace(device_info=SimpleNamespace(ip_address="192.0.2.10"),
                             rtsp_port_forced=554, username="user", password="p@ss")
    start = parse_time("2026-01-01T12:00:00Z")
    url = explorer.safe_rtsp(device, "rtsp://elsewhere/Streaming/tracks/101/?starttime=old",
                             start, start.replace(minute=1))
    assert "@192.0.2.10:554/" in url
    assert "starttime=20260101T120000Z" in url
    assert "endtime=20260101T120100Z" in url
    assert "elsewhere" not in url


@pytest.mark.parametrize("kind", ["human", "face", "vehicle"])
@pytest.mark.parametrize("binary", [False, True])
async def test_picture_search_uses_recorder_task_flow(kind, binary):
    import json
    calls = []
    endpoints = {"human": "/ISAPI/Intelligent/humanRecognition/searchByPic",
                 "face": "/ISAPI/SDT/Face/searchByPic",
                 "vehicle": "/ISAPI/Intelligent/vehicleRecognition/searchByPic/async"}
    fields = {"human": ("searchByPic", "picInfo"), "face": ("faceInfo", "faceImage"),
              "vehicle": ("vehicleInfo", "vehicleImage")}

    async def handler(request):
        calls.append((request.method, request.url.path))
        path = request.url.path
        if path.endswith("/humanModel"):
            return httpx.Response(400, json={"subStatusCode": "invalidContent"})
        if path == "/picture":
            return httpx.Response(404)
        if request.method == "POST" and path == endpoints[kind]:
            body = await request.aread()
            if kind == "human":
                if binary:
                    assert b'name="searchByPic"' in body and b'name="picInfo"' in body
                    assert b"recorded-jpeg" in body and b'"filePathType": "multipart"' in body
                else:
                    payload = json.loads(body)
                    assert payload["picInfo"] == {"filePathType": "URL", "filePath": "http://recorder/picture?id=1"}
                assert b"modelData" not in body
            elif kind == "face":
                if binary:
                    assert b'name="faceInfo"' in body and b'name="faceImage"' in body
                    assert b"recorded-jpeg" in body
                else:
                    payload = json.loads(body)
                    assert payload["picURL"] == "http://recorder/picture?id=1"
                    assert payload["similarityMin"] == 0
            elif binary:
                assert b"recorded-jpeg" in body
                for field in fields[kind]:
                    assert ('name="' + field + '"').encode() in body
            else:
                json.loads(body)
                assert b"http://recorder/picture?id=1" in body
            return httpx.Response(200, json={"taskID": "task1"})
        if request.method == "GET":
            assert path.endswith("/progress/task1" if kind == "vehicle" else "/progress")
            return httpx.Response(200, json={"progress": 100})
        if request.method == "POST":
            assert "/result" in path
            payload = json.loads(await request.aread())
            if kind == "vehicle":
                assert payload["similarity"] == 0.85
            if kind == "face":
                assert request.url.params["taskID"] == "task1"
                assert payload == {"taskID": "task1", "searchResultPosition": 0, "maxResults": 100,
                                   "similarity": 0.85, "similaritySortType": "reverse"}
            else:
                assert payload["taskID"] == "task1"
                if kind == "human":
                    assert payload["similarity"] == 0.85
            return httpx.Response(200, json={"targets" if kind == "face" else "targetInfo": [],
                                            "totalMatches": 0})
        assert request.method == "DELETE"
        assert request.url.params["taskID"] == "task1"
        return httpx.Response(200, json={"statusCode": 1})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(host="http://recorder", _session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        start = parse_time("2026-01-01T12:00:00Z")
        ref = {"target": {"type": kind}, **({"image": b"recorded-jpeg"} if binary else {"path": "/picture?id=1"})}
        result = await explorer.picture_search(device, ref, [1], start, start.replace(minute=1), 85)
    assert result["targetInfo"] == []
    assert calls[-1][0] == "DELETE"


async def test_face_search_reports_recorder_rejection():
    async def handler(request):
        assert request.url.path == "/ISAPI/SDT/Face/searchByPic"
        return httpx.Response(400, json={"subStatusCode": "analysisEnginesAbnormaError"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        start = parse_time("2026-01-01T12:00:00Z")
        with pytest.raises(explorer.DeviceSearchError, match="abnormal analysis engine"):
            await explorer.picture_search(device, {"image": b"jpeg", "target": {"type": "face"}},
                                          [1], start, start.replace(minute=1))


async def test_picture_search_collects_beyond_500_results():
    import json

    offsets = []
    async def handler(request):
        if request.url.path.endswith("/humanModel"):
            return httpx.Response(400, json={"subStatusCode": "invalidContent"})
        if request.method == "GET":
            return httpx.Response(200, json={"progress": 100})
        if request.method == "DELETE":
            return httpx.Response(200, json={"statusCode": 1})
        body = json.loads(await request.aread())
        if "searchResultPosition" not in body:
            return httpx.Response(200, json={"taskID": "task"})
        offset = body["searchResultPosition"]
        offsets.append(offset)
        return httpx.Response(200, json={"totalMatches": 501, "targetInfo": [
            {"channelID": 1, "index": i} for i in range(offset, min(offset + 100, 501))]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(host="http://recorder", _session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        start = parse_time("2026-01-01T12:00:00Z")
        result = await explorer.picture_search(device, {"path": "/picture?id=1", "target": {"type": "human"}},
                                               [1], start, start.replace(minute=1))
    assert offsets == [0, 100, 200, 300, 400, 500]
    assert len(result["targetInfo"]) == 501
    assert not result["resultLimitReached"]


@pytest.mark.parametrize("repeated", [False, True])
async def test_picture_search_handles_short_or_repeated_pages(repeated):
    offsets = []

    async def handler(request):
        if request.url.path.endswith("/humanModel"):
            return httpx.Response(400, json={"subStatusCode": "invalidContent"})
        if request.method == "POST" and request.url.path.endswith("/searchByPic"):
            return httpx.Response(200, json={"taskID": "task"})
        if request.method == "GET":
            return httpx.Response(200, json={"progress": 100})
        if request.method == "DELETE":
            return httpx.Response(200, json={"statusCode": 1})
        body = json.loads(await request.aread())
        if "searchResultPosition" not in body:
            return httpx.Response(200, json={"taskID": "task"})
        offset = body["searchResultPosition"]
        offsets.append(offset)
        start = 0 if repeated else offset
        return httpx.Response(200, json={"totalMatches": 5, "matchResults": [
            {"channelID": 1, "index": i} for i in range(start, min(start + 2, 5))]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(host="http://recorder", _session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        start = parse_time("2026-01-01T12:00:00Z")
        result = await explorer.picture_search(device, {"image": b"jpeg", "target": {"type": "human"}},
                                               [1], start, start.replace(minute=1))
    assert offsets == ([0, 2] if repeated else [0, 2, 4])
    assert len(result["targetInfo"]) == (2 if repeated else 5)
    assert bool(result.get("resultsIncomplete")) == repeated


async def test_indexed_person_picture_is_fetched_and_uploaded_for_search():
    import json

    calls = []

    async def handler(request):
        calls.append((request.method, request.url.path))
        assert request.headers["authorization"].startswith("Basic ")
        if request.url.path.endswith("/humanModel"):
            return httpx.Response(400, json={"subStatusCode": "invalidContent"})
        if request.url.path == "/picture":
            return httpx.Response(200, content=b"\xff\xd8test-picture")
        if request.url.path.endswith("/searchByPic"):
            body = await request.aread()
            assert b'name="searchByPic"' in body and b'name="picInfo"' in body
            assert b"\xff\xd8test-picture" in body
            return httpx.Response(200, json={"taskID": "task"})
        if request.url.path.endswith("/progress"):
            return httpx.Response(200, json={"progress": 100})
        if request.url.path.endswith("/result"):
            payload = json.loads(await request.aread())
            assert set(payload) == {"taskID", "searchResultPosition", "maxResults", "similarity", "similaritySortType"}
            return httpx.Response(200, json={"targetInfo": [], "totalMatches": 0})
        assert request.method == "DELETE"
        return httpx.Response(200, json={"statusCode": 1})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(host="http://recorder", _session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        start = parse_time("2026-01-01T12:00:00Z")
        await explorer.picture_search(device, {"path": "/picture?id=1", "target": {"type": "human"}},
                                      [1], start, start.replace(minute=1), 70)
    assert [path.rsplit("/", 1)[-1] for _, path in calls] == [
        "picture", "humanModel", "searchByPic", "progress", "result", "searchByPic"]


@pytest.mark.parametrize("path", ["https://other/picture", "//other/picture", "/etc/passwd"])
async def test_recorder_picture_rejects_external_paths(path):
    with pytest.raises(ValueError):
        await explorer.recorder_picture(object(), path)


async def test_recorder_picture_does_not_follow_redirects():
    calls = []

    async def handler(request):
        calls.append(request.url.host)
        return httpx.Response(302, headers={"location": "http://other/picture"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(host="http://recorder", _session=client, _auth_method=httpx.BasicAuth("a", "b"))
        with pytest.raises(httpx.HTTPError):
            await explorer.recorder_picture(device, "/picture?id=1")
    assert calls == ["recorder"]


async def test_person_search_reports_recorder_rejection():
    calls = []

    async def handler(request):
        calls.append(request.url.path)
        return httpx.Response(400, json={"statusCode": 4, "subStatusCode": "invalidContent"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        start = parse_time("2026-01-01T12:00:00Z")
        with pytest.raises(explorer.DeviceSearchError, match="Recorder rejected the image search"):
            await explorer.picture_search(device, {"image": b"picture", "target": {"type": "human"}},
                                          [1], start, start.replace(minute=1))
    assert calls == ["/ISAPI/Intelligent/humanModel", "/ISAPI/Intelligent/humanRecognition/searchByPic"]


@pytest.mark.parametrize("binary", [True, False])
async def test_human_search_uses_model_data_and_releases_task(binary):
    calls = []

    async def handler(request):
        path = request.url.path
        calls.append((request.method, path))
        if path == "/picture":
            return httpx.Response(404)
        if path.endswith("/humanModel"):
            body = await request.aread()
            if binary:
                assert b'name="humanModel"' in body and b"text/json" in body
                assert b'name="human"' in body and b"picture-data" in body
            else:
                assert json.loads(body)["URL"] == "http://recorder/picture?id=1"
            return httpx.Response(200, json={"statusCode": 1, "errorCode": 1, "modelData": "private-model"})
        if path.endswith("/capabilities"):
            return httpx.Response(200, json={"isSupportSync": False})
        if path.endswith("/searchByPic") and request.method == "POST":
            payload = json.loads(await request.aread())
            assert payload["modelData"] == "private-model" and payload["similarity"] == 0.75
            assert "picInfo" not in payload
            return httpx.Response(200, json={"taskID": "task"})
        if path.endswith("/progress"):
            return httpx.Response(200, json={"progress": 100})
        if path.endswith("/result"):
            return httpx.Response(200, json={"targetInfo": [], "totalMatches": 0})
        assert request.method == "DELETE"
        return httpx.Response(200, json={"statusCode": 1})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(host="http://recorder", _session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        start = parse_time("2026-01-01T12:00:00Z")
        ref = {"target": {"type": "human"}, **({"image": b"picture-data"} if binary else {"path": "/picture?id=1"})}
        result = await explorer.picture_search(device, ref, [1], start, start.replace(minute=1), 75)
    assert result["targetInfo"] == [] and calls[-1][0] == "DELETE"


async def test_human_search_uses_advertised_sync_mode():
    calls = []

    async def handler(request):
        path = request.url.path
        calls.append(path)
        if path.endswith("/humanModel"):
            return httpx.Response(200, json={"modelData": "private-model"})
        if path.endswith("/capabilities"):
            return httpx.Response(200, json={"isSupportSync": True})
        assert path.endswith("/searchByPic/sync")
        body = json.loads(await request.aread())
        assert body["modelData"] == "private-model" and body["similarity"] == 0.8
        assert body["choiceChannel"] == [{"channelID": "2"}]
        return httpx.Response(200, json={"targetInfo": [{"monitorPointIndexCode": "2"}], "totalMatches": 1})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        start = parse_time("2026-01-01T12:00:00Z")
        result = await explorer.picture_search(device, {"image": b"picture", "target": {"type": "human"}},
                                               [2], start, start.replace(minute=1), 80)
    assert len(calls) == 3 and result["targetInfo"][0]["monitorPointIndexCode"] == "2"
    assert not result["resultLimitReached"]


async def test_human_model_permission_failure_does_not_fall_back():
    calls = []

    async def handler(request):
        calls.append(request.url.path)
        return httpx.Response(403, json={"statusCode": 4, "subStatusCode": "invalidContent"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        start = parse_time("2026-01-01T12:00:00Z")
        with pytest.raises(explorer.DeviceSearchError):
            await explorer.picture_search(device, {"image": b"picture", "target": {"type": "human"}},
                                          [1], start, start.replace(minute=1))
    assert calls == ["/ISAPI/Intelligent/humanModel"]


def test_analysis_engine_error_takes_precedence_over_generic_timeout():
    response = httpx.Response(400, json={"subStatusCode": "analysisEnginesAbnormaError",
                                        "errorMsg": "get target info timeout"})
    with pytest.raises(explorer.DeviceSearchError, match="abnormal analysis engine"):
        explorer.image_search_json(response)


async def test_recorder_anpr_search_uses_event_index(monkeypatch):
    request = AsyncMock(return_value={"EventSearchResult": {
        "totalMatches": 1, "Targets": [{"alarmStartTime": "2026-01-01T12:00:00Z",
            "vehicleMatchResult": {"plateNo": "TEST123", "vehicleType": "car"},
            "pictureUrl": "http://recorder/picture?id=1"}]}})
    monkeypatch.setattr(explorer, "json_request", request)
    start = parse_time("2026-01-01T12:00:00Z")
    result = await explorer.recorder_plates(object(), 2, start, start.replace(minute=1))
    description = request.await_args.args[2]["EventSearchDescription"]
    assert description["eventType"] == "vehicleMatchResult"
    assert description["channels"] == [2]
    assert result[0]["licensePlate"] == "TEST123"
    assert result[0]["image"]["filePath"] == "/picture?id=1"


async def test_recorder_anpr_pagination_keeps_search_id_and_channel(monkeypatch):
    """Continue from the recorder's raw position, including filtered targets."""
    request = AsyncMock(side_effect=[
        {"EventSearchResult": {"totalMatches": 3, "Targets": [
            {"channel": 2, "vehicleMatchResult": {"plateNo": "FIRST"}},
            {"channel": 3, "vehicleMatchResult": {"plateNo": "OTHER"}},
        ]}},
        {"EventSearchResult": {"totalMatches": 3, "Targets": [
            {"channel": 2, "vehicleMatchResult": {"plateNo": "LAST"}},
        ]}},
    ])
    monkeypatch.setattr(explorer, "json_request", request)
    start = parse_time("2026-01-01T12:00:00Z")
    end = start.replace(minute=1)
    first, page = await explorer.recorder_plates(object(), 2, start, end, {})
    assert [p["licensePlate"] for p in first] == ["FIRST"]
    assert page["offset"] == 2
    last, next_page = await explorer.recorder_plates(object(), 2, start, end, page)
    assert [p["licensePlate"] for p in last] == ["LAST"]
    assert next_page is None
    descriptions = [call.args[2]["EventSearchDescription"] for call in request.await_args_list]
    assert descriptions[0]["searchID"] == descriptions[1]["searchID"] == page["id"]
    assert descriptions[1]["searchResultPosition"] == 2


async def test_plate_history_reports_channel_fallback(monkeypatch):
    monkeypatch.setattr(explorer, "recorder_plates", AsyncMock(side_effect=explorer.DeviceSearchError("denied")))
    device = SimpleNamespace(request=AsyncMock(return_value="<Plates><Plate><plateNo>TEST</plateNo></Plate></Plates>"))
    start = parse_time("2026-01-01T12:00:00Z")
    rows, page, warning = await explorer.plate_history(device, 2, start, start.replace(minute=1))
    assert rows == [{"plateNo": "TEST"}]
    assert page is None and "channel history only" in warning
    assert device.request.await_args.args[1] == "Traffic/channels/2/vehicleDetect/plates"


async def test_plate_history_initial_page_can_use_channel_fallback(monkeypatch):
    monkeypatch.setattr(explorer, "recorder_plates", AsyncMock(side_effect=explorer.DeviceSearchError("denied")))
    device = SimpleNamespace(request=AsyncMock(return_value="<Plates><Plate><plateNo>TEST</plateNo></Plate></Plates>"))
    start = parse_time("2026-01-01T12:00:00Z")
    rows, page, warning = await explorer.plate_history(device, 2, start, start.replace(minute=1), {"offset": 0})
    assert rows == [{"plateNo": "TEST"}]
    assert page is None and "channel history only" in warning


async def test_plate_history_reports_vehicle_records_without_plate_numbers(monkeypatch):
    monkeypatch.setattr(explorer, "json_request", AsyncMock(return_value={"EventSearchResult": {
        "totalMatches": 2, "Targets": [
            {"channel": 2, "vehicleMatchResult": {"plateNo": ""}},
            {"channel": 2, "vehicleMatchResult": {"plateNo": "TEST"}},
        ]}}))
    start = parse_time("2026-01-01T12:00:00Z")
    rows, page, warning = await explorer.plate_history(object(), 2, start, start.replace(minute=1))
    assert [row["licensePlate"] for row in rows] == ["TEST"]
    assert page is None and "without plate numbers" in warning


async def test_plate_history_reports_both_sources_unavailable(monkeypatch):
    monkeypatch.setattr(explorer, "recorder_plates", AsyncMock(side_effect=explorer.DeviceSearchError("denied")))
    device = SimpleNamespace(request=AsyncMock(side_effect=OSError()))
    start = parse_time("2026-01-01T12:00:00Z")
    with pytest.raises(explorer.DeviceSearchError, match="could not search ANPR history"):
        await explorer.plate_history(device, 2, start, start.replace(minute=1))
    with pytest.raises(explorer.DeviceSearchError, match="denied"):
        await explorer.plate_history(device, 2, start, start.replace(minute=1), {"offset": 100})
    assert device.request.await_count == 1


async def test_retained_plate_alerts_are_scoped_and_do_not_wait_for_recorder(monkeypatch):
    device = SimpleNamespace(get_camera_by_id=lambda channel: object())
    config = SimpleNamespace(entry_id="rec", domain="hik_assistant", runtime_data=device)
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=lambda entry: config))
    ex = SimpleNamespace(hass=hass, data={"policy": {}, "marks": {"rec:2": {"abc": "Visitor"}}, "audit": [],
        "plates": [{"entry_id": "rec", "channel_id": 2, "plate": "ABC", "time": "2026-01-01T12:00:00Z"},
                   {"entry_id": "rec", "channel_id": 3, "plate": "OTHER", "time": "2026-01-01T12:00:00Z"}]},
        plate_pages={}, foreground_searches={}, audit=Mock(), attach_images=Mock())
    history = AsyncMock()
    monkeypatch.setattr(explorer, "plate_history", history)
    monkeypatch.setattr(explorer, "permitted", lambda *args: True)

    class Request(dict):
        remote = "127.0.0.1"

        async def json(self):
            return {"action": "plates", "entry": "rec", "channel": 2, "retainedOnly": True,
                    "start": "2026-01-01T11:00:00Z", "end": "2026-01-01T13:00:00Z"}

    user = SimpleNamespace(id="alice", name="Alice", is_admin=False)
    response = await explorer.ExplorerView(ex).post(Request({explorer.KEY_HASS_USER: user}))
    assert response.status == 200
    assert json.loads(response.body)["result"] == [{"licensePlate": "ABC", "picTime": "2026-01-01T12:00:00Z",
                                                  "label": "Visitor", "snapshotToken": None}]
    history.assert_not_awaited()
    monkeypatch.setattr(explorer, "permitted", lambda *args: False)
    with pytest.raises(explorer.web.HTTPForbidden):
        await explorer.ExplorerView(ex).post(Request({explorer.KEY_HASS_USER: user}))


def test_plate_events_merge_alert_and_recorder_images():
    events = explorer.merge_plate_events([
        {"licensePlate": " Ab123 ", "picTime": "2026-01-01T12:00:00Z", "snapshotToken": "token"},
        {"plateNo": "AB123", "captureTime": "2026-01-01T13:00:00+01:00", "image": {"filePath": "/picture"}},
        {"plateNo": "AB123", "captureTime": "2026-01-01T12:00:01Z"},
        {"plateNo": "AB123"}, {"plateNo": "AB123"},
    ])
    assert len(events) == 4
    assert events[0]["snapshotToken"] == "token"
    assert events[0]["image"]["filePath"] == "/picture"


async def test_indexed_events_only_returns_selected_channel_and_times(monkeypatch):
    request = AsyncMock(return_value={"EventSearchResult": {"totalMatches": 3, "Targets": [
        {"channel": 1, "alarmStartTime": "2026-01-01T12:00:00Z", "eventType": "peopleDetection",
         "privateField": "not returned"},
        {"channel": 2, "alarmStartTime": "2026-01-01T12:00:00Z", "eventType": "vehicleDetection"},
        {"channel": 1, "alarmStartTime": "2025-01-01T12:00:00Z", "eventType": "VMD"},
    ]}})
    monkeypatch.setattr(explorer, "json_request", request)
    start = parse_time("2026-01-01T11:59:00Z")
    result = await explorer.indexed_events(object(), 1, start, start.replace(hour=12, minute=1))
    assert result == [{"time": "2026-01-01T12:00:00+00:00", "type": "peopleDetection"}]
    assert request.await_args.args[2]["EventSearchDescription"]["eventType"] == "all"


async def test_indexed_event_pages_keep_search_id_and_advance(monkeypatch):
    descriptions = []

    async def record_request(device, endpoint, payload):
        descriptions.append(dict(payload["EventSearchDescription"]))
        return {"EventSearchResult": {"totalMatches": 3, "Targets": [
            {"channel": 1, "alarmStartTime": "2026-01-01T12:00:00Z", "eventType": "VMD"},
        ]}}

    request = AsyncMock(side_effect=record_request)
    monkeypatch.setattr(explorer, "json_request", request)
    start = parse_time("2026-01-01T11:59:00Z")
    end = start.replace(hour=12, minute=1)
    events, page = await explorer.indexed_events(object(), 1, start, end, 1, {"offset": 0})
    assert len(events) == 1 and page["offset"] == 1
    _, next_page = await explorer.indexed_events(object(), 1, start, end, 1, page)
    description = descriptions[-1]
    assert description["searchID"] == page["id"]
    assert description["searchResultPosition"] == 1 and next_page["offset"] == 2
    _, final = await explorer.indexed_events(object(), 1, start, end, 1, next_page)
    assert final is None


async def test_indexed_event_images_become_scoped_search_references(monkeypatch):
    request = AsyncMock(return_value={"EventSearchResult": {"totalMatches": 1, "Targets": [{
        "channel": 1, "alarmStartTime": "2026-01-01T12:00:00Z", "eventType": "peopleDetection",
        "pictureUrl": "http://recorder/picture?id=123",
    }]}})
    monkeypatch.setattr(explorer, "json_request", request)
    monkeypatch.setattr(explorer, "Store", Mock())
    start = parse_time("2026-01-01T11:59:00Z")
    events = await explorer.indexed_events(object(), 1, start, start.replace(hour=12, minute=1))
    ex = explorer.Explorer(None)
    user = SimpleNamespace(id="alice")
    ex.attach_images(events, user, "rec", 1, "acusearch", require_playback=True)
    token = events[0]["image"]["previewToken"]
    assert ex.images[token]["path"] == "/picture?id=123"
    assert ex.images[token]["target"]["type"] == "human"
    assert ex.images[token]["requires_playback"]


def test_human_search_result_hides_recorder_image_urls(monkeypatch):
    monkeypatch.setattr(explorer, "Store", Mock())
    ex = explorer.Explorer(None)
    row = {"channelID": 2, "targetType": "human", "picUrl": "http://recorder/picture?id=full",
           "subPicUrl": "http://recorder/picture?id=small"}
    ex.attach_images([row], SimpleNamespace(id="alice"), "rec", 2, "acusearch", allowed_channels={2})
    assert "picUrl" not in row and "subPicUrl" not in row
    assert ex.images[row["previewToken"]]["path"] == "/picture?id=full"


def test_recorded_frame_rectangle_and_storage_are_bounded(monkeypatch):
    from custom_components.hik_assistant.event_frames import normalized_rect

    assert normalized_rect({"x": 10, "y": 20, "width": 100, "height": 200})["width"] == 100
    with pytest.raises(ValueError):
        normalized_rect({"x": 900, "y": 0, "width": 200, "height": 1})
    monkeypatch.setattr(explorer, "Store", Mock())
    ex = explorer.Explorer(None)
    user = SimpleNamespace(id="alice")
    for _ in range(35):
        token = ex.captured_image(b"jpeg", user, "rec", 1, "human")
    assert len(ex.images) == 32
    assert ex.images[token]["user"] == "alice"
    assert ex.images[token]["permission"] == "acusearch"


def test_watch_activity_records_purpose_and_start_time(monkeypatch):
    monkeypatch.setattr(explorer, "Store", Mock())
    monkeypatch.setattr("homeassistant.helpers.event.async_call_later", Mock())
    ex = explorer.Explorer(None)
    ex.audit = Mock()
    user = SimpleNamespace(id="alice", name="Alice", is_admin=True)
    token = ex.watch(user, "rec", 1, "playback", object(), "Incident review")
    session = ex.active[token]
    assert session["purpose"] == "Incident review"
    assert parse_time(session["started_at"]).tzinfo is not None
    assert "Incident review" in explorer.Explorer.watch_detail(session)
    assert ex.audit.call_args.args[-1] == "playback · Incident review"


def test_watch_rechecks_policy_after_recorder_startup(monkeypatch):
    monkeypatch.setattr(explorer, "Store", Mock())
    ex = explorer.Explorer(None)
    user = SimpleNamespace(id="alice", is_admin=False)
    ex.data = {"policy": {"users": {"alice": {"rec:1": {"remote": ["live"]}}}}}
    ex.close_stream = Mock()
    ex.audit = Mock()
    worker = object()
    ex.data["policy"]["users"]["alice"]["rec:1"]["remote"] = []
    with pytest.raises(explorer.web.HTTPForbidden):
        ex.watch(user, "rec", 1, "live", worker)
    ex.close_stream.assert_called_once_with(worker)
    ex.audit.assert_not_called()
    assert not ex.active


async def test_denied_heartbeat_immediately_closes_session(monkeypatch):
    monkeypatch.setattr(explorer, "Store", Mock())
    monkeypatch.setattr("homeassistant.helpers.event.async_call_later", Mock())
    ex = explorer.Explorer(None)
    user = SimpleNamespace(id="alice", name="Alice", is_admin=False)
    ex.data = {"policy": {"users": {"alice": {"rec:1": {"remote": ["live"]}}}}}
    ex.audit, ex.close_stream = Mock(), Mock()
    worker = object()
    token = ex.watch(user, "rec", 1, "live", worker)
    ex.data["policy"]["users"]["alice"]["rec:1"]["remote"] = []

    class Request(dict):
        remote = "192.0.2.1"
        headers = {}

        async def json(self):
            return {"action": "heartbeat", "token": token, "playing": True}

    with pytest.raises(explorer.web.HTTPForbidden):
        await explorer.ExplorerView(ex).post(Request({explorer.KEY_HASS_USER: user}))
    assert token not in ex.active
    ex.close_stream.assert_called_once_with(worker)
    assert ex.audit.call_args.args[1] == "watch_revoked"


def test_watch_activity_excludes_paused_time(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(explorer, "monotonic", lambda: clock[0])
    monkeypatch.setattr(explorer, "Store", Mock())
    monkeypatch.setattr("homeassistant.helpers.event.async_call_later", Mock())
    ex = explorer.Explorer(None)
    ex.audit = Mock()
    user = SimpleNamespace(id="alice", name="Alice", is_admin=True)
    token = ex.watch(user, "rec", 1, "playback", object(), "Incident review")
    session = ex.active[token]
    ex.watch_activity(session, True)
    clock[0] = 110
    ex.watch_activity(session, False)
    clock[0] = 170
    ex.watch_activity(session, True)
    clock[0] = 175
    assert explorer.Explorer.watch_detail(session).endswith("15s viewed")
    ex.watch_activity(session, False)
    ex.watch_activity(session, False)
    assert [call.args[1] for call in ex.audit.call_args_list] == [
        "watch_start", "watch_resume", "watch_pause", "watch_resume", "watch_pause"]


def test_viewing_audit_correlates_sessions_and_caps_timeout_at_last_observation(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(explorer, "monotonic", lambda: clock[0])
    monkeypatch.setattr(explorer, "Store", Mock())
    monkeypatch.setattr("homeassistant.helpers.event.async_call_later", Mock())
    ex = explorer.Explorer(None)
    ex.audit = Mock()
    ex.close_stream = Mock()
    user = SimpleNamespace(id="alice", name="Alice", is_admin=True)
    token = ex.watch(user, "rec", 1, "live", object(), "Monitoring")
    session = ex.active[token]
    ex.watch_activity(session, True)
    clock[0] = 110
    session["seen"] = clock[0]
    clock[0] = 145
    ex.prune()
    records = [call.kwargs["session"] for call in ex.audit.call_args_list]
    assert len({r["id"] for r in records}) == 1
    assert records[0]["id"] != token
    assert records[-1]["reason"] == "heartbeat_timeout"
    assert records[-1]["viewed_seconds"] == 10
    assert (parse_time(records[-1]["observed_until"]) -
            parse_time(records[-1]["started"])).total_seconds() == 10
    assert not ex.active
    ex.close_stream.assert_called_once()


def test_recording_activity_identifies_media_range(monkeypatch):
    monkeypatch.setattr(explorer, "Store", Mock())
    monkeypatch.setattr("homeassistant.helpers.event.async_call_later", Mock())
    ex = explorer.Explorer(None)
    ex.audit = Mock()
    token = ex.watch(SimpleNamespace(id="alice", is_admin=True), "rec", 1, "playback", object(),
                     "Incident review", "12:00–12:01")
    assert "12:00–12:01" in ex.audit.call_args.args[-1]
    assert "12:00–12:01" in ex.watch_detail(ex.active[token])


def test_activity_history_search_pagination_and_retention(monkeypatch):
    monkeypatch.setattr(explorer, "Store", Mock())
    ex = explorer.Explorer(None)
    ex.save = Mock()
    ex.data = {"policy": {"audit_limit": 1000}, "audit": [
        {"name": "Alice" if i % 2 else "Bob", "detail": str(i)} for i in range(1000)]}
    ex.audit(SimpleNamespace(id="alice", name="Alice"), "seek", "rec", 1, "gate")
    assert len(ex.data["audit"]) == 1000
    assert ex.data["audit"][-1]["action"] == "seek"
    page = ex.audit_page("alice", 100, 100)
    assert page["total"] == 501
    assert len(page["records"]) == 100
    assert all(r["name"] == "Alice" for r in page["records"])
    assert ex.audit_page("gate", 0, 10)["total"] == 1


def test_activity_unfiltered_pages_only_slice_requested_records(monkeypatch):
    class AuditRecords(list):
        def __reversed__(self):
            raise AssertionError("Unfiltered pages should not scan the history")

    monkeypatch.setattr(explorer, "Store", Mock())
    ex = explorer.Explorer(None)
    ex.data = {"audit": AuditRecords(range(100000))}
    assert ex.audit_page("", 100, 3) == {"records": [99899, 99898, 99897], "total": 100000}
    assert ex.audit_page("", 100001, 3) == {"records": [], "total": 100000}


def test_search_audit_preserves_query_and_range_beyond_display_summary(monkeypatch):
    monkeypatch.setattr(explorer, "Store", Mock())
    ex = explorer.Explorer(None)
    ex.save = Mock()
    ex.data = {"policy": {}, "audit": []}
    start = parse_time("2026-01-01T12:00:00Z")
    end = parse_time("2026-01-01T13:00:00Z")
    search = explorer.search_audit("seek", {"text": "red delivery van", "purpose": "Gate review"},
                                   start, end, [1, 2])
    user = SimpleNamespace(id="alice", name="Alice")
    for channel in (1, 2):
        ex.audit(user, "seek", "rec", channel, "x" * 300, search=search)
    assert ex.audit_page("red delivery van", 0, 10)["total"] == 2
    assert ex.data["audit"][0]["search"]["id"] == ex.data["audit"][1]["search"]["id"]
    assert ex.data["audit"][0]["search"]["start"] == start.isoformat()
    assert ex.data["audit"][0]["search"]["purpose"] == "Gate review"
    plate = explorer.search_audit("plates", {"plate": "AB12 CDE"}, start, end, [1])
    assert plate["plate"] == "AB12 CDE"
    target = explorer.search_audit("search", {}, start, end, [1], {"target": {
        "type": "human", "imageUUID": "image-id"}})
    assert target["target_id"] == "image-id"


def test_image_search_audit_retains_source_and_crop_without_image_data(monkeypatch):
    monkeypatch.setattr(explorer, "Store", Mock())
    ex = explorer.Explorer(None)
    user = SimpleNamespace(id="alice")
    stamp = "2026-01-01T12:30:00+00:00"
    token = ex.captured_image(b"private-jpeg", user, "rec", 2, "human", stamp)
    ref = {**ex.images[token], "target": {**ex.images[token]["target"],
           "rect": {"x": 10, "y": 20, "width": 100, "height": 200}}}
    start, end = parse_time("2026-01-01T12:00:00Z"), parse_time("2026-01-01T13:00:00Z")
    record = explorer.search_audit("search", {"similarity": 75, "imageToken": token}, start, end, [1], ref)
    assert record["source_entry"] == "rec" and record["source_channel"] == 2
    assert record["source_time"] == stamp and record["similarity"] == 75
    assert record["target_rect"] == ref["target"]["rect"]
    assert token not in json.dumps(record) and "private-jpeg" not in json.dumps(record)
    assert explorer.search_audit("seek", {"type": "vehicle"}, start, end, [1])["target_type"] == "vehicle"


async def test_picture_search_reports_device_error_and_cleans_up():
    calls = []
    async def handler(request):
        calls.append(request.method)
        if request.url.path.endswith("/humanModel"):
            return httpx.Response(400, json={"subStatusCode": "invalidContent"})
        if request.method == "POST" and request.url.path.endswith("searchByPic"):
            return httpx.Response(200, json={"taskID": "task1"})
        if request.method == "GET":
            return httpx.Response(400, json={"subStatusCode": "lowPrivilege"})
        return httpx.Response(200, json={"statusCode": 1})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        start = parse_time("2026-01-01T12:00:00Z")
        with pytest.raises(explorer.DeviceSearchError):
            await explorer.picture_search(device, {"image": b"jpeg", "target": {"type": "human"}},
                                          [1], start, start.replace(minute=1))
    assert calls == ["POST", "POST", "GET", "DELETE"]


async def test_live_workers_are_shared_until_last_viewer_leaves():
    from types import SimpleNamespace

    ex = explorer.Explorer.__new__(explorer.Explorer)
    ex.live_workers, ex.live_worker_locks, ex.active, ex.stream_relays = {}, {}, {}, {}
    ex.entry_generations = {}
    # A real stream worker is hashable.
    worker = Mock()
    ex.streams = {worker}
    ex.play = AsyncMock(return_value=worker)
    device = SimpleNamespace(async_stream_source=AsyncMock(return_value="source"))
    entry = SimpleNamespace(entry_id="rec")
    stream = SimpleNamespace(id=101, audio=True)
    first, second = await asyncio.gather(ex.live_worker(entry, device, 1, stream, False),
                                         ex.live_worker(entry, device, 1, stream, False))
    assert first is second is worker
    device.async_stream_source.assert_awaited_once()
    ex.play.assert_awaited_once_with("source", transcode=False, audio=True)
    tasks = []
    ex.hass = SimpleNamespace(async_create_task=lambda coro: tasks.append(asyncio.create_task(coro)), data={})
    worker.stop = AsyncMock()
    worker.dynamic_stream_settings = SimpleNamespace(preload_stream=True)
    ex.active = {"a": {"worker": worker}, "b": {"worker": worker}}
    del ex.active["a"]
    ex.close_stream(worker)
    assert not tasks and ex.live_workers
    del ex.active["b"]
    ex.close_stream(worker)
    await asyncio.gather(*tasks)
    worker.stop.assert_awaited_once()
    assert not ex.live_workers and not ex.streams


@pytest.mark.parametrize("audio,convert_audio", [(None, True), (True, True), (False, False)])
async def test_live_worker_preserves_optional_audio(audio, convert_audio):
    from types import SimpleNamespace

    ex = explorer.Explorer.__new__(explorer.Explorer)
    ex.entry_generations, ex.live_worker_locks, ex.live_workers = {}, {}, {}
    ex.play = AsyncMock(return_value=Mock())
    device = SimpleNamespace(async_stream_source=AsyncMock(return_value="source"))
    await ex.live_worker(SimpleNamespace(entry_id="rec"), device, 1,
                         SimpleNamespace(id=101, audio=audio), False)
    ex.play.assert_awaited_once_with("source", transcode=False, audio=convert_audio)


async def test_live_worker_opened_after_unload_is_closed():
    ex = explorer.Explorer.__new__(explorer.Explorer)
    ex.entry_generations, ex.live_worker_locks, ex.live_workers = {}, {}, {}
    started, resume = asyncio.Event(), asyncio.Event()
    worker = Mock()

    async def play(*args, **kwargs):
        started.set()
        await resume.wait()
        return worker

    ex.play = play
    ex.close_stream = Mock()
    device = SimpleNamespace(async_stream_source=AsyncMock(return_value="source"))
    task = asyncio.create_task(ex.live_worker(SimpleNamespace(entry_id="rec"), device, 1,
                                              SimpleNamespace(id=101), False))
    await started.wait()
    ex.entry_generations["rec"] = 1
    resume.set()
    with pytest.raises(ValueError, match="unloaded"):
        await task
    ex.close_stream.assert_called_once_with(worker)
    assert not ex.live_workers


async def test_camera_preview_is_shared_and_refreshed_in_background(monkeypatch):
    from types import SimpleNamespace
    clock = [100.0]
    monkeypatch.setattr(explorer, "monotonic", lambda: clock[0])
    fetch = AsyncMock(return_value=b"\xff\xd8image")
    camera = SimpleNamespace(streams=["substream"])
    device = SimpleNamespace(get_camera_by_id=lambda _: camera, get_camera_image=fetch)
    entry = SimpleNamespace(entry_id="rec", runtime_data=device)
    ex = explorer.Explorer.__new__(explorer.Explorer)
    ex.preview_cache, ex.preview_locks, ex.ptz_locks = {}, {}, {}
    ex.preview_tasks, ex.preview_retry = {}, {}
    ex.preview_limit = asyncio.Semaphore(2)
    ex.live_previews, ex.live_preview_locks = {}, {}
    first, second = await asyncio.gather(ex.preview(entry, 1), ex.preview(entry, 1))
    assert first == second and fetch.await_count == 1
    clock[0] += explorer.PREVIEW_INTERVAL
    fetch.return_value = b"\xff\xd8new image"
    assert await ex.preview(entry, 1) == first
    task = ex.preview_tasks[("rec", 1)]
    assert await ex.preview(entry, 1) == first
    await task
    assert fetch.await_count == 2
    assert (await ex.preview(entry, 1))[0] == b"\xff\xd8new image"
    ex.clear_previews("rec")
    assert not ex.preview_cache and not ex.preview_locks


async def test_live_snapshots_are_fresh_and_shared(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(explorer, "monotonic", lambda: clock[0])
    fetch = AsyncMock(return_value=b"\xff\xd8image")
    camera = SimpleNamespace(streams=["main", "sub"])
    device = SimpleNamespace(get_camera_by_id=lambda _: camera, get_camera_image=fetch)
    entry = SimpleNamespace(entry_id="rec", runtime_data=device)
    ex = explorer.Explorer.__new__(explorer.Explorer)
    ex.live_previews, ex.live_preview_locks = {}, {}
    first, second = await asyncio.gather(ex.live_snapshot(entry, 1), ex.live_snapshot(entry, 1))
    assert first == second and fetch.await_count == 1
    fetch.assert_awaited_once_with("sub", 1280, 720)
    clock[0] += 3
    await ex.live_snapshot(entry, 1)
    assert fetch.await_count == 2


async def test_joystick_stop_expiry_stale_requests_and_session_ownership():
    device = SimpleNamespace(request=AsyncMock(return_value="<ok/>"))
    user = SimpleNamespace(id="viewer")
    lock = asyncio.Lock()
    session = {"user": user, "entry": "nvr", "channel": 1, "kind": "live"}
    ex = SimpleNamespace(active={"live": session}, audit=Mock(), ptz_drives={},
                         hass=SimpleNamespace(async_create_task=asyncio.create_task))

    async def send(seq, pan, tilt, begin=False, viewer=user):
        await explorer.drive_ptz(ex, device, "nvr", 1, viewer, {
            "token": "live", "sequence": seq, "pan": pan, "tilt": tilt, "begin": begin}, lock)

    with pytest.raises(explorer.web.HTTPForbidden):
        await send(1, 5, 12, True, SimpleNamespace(id="another"))
    with pytest.raises(ValueError):
        await send(1, 41, 0, True)
    await send(1, 5, 12, True)
    await asyncio.sleep(0)
    await send(2, 5, 12)
    assert device.request.await_count == 1
    assert "<pan>5</pan>" in device.request.call_args.kwargs["data"]
    assert "<tilt>12</tilt>" in device.request.call_args.kwargs["data"]
    await send(3, -35, 0)
    await asyncio.sleep(0)
    assert "<pan>-35</pan>" in device.request.call_args.kwargs["data"]
    await send(5, 0, 0)
    assert "<pan>0</pan>" in device.request.call_args.kwargs["data"]
    assert not lock.locked()
    await send(4, 15, 0, True)
    assert device.request.await_count == 3
    await send(6, -15, 0, True)
    task = ex.ptz_drives["nvr", 1].task
    await asyncio.wait_for(asyncio.shield(task), 1)
    assert "<pan>0</pan>" in device.request.call_args.kwargs["data"]
    assert device.request.await_count == 5
    with pytest.raises(explorer.web.HTTPConflict):
        await send(7, 20, 0)

    device.request.side_effect = [ValueError("failed move"), TimeoutError(), "<ok/>"]
    await send(8, 15, 0, True)
    await ex.ptz_drives["nvr", 1].task
    assert device.request.await_count == 8
    assert all("<pan>0</pan>" in call.kwargs["data"] for call in device.request.call_args_list[-2:])
    assert not lock.locked()


async def test_ptz_stops_after_failed_command():
    device = SimpleNamespace(request=AsyncMock(side_effect=[ValueError("failed"),
        '<ResponseStatus><statusCode>1</statusCode></ResponseStatus>']))
    with pytest.raises(ValueError, match="failed"):
        await explorer.move_ptz(device, 2, "left", asyncio.Lock())
    calls = device.request.await_args_list
    assert len(calls) == 2
    assert "<pan>-40</pan>" in calls[0].kwargs["data"]
    assert "<pan>0</pan>" in calls[1].kwargs["data"]


def test_ptz_has_separate_permission():
    user = SimpleNamespace(id="alice", is_admin=False)
    policy = {"users": {"alice": {"rec:1": {"remote": ["live"]}}}}
    assert explorer.permitted(policy, user, 1, "live", "203.0.113.1", "rec")
    assert not explorer.permitted(policy, user, 1, "ptz", "203.0.113.1", "rec")


async def test_stream_proxy_rejects_other_users_and_revoked_networks():
    from aiohttp import web
    from homeassistant.components.http.const import KEY_HASS_USER

    owner = SimpleNamespace(id="alice", is_admin=False)
    ex = SimpleNamespace(prune=lambda: None, active={"token": {
        "user": owner, "entry": "rec", "channel": 1, "kind": "live"}},
        data={"policy": {"users": {"alice": {"rec:1": {"local": ["live"]}}},
                         "local_networks": ["192.0.2.0/24"]}})
    class Request(dict):
        remote = "203.0.113.1"
    view = explorer.ExplorerStreamView(ex)
    with pytest.raises(web.HTTPNotFound):
        await view.get(Request({KEY_HASS_USER: SimpleNamespace(id="bob")}), "token", "master_playlist.m3u8")
    with pytest.raises(web.HTTPForbidden):
        await view.get(Request({KEY_HASS_USER: owner}), "token", "master_playlist.m3u8")


async def test_early_recording_links_follow_parts_and_roll_over(monkeypatch):
    from aiohttp import web
    from homeassistant.components.http.const import KEY_HASS_USER
    from homeassistant.components.stream import hls

    owner = SimpleNamespace(id="alice", is_admin=True)
    first = SimpleNamespace(sequence=0, init=b"init", parts=[1, 2], complete=True)
    track = SimpleNamespace(sequences=[], recv=AsyncMock(), get_segments=lambda: [first],
                            get_segment=lambda seq: first)
    worker = SimpleNamespace(start=AsyncMock(), add_provider=lambda kind: track)
    session = dict(user=owner, entry="rec", channel=1, kind="playback", worker=worker, early_parts=True)
    view = explorer.ExplorerStreamView(SimpleNamespace(prune=lambda: None,
        active={"token": session}, data={"policy": {}}))

    class Request(dict):
        remote = "192.0.2.1"

    class Resource:
        async def handle(self, *args):
            return web.Response(body=b"synthetic")

    monkeypatch.setattr(hls, "HlsInitView", Resource)
    monkeypatch.setattr(hls, "HlsPartView", Resource)
    monkeypatch.setattr(hls, "get_codec_string", lambda raw: "avc1.42c016")
    request = Request({KEY_HASS_USER: owner})
    init = await view.get(request, "token", "init.mp4")
    track.recv.assert_awaited_once()
    assert init.headers["Content-Type"] == 'video/mp4; codecs="avc1.42c016"'
    assert init.headers["Link"] == '<segment/0.0.m4s>; rel="next"'
    for part, following in [("0.0", "0.1"), ("0.1", "1.0")]:
        response = await view.get(request, "token", f"segment/{part}.m4s")
        assert response.headers["Link"] == f'<{following}.m4s>; rel="next"'
    session["early_parts"] = False
    assert "Link" not in (await view.get(request, "token", "init.mp4")).headers


async def test_stream_proxy_serves_only_known_resources(monkeypatch):
    from aiohttp import web
    from homeassistant.components.http.const import KEY_HASS_USER
    from homeassistant.components.stream import hls

    owner = SimpleNamespace(id="alice", is_admin=True)
    worker = SimpleNamespace(start=AsyncMock())
    class Segment:
        async def handle(self, request, stream, sequence, part):
            assert stream is worker and sequence == "12"
            return web.Response(body=b"segment")

    monkeypatch.setattr(hls, "HlsSegmentView", Segment)
    ex = SimpleNamespace(prune=lambda: None, active={"token": {
        "user": owner, "entry": "rec", "channel": 1, "kind": "live", "worker": worker}},
        data={"policy": {}})
    class Request(dict):
        remote = "192.0.2.1"
    view = explorer.ExplorerStreamView(ex)
    request = Request({KEY_HASS_USER: owner})
    response = await view.get(request, "token", "segment/12.m4s")
    assert response.body == b"segment"
    assert response.headers["Cache-Control"] == "no-store"
    with pytest.raises(web.HTTPNotFound):
        await view.get(request, "token", "../master_playlist.m3u8")


def test_administrators_have_full_access_even_with_existing_rules():
    policy = {"users": {"admin": {}}, "enforce_panel_only": False}
    admin = SimpleNamespace(id="admin", is_admin=True)
    user = SimpleNamespace(id="alice", is_admin=False)
    for permission in explorer.PERMISSIONS:
        assert permitted(policy, admin, 1, permission, "203.0.113.1", "rec")
        assert not permitted(policy, user, 1, permission, "127.0.0.1", "rec")
    assert not permitted(policy, admin, 1, "unknown", "127.0.0.1", "rec")


async def test_camera_access_setting_is_admin_only_and_preserves_options():
    from aiohttp import web
    from homeassistant.components.http.const import KEY_HASS_USER

    entry = SimpleNamespace(entry_id="rec", domain=explorer.DOMAIN, runtime_data=object(),
                            options={"verification_code": "example"})
    update = Mock()
    ex = SimpleNamespace(hass=SimpleNamespace(config_entries=SimpleNamespace(
        async_get_entry=lambda key: entry if key == "rec" else None, async_update_entry=update)),
        data={"policy": {}}, audit=Mock())

    class Request(dict):
        async def json(self):
            return {"action": "set_camera_access", "recorder": "rec", "panel_only": True}

    view = explorer.ExplorerView(ex)
    with pytest.raises(web.HTTPForbidden):
        await view.post(Request({KEY_HASS_USER: SimpleNamespace(is_admin=False)}))
    update.assert_not_called()
    admin = SimpleNamespace(is_admin=True)
    response = await view.post(Request({KEY_HASS_USER: admin}))
    assert response.status == 200
    update.assert_called_once_with(entry, options={"verification_code": "example", "panel_only": True})
    ex.audit.assert_called_once()


async def test_access_enforcement_requires_confirmation_and_blocks_restore():
    from aiohttp import web
    from homeassistant.components.http.const import KEY_HASS_USER

    entry = SimpleNamespace(entry_id="rec", domain=explorer.DOMAIN, runtime_data=object(),
                            options={"verification_code": "example"})
    update = Mock()
    entries = SimpleNamespace(async_entries=lambda _: [entry], async_get_entry=lambda _: entry,
                              async_update_entry=update)
    ex = SimpleNamespace(hass=SimpleNamespace(config_entries=entries), data={"policy": {}},
                         recheck_sessions=Mock(), audit=Mock())
    class Request(dict):
        def __init__(self, body):
            super().__init__({KEY_HASS_USER: SimpleNamespace(is_admin=True)})
            self.body = body

        async def json(self):
            return self.body

    view = explorer.ExplorerView(ex)
    policy = {"enforce_panel_only": True}
    with pytest.raises(web.HTTPConflict):
        await view.post(Request({"action": "save_policy", "policy": policy}))
    update.assert_not_called()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("homeassistant.helpers.dispatcher.async_dispatcher_send", Mock())
        response = await view.post(Request({"action": "save_policy", "policy": policy,
                                            "restrict_recorders": ["rec"]}))
    assert response.status == 200
    update.assert_called_once_with(entry, options={"verification_code": "example", "panel_only": True})
    with pytest.raises(web.HTTPConflict):
        await view.post(Request({"action": "set_camera_access", "recorder": "rec", "panel_only": False}))


def test_notification_selects_recording_containing_event():
    recordings = [
        {"startTime": "2026-01-01T12:00:00Z", "endTime": "2026-01-01T12:00:10Z",
         "playbackURI": "earlier"},
        {"startTime": "2026-01-01T12:00:11Z", "endTime": "2026-01-01T12:01:00Z",
         "playbackURI": "event"},
    ]
    assert explorer.select_recording(recordings, "2026-01-01T12:00:30Z") == "event"
    assert explorer.select_recording(recordings, "2026-01-01T12:01:30Z") is None
    assert explorer.select_recording(recordings) == "earlier"
    assert explorer.select_recording([{"playbackURI": "missing-times"}],
                                     "2026-01-01T12:00:30Z") is None


def test_playback_start_uses_bounded_event_lead_in():
    start = explorer.parse_time("2026-01-01T12:00:00Z")
    end = explorer.parse_time("2026-01-01T12:01:00Z")
    assert explorer.playback_start(start, end) == start
    assert explorer.playback_start(start, end, "2026-01-01T12:00:01Z") == start
    assert explorer.playback_start(start, end, "2026-01-01T13:00:30+01:00") == explorer.parse_time(
        "2026-01-01T12:00:28Z")
    with pytest.raises(ValueError):
        explorer.playback_start(start, end, "2026-01-01T12:01:00Z")


def plate_workbook(plates=()):
    import xlwt

    book = xlwt.Workbook()
    sheet = book.add_sheet("sheet1")
    for i, heading in enumerate(("No", "Plate Num", "Group(0 Blocklist, 1 Allowlist)")):
        sheet.write(1, i, heading)
    for row, (plate, group) in enumerate(plates, 2):
        sheet.write(row, 0, row - 1)
        sheet.write(row, 1, plate)
        sheet.write(row, 2, group)
    data = BytesIO()
    book.save(data)
    return data.getvalue()


def test_plate_list_preserves_other_entries():
    from custom_components.hik_assistant.plate_list import plate_entries, update_plate_list

    original = plate_workbook([("TEST1", 0), ("TEST2", 1)])
    updated, _ = update_plate_list(original, "TEST1", 1)
    updated, _ = update_plate_list(updated, "TEST3", 0)
    assert plate_entries(updated) == {"test1": 1, "test2": 1, "test3": 0}


def test_plate_list_revision_covers_later_pages():
    from custom_components.hik_assistant.plate_list import plate_list_revision

    rows = [{"plate": f"TEST{i:03}", "group": 0} for i in range(120)]
    revision = plate_list_revision(rows)
    assert plate_list_revision(rows) == revision
    rows[-1]["group"] = 1
    assert plate_list_revision(rows) != revision


@pytest.mark.parametrize("admin", [True, False])
async def test_review_recorder_plate_list_is_read_only_and_paginated(monkeypatch, admin):
    from aiohttp import web

    user = SimpleNamespace(id="admin", is_admin=admin)
    device = SimpleNamespace(get_camera_by_id=lambda _: True)
    config = SimpleNamespace(entry_id="nvr", domain="hik_assistant", runtime_data=device)
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=lambda _: config),
        async_add_executor_job=lambda fn, *args: asyncio.to_thread(fn, *args))
    ex = SimpleNamespace(hass=hass, data={"policy": {"users": {"admin": {"nvr:2": {"remote": ["mark"]}}}}}, audit=Mock())
    export = AsyncMock(return_value=plate_workbook([(f"TEST{i:03}", i % 2) for i in range(240)]))
    monkeypatch.setattr(explorer, "export_recorder_plates", export)
    monkeypatch.setattr(explorer, "search_channel_plate_list", AsyncMock(return_value=None))
    monkeypatch.setattr(explorer, "permitted", lambda *args: True)

    class Request(dict):
        remote = "127.0.0.1"

        async def json(self):
            return {"action": "nvr_plate_list", "entry": "nvr", "channel": 2, "offset": 100, "group": 1}

    view = explorer.ExplorerView(ex)
    request = Request({explorer.KEY_HASS_USER: user})
    if not admin:
        with pytest.raises(web.HTTPForbidden):
            await view.post(request)
        export.assert_not_awaited()
        return
    response = await view.post(request)
    assert response.status == 200
    data = json.loads(response.body)
    assert data["total"] == 120 and len(data["rows"]) == 20 and data["nextOffset"] is None
    export.assert_awaited_once_with(device)
    request.json = AsyncMock(return_value={"action": "nvr_plate_list", "entry": "nvr", "channel": 2,
                                          "group": 1, "sync": True, "revision": data["revision"]})
    ex.audit.reset_mock()
    unchanged = await view.post(request)
    assert json.loads(unchanged.body) == {"revision": data["revision"], "unchanged": True}
    ex.audit.assert_not_called()


@pytest.mark.parametrize("scope,channel_result,expected_status", [
    ("recorder", "denied", 200),
    ("channel", "denied", 502),
    ("channel", None, 502),
    ("channel", [{"plate": "TEST1", "group": 1}], 200),
])
async def test_plate_review_respects_explicit_scope(monkeypatch, scope, channel_result, expected_status):
    user = SimpleNamespace(id="admin", is_admin=True)
    device = SimpleNamespace(get_camera_by_id=lambda _: True)
    config = SimpleNamespace(entry_id="nvr", domain="hik_assistant", runtime_data=device)
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=lambda _: config),
        async_add_executor_job=lambda fn, *args: asyncio.to_thread(fn, *args))
    ex = SimpleNamespace(hass=hass, data={"policy": {}}, audit=Mock())
    denied = httpx.HTTPStatusError("Forbidden", request=httpx.Request("POST", "http://recorder"),
                                    response=httpx.Response(403))
    search = AsyncMock(side_effect=denied) if channel_result == "denied" else AsyncMock(return_value=channel_result)
    export = AsyncMock(return_value=plate_workbook([("TEST2", 0)]))
    monkeypatch.setattr(explorer, "search_channel_plate_list", search)
    monkeypatch.setattr(explorer, "export_recorder_plates", export)
    monkeypatch.setattr(explorer, "permitted", lambda *args: True)

    class Request(dict):
        remote = "127.0.0.1"

        async def json(self):
            return {"action": "nvr_plate_list", "entry": "nvr", "channel": 2, "scope": scope}

    response = await explorer.ExplorerView(ex).post(Request({explorer.KEY_HASS_USER: user}))
    assert response.status == expected_status
    if scope == "recorder":
        search.assert_not_awaited()
        export.assert_awaited_once_with(device)
    else:
        search.assert_awaited_once_with(device, 2)
        export.assert_not_awaited()
    if expected_status == 200:
        assert json.loads(response.body)["scope"] == scope


async def test_recorder_plate_update_verifies_import():
    from custom_components.hik_assistant.plate_list import plate_entries

    current = plate_workbook([("TEST1", 0)])
    async def handler(request):
        nonlocal current
        if request.method == "PUT":
            current = await request.aread()
            return httpx.Response(200, content=b"<ResponseStatus><statusCode>1</statusCode></ResponseStatus>")
        return httpx.Response(200, content=current)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        hass = SimpleNamespace(async_add_executor_job=lambda fn, *args: asyncio.to_thread(fn, *args))
        await explorer.update_recorder_plate(hass, device, "TEST2", 1)
    assert plate_entries(current) == {"test1": 0, "test2": 1}


async def test_channel_plate_update_stays_on_selected_channel():
    from custom_components.hik_assistant.plate_list import plate_entries

    current = plate_workbook([("TEST1", 0)])
    paths = []

    async def handler(request):
        nonlocal current
        paths.append((request.method, request.url.path))
        assert request.url.path == "/ISAPI/Traffic/channels/2/licensePlateAuditData"
        if request.method == "PUT":
            current = await request.aread()
            return httpx.Response(200, content=b"<ResponseStatus><statusCode>1</statusCode></ResponseStatus>")
        return httpx.Response(200, content=current)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        hass = SimpleNamespace(async_add_executor_job=lambda fn, *args: asyncio.to_thread(fn, *args))
        await explorer.update_recorder_plate(hass, device, "TEST2", 1, channel=2)
    assert plate_entries(current) == {"test1": 0, "test2": 1}
    assert [method for method, _ in paths] == ["GET", "GET", "PUT", "GET"]


async def test_recorder_plate_update_detects_unexpected_readback_without_retry():
    from aiohttp import web

    original = plate_workbook([("TEST1", 0)])
    reads = iter([original, original, plate_workbook([("TEST1", 0), ("TEST2", 1), ("TEST3", 0)])])
    methods = []

    async def handler(request):
        methods.append(request.method)
        if request.method == "PUT":
            return httpx.Response(200, content=b"<ResponseStatus><statusCode>1</statusCode></ResponseStatus>")
        return httpx.Response(200, content=next(reads))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        hass = SimpleNamespace(async_add_executor_job=lambda fn, *args: asyncio.to_thread(fn, *args))
        with pytest.raises(web.HTTPBadGateway):
            await explorer.update_recorder_plate(hass, device, "TEST2", 1)
    assert methods == ["GET", "GET", "PUT", "GET"]


async def test_recorder_plate_update_rejects_concurrent_changes():
    from aiohttp import web

    reads = iter([plate_workbook([("TEST1", 0)]), plate_workbook([("TEST1", 0), ("TEST2", 1)])])
    async def handler(request):
        assert request.method == "GET"
        return httpx.Response(200, content=next(reads))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        hass = SimpleNamespace(async_add_executor_job=lambda fn, *args: asyncio.to_thread(fn, *args))
        with pytest.raises(web.HTTPConflict):
            await explorer.update_recorder_plate(hass, device, "TEST3", 1)


async def test_recorder_plate_update_skips_unchanged_entry():
    async def handler(request):
        assert request.method == "GET"
        return httpx.Response(200, content=plate_workbook([("TEST1", 1)]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        hass = SimpleNamespace(async_add_executor_job=lambda fn, *args: asyncio.to_thread(fn, *args))
        await explorer.update_recorder_plate(hass, device, "test1", 1)


@pytest.mark.parametrize("failure", ["timeout", "invalid_readback"])
async def test_recorder_plate_update_reports_uncertain_write(failure):
    from aiohttp import web

    written = False
    async def handler(request):
        nonlocal written
        if request.method == "PUT":
            written = True
            if failure == "timeout":
                raise httpx.ReadTimeout("timeout", request=request)
            return httpx.Response(200, content=b"<ResponseStatus><statusCode>1</statusCode></ResponseStatus>")
        return httpx.Response(200, content=b"invalid" if written else plate_workbook([("TEST1", 0)]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(_session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        hass = SimpleNamespace(async_add_executor_job=lambda fn, *args: asyncio.to_thread(fn, *args))
        with pytest.raises(web.HTTPBadGateway, match="could not be verified"):
            await explorer.update_recorder_plate(hass, device, "TEST2", 1)
    assert written


@pytest.mark.parametrize("fails", [False, True])
async def test_combined_plate_mark_waits_for_recorder_verification(monkeypatch, fails):
    user = SimpleNamespace(id="admin", is_admin=True)
    device = SimpleNamespace(get_camera_by_id=lambda channel: True)
    config = SimpleNamespace(entry_id="nvr", domain="hik_assistant", runtime_data=device)
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=lambda key: config),
                           bus=SimpleNamespace(async_fire=Mock()))
    ex = SimpleNamespace(hass=hass, data={"policy": {}, "marks": {"nvr:2": {"test1": "Old"}}},
                         plate_locks={}, audit=Mock())
    update = AsyncMock(side_effect=ValueError("Verification failed") if fails else None)
    monkeypatch.setattr(explorer, "update_recorder_plate", update)

    class Request(dict):
        remote = "127.0.0.1"

        async def json(self):
            return {"action": "mark_and_nvr", "entry": "nvr", "channel": 2,
                    "plate": "test1", "group": 1, "label": "Visitor"}

    response = await explorer.ExplorerView(ex).post(Request({explorer.KEY_HASS_USER: user}))
    update.assert_awaited_once_with(hass, device, "TEST1", 1)
    if fails:
        assert response.status == 400
        assert ex.data["marks"]["nvr:2"] == {"test1": "Old"}
        hass.bus.async_fire.assert_not_called()
        assert [call.args[1] for call in ex.audit.call_args_list] == ["nvr_mark_attempt", "nvr_mark_failed"]
    else:
        assert response.status == 200
        assert ex.data["marks"]["nvr:2"] == {"TEST1": "Visitor"}
        hass.bus.async_fire.assert_called_once()
        assert [call.args[1] for call in ex.audit.call_args_list] == ["nvr_mark_attempt", "mark_and_nvr", "mark"]


@pytest.mark.parametrize("action", ["nvr_mark", "mark_and_nvr", "nvr_plate_list"])
async def test_camera_mark_permission_cannot_expand_to_recorder_scope(monkeypatch, action):
    user = SimpleNamespace(id="operator", is_admin=False)
    device = SimpleNamespace(get_camera_by_id=lambda channel: True)
    config = SimpleNamespace(entry_id="nvr", domain="hik_assistant", runtime_data=device)
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=lambda key: config))
    policy = {"users": {"operator": {"nvr:2": {"local": [], "remote": ["plate_list"]}}}}
    ex = SimpleNamespace(hass=hass, data={"policy": policy}, audit=Mock(), plate_locks={})
    update = AsyncMock()
    monkeypatch.setattr(explorer, "update_recorder_plate", update)

    class Request(dict):
        remote = "192.0.2.1"

        async def json(self):
            return {"action": action, "entry": "nvr", "channel": 2, "scope": "recorder",
                    "plate": "TEST1", "group": 1}

    with pytest.raises(explorer.web.HTTPForbidden):
        await explorer.ExplorerView(ex).post(Request({explorer.KEY_HASS_USER: user}))
    update.assert_not_awaited()
    ex.audit.assert_not_called()


async def test_camera_mark_permission_allows_only_selected_channel_write(monkeypatch):
    user = SimpleNamespace(id="operator", name="Operator", is_admin=False)
    device = SimpleNamespace(get_camera_by_id=lambda channel: True)
    config = SimpleNamespace(entry_id="nvr", domain="hik_assistant", runtime_data=device)
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=lambda key: config),
                           bus=SimpleNamespace(async_fire=Mock()))
    policy = {"users": {"operator": {"nvr:2": {"local": [], "remote": ["plate_list"]}}}}
    ex = SimpleNamespace(hass=hass, data={"policy": policy, "marks": {}}, audit=Mock(), plate_locks={})
    update = AsyncMock()
    monkeypatch.setattr(explorer, "update_recorder_plate", update)

    class Request(dict):
        remote = "192.0.2.1"

        async def json(self):
            return {"action": "nvr_mark", "entry": "nvr", "channel": 2, "scope": "channel",
                    "plate": "TEST1", "group": 1}

    response = await explorer.ExplorerView(ex).post(Request({explorer.KEY_HASS_USER: user}))
    assert response.status == 200
    update.assert_awaited_once_with(hass, device, "TEST1", 1, channel=2)


@pytest.mark.parametrize(("action", "permissions"), [
    ("nvr_mark", ["mark"]), ("nvr_plate_list", ["mark"]), ("mark_and_nvr", ["plate_list"]),
])
async def test_plate_list_and_review_permissions_are_independent(monkeypatch, action, permissions):
    user = SimpleNamespace(id="operator", is_admin=False)
    device = SimpleNamespace(get_camera_by_id=lambda channel: True)
    config = SimpleNamespace(entry_id="nvr", domain="hik_assistant", runtime_data=device)
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=lambda key: config))
    policy = {"users": {"operator": {"nvr:2": {"local": [], "remote": permissions}}}}
    ex = SimpleNamespace(hass=hass, data={"policy": policy})
    update = AsyncMock()
    monkeypatch.setattr(explorer, "update_recorder_plate", update)

    class Request(dict):
        remote = "192.0.2.1"

        async def json(self):
            return {"action": action, "entry": "nvr", "channel": 2, "scope": "channel",
                    "plate": "TEST1", "group": 1}

    with pytest.raises(explorer.web.HTTPForbidden):
        await explorer.ExplorerView(ex).post(Request({explorer.KEY_HASS_USER: user}))
    update.assert_not_awaited()


@pytest.mark.parametrize(("error", "outcome", "status"), [
    (explorer.web.HTTPConflict, "nvr_mark_conflict", 409),
    (explorer.web.HTTPBadGateway, "nvr_mark_unverified", 502),
])
async def test_plate_mark_records_uncertain_or_conflicting_writes(monkeypatch, error, outcome, status):
    user = SimpleNamespace(id="admin", is_admin=True)
    device = SimpleNamespace(get_camera_by_id=lambda channel: True)
    config = SimpleNamespace(entry_id="nvr", domain="hik_assistant", runtime_data=device)
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=lambda key: config),
                           bus=SimpleNamespace(async_fire=Mock()))
    ex = SimpleNamespace(hass=hass, data={"policy": {}, "marks": {}}, plate_locks={}, audit=Mock())
    update = AsyncMock(side_effect=error())
    monkeypatch.setattr(explorer, "update_recorder_plate", update)

    class Request(dict):
        remote = "127.0.0.1"

        async def json(self):
            return {"action": "mark_and_nvr", "entry": "nvr", "channel": 2,
                    "plate": "test1", "group": 1, "scope": "channel"}

    if status == 409:
        with pytest.raises(explorer.web.HTTPConflict):
            await explorer.ExplorerView(ex).post(Request({explorer.KEY_HASS_USER: user}))
    else:
        response = await explorer.ExplorerView(ex).post(Request({explorer.KEY_HASS_USER: user}))
        assert response.status == status
    assert [call.args[1] for call in ex.audit.call_args_list] == ["nvr_mark_attempt", outcome]
    assert "channel" in ex.audit.call_args.args[4]
    assert ex.data["marks"] == {}
    assert hass.bus.async_fire.call_count == (1 if status == 502 else 0)


async def test_linked_actor_requires_camera_playback_permission():
    import json
    from custom_components.hik_assistant.access_events import normalize_event

    event = normalize_event({"_key": "row", "_t": 1700000000, "_device_id": "gate",
                             "UserName": "Alex Example", "PIN": "secret", "Type": "DTMF"})
    device = SimpleNamespace(get_camera_by_id=lambda channel: SimpleNamespace(id=2))
    config = SimpleNamespace(entry_id="nvr", domain="hik_assistant", runtime_data=device)
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=lambda key: config))
    permissions = ["live"]
    policy = {"users": {"viewer": {"nvr:2": {"remote": permissions}}}}
    history = Mock(return_value=[event])
    ex = SimpleNamespace(hass=hass, data={"policy": policy, "access_links": []}, audit=Mock(),
                         access_frames=SimpleNamespace(linked_history=history))

    class Request(dict):
        remote = "203.0.113.1"

        async def json(self):
            return {"action": "access_events", "entry": "nvr", "channel": 2,
                    "start": "2023-11-14T22:00:00Z", "end": "2023-11-14T23:00:00Z"}

    request = Request({explorer.KEY_HASS_USER: SimpleNamespace(id="viewer", is_admin=False)})
    view = explorer.ExplorerView(ex)
    with pytest.raises(explorer.web.HTTPForbidden):
        await view.post(request)
    history.assert_not_called()
    permissions.append("playback")
    response = await view.post(request)
    assert json.loads(response.text)["result"][0]["actor"] == "Alex Example"
    assert "secret" not in response.text
    assert "Alex Example" not in str(ex.audit.call_args)


async def test_native_live_requires_camera_permission_and_tracks_session(monkeypatch):
    camera = SimpleNamespace(id=2, streams=[SimpleNamespace(id=201)])
    device = SimpleNamespace(get_camera_by_id=lambda channel: camera,
                             device_info=SimpleNamespace(serial_no="serial"))
    config = SimpleNamespace(entry_id="nvr", domain="hik_assistant", runtime_data=device)
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=lambda key: config),
                           states=SimpleNamespace(get=lambda entity: object()))
    registry = SimpleNamespace(async_get_entity_id=lambda domain, platform, unique: "camera.test")
    monkeypatch.setattr(explorer.er, "async_get", lambda hass: registry)
    ex = SimpleNamespace(hass=hass, data={"policy": {}}, watch=Mock(return_value="session"))

    class Request(dict):
        remote = "127.0.0.1"

        async def json(self):
            return {"action": "native_live", "entry": "nvr", "channel": 2}

    user = SimpleNamespace(id="user", is_admin=False)
    request = Request({explorer.KEY_HASS_USER: user})
    with pytest.raises(explorer.web.HTTPForbidden):
        await explorer.ExplorerView(ex).post(request)
    ex.watch.assert_not_called()
    user.is_admin = True
    response = await explorer.ExplorerView(ex).post(request)
    assert response.status == 200
    ex.watch.assert_called_once_with(user, "nvr", 2, "live", None, None, address="127.0.0.1")


def test_closing_native_session_needs_no_hls_worker(hass):
    ex = explorer.Explorer(hass)
    ex.close_stream(None)


async def test_anpr_alert_is_forwarded_without_a_sensor():
    from custom_components.hik_assistant.notifications import EventNotificationsView

    fired = []
    recorded = []
    camera = SimpleNamespace(id=1, name="Entrance")
    device = SimpleNamespace(device_info=SimpleNamespace(ip_address="192.0.2.1"),
        entry=SimpleNamespace(entry_id="rec"), get_camera_by_id=lambda _: camera)
    view = EventNotificationsView(SimpleNamespace(
        data={"hik_assistant_explorer": SimpleNamespace(record_plate=recorded.append)},
        bus=SimpleNamespace(async_fire=lambda *args: fired.append(args))))
    view.get_isapi_device = AsyncMock(return_value=device)
    xml = ("<EventNotificationAlert><eventType>ANPR</eventType><channelID>1</channelID>"
           "<ANPR><licensePlate>TEST123</licensePlate></ANPR></EventNotificationAlert>")
    assert await view.process_plate_event(xml, "192.0.2.1")
    assert len(fired) == 2
    assert recorded[0]["plate"] == "TEST123"
    assert all("plate" not in payload for _, payload in fired)
    fired.clear()
    assert await view.process_plate_event(xml, "192.0.2.2")
    assert not fired
    assert len(recorded) == 1


def test_channel_permissions_match_individual_checks():
    from custom_components.hik_assistant.explorer import (
        PERMISSIONS, channel_permissions, is_local_peer,
    )

    policy = {"local_networks": ["192.168.1.0/24"], "proxy_networks": ["192.168.1.2/32"],
              "users": {"alice": {"rec:1": {"local": ["live", "playback"], "remote": ["live"]}}}}
    for user in (SimpleNamespace(id="alice", is_admin=False),
                 SimpleNamespace(id="missing", is_admin=False),
                 SimpleNamespace(id="admin", is_admin=True)):
        for address in ("192.168.1.1", "192.168.1.2", "203.0.113.1", None):
            allowed = channel_permissions(policy, user, 1, is_local_peer(policy, address), "rec")
            assert allowed == {p for p in PERMISSIONS if permitted(policy, user, 1, p, address, "rec")}


def test_shared_live_start_uses_only_recent_independent_frames():
    key = SimpleNamespace(has_keyframe=True, duration=.15)
    delta = SimpleNamespace(has_keyframe=False, duration=.15)
    old = SimpleNamespace(stream_id=4, sequence=50, parts=[key])
    new = SimpleNamespace(stream_id=4, sequence=51, parts=[delta, key, delta])
    track = SimpleNamespace(get_segments=lambda: [old, new])
    assert explorer.live_start(track) == (51, 1)
    new.parts = [delta]
    assert explorer.live_start(track) == (50, 0)
    new.parts = [delta] * 25
    assert explorer.live_start(track) is None
    new.parts = [key]
    new.stream_id = 5
    assert explorer.live_start(track) is None
    track.get_segments = lambda: [SimpleNamespace(stream_id=5, sequence=0, parts=[])]
    assert explorer.live_start(track) == (0, 0)


def test_live_batches_join_from_keyframe_and_bound_response():
    from aiohttp import web

    segment = SimpleNamespace(sequence=17, complete=True,
                              parts=[SimpleNamespace(data=x) for x in (b"old", b"key", b"delta")])
    response = web.Response(body=b"init")
    assert explorer.append_live_parts(response, segment, 1) == (18, 0)
    assert response.body == b"initkeydelta"
    segment.complete = False
    assert explorer.append_live_parts(response, segment, 3) == (17, 3)
    segment.parts.append(SimpleNamespace(data=bytes(1024 * 1024)))
    assert explorer.append_live_parts(response, segment, 3) == (17, 3)
    assert response.body == b"initkeydelta"
