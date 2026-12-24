"""Tests for notification video retention and access controls."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
import asyncio
from datetime import UTC, datetime, timedelta
import shutil
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

from aiohttp import web
import pytest

from custom_components.hik_assistant import event_clips, explorer


async def test_event_clip_finds_recording_on_later_page(monkeypatch):
    moment = datetime(2026, 1, 1, 12, tzinfo=UTC)
    row = {"startTime": (moment - timedelta(seconds=1)).isoformat(),
           "endTime": (moment + timedelta(seconds=2)).isoformat(),
           "playbackURI": "rtsp://recorder/Streaming/tracks/101"}
    page = {"id": "00000000-0000-0000-0000-000000000001", "offset": 100}
    lookup = AsyncMock(side_effect=[([], page), ([row], None)])
    monkeypatch.setattr(explorer, "recording_page", lookup)
    result = await event_clips.find_clip_recording(None, 1, moment, moment - timedelta(seconds=3),
                                                   moment + timedelta(seconds=10))
    assert result == (row["playbackURI"], moment - timedelta(seconds=1), moment + timedelta(seconds=2))
    assert lookup.await_args_list[1].args[-1] == page


async def test_concurrent_clip_exports_share_work_and_survive_one_cancel(monkeypatch):
    clips = event_clips.EventClips()
    started, finish = asyncio.Event(), asyncio.Event()
    calls = []

    async def capture(hass, device, channel, stamp):
        calls.append((channel, stamp))
        started.set()
        await finish.wait()
        return b"clip"

    monkeypatch.setattr(clips, "_capture", capture)
    device = SimpleNamespace(entry=SimpleNamespace(entry_id="rec"))
    first = asyncio.create_task(clips.capture(None, device, 1, "2026-01-01T12:00:00Z"))
    second = asyncio.create_task(clips.capture(None, device, 1, "2026-01-01T12:00:00+00:00"))
    await asyncio.wait_for(started.wait(), 2)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    finish.set()
    assert await second == b"clip"
    assert calls == [(1, "2026-01-01T12:00:00+00:00")]
    assert not clips.pending


async def test_unloading_recorder_cancels_only_its_clip_exports(monkeypatch):
    clips = event_clips.EventClips()
    started = asyncio.Queue()

    async def capture(hass, device, channel, stamp):
        await started.put(device.entry.entry_id)
        await asyncio.Event().wait()

    monkeypatch.setattr(clips, "_capture", capture)
    devices = [SimpleNamespace(entry=SimpleNamespace(entry_id=name)) for name in ("a", "b")]
    tasks = [asyncio.create_task(clips.capture(None, device, 1, "2026-01-01T12:00:00Z"))
             for device in devices]
    assert {await asyncio.wait_for(started.get(), 2) for _ in tasks} == {"a", "b"}
    clips.close_entry("a")
    with pytest.raises(asyncio.CancelledError):
        await tasks[0]
    assert not tasks[1].done()
    clips.close_entry("b")
    with pytest.raises(asyncio.CancelledError):
        await tasks[1]
    assert not clips.pending


async def test_last_cancelled_waiter_stops_export(monkeypatch):
    clips = event_clips.EventClips()
    started, stopped = asyncio.Event(), asyncio.Event()

    async def capture(*args):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(clips, "_capture", capture)
    device = SimpleNamespace(entry=SimpleNamespace(entry_id="rec"))
    waiter = asyncio.create_task(clips.capture(None, device, 1, "2026-01-01T12:00:00Z"))
    await asyncio.wait_for(started.wait(), 2)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    await asyncio.wait_for(stopped.wait(), 2)
    assert not clips.pending
    assert not clips.waiters


async def test_recent_clip_waits_for_recorder_index(monkeypatch):
    moment = datetime.now(UTC) - timedelta(seconds=2)
    raw = """<root><searchMatchItem><startTime>2020-01-01T00:00:00Z</startTime>
    <endTime>2099-01-01T00:00:00Z</endTime><playbackURI>rtsp://nvr/Streaming/tracks/101</playbackURI>
    </searchMatchItem></root>"""
    sleep = AsyncMock()
    monkeypatch.setattr(event_clips.asyncio, "sleep", sleep)
    device = SimpleNamespace(request=AsyncMock(side_effect=["<root/>", raw]))
    recording = await event_clips.find_clip_recording(device, 1, moment,
                                                moment - timedelta(seconds=3), moment + timedelta(seconds=10))
    assert recording == ("rtsp://nvr/Streaming/tracks/101", moment - timedelta(seconds=3),
                         moment + timedelta(seconds=10))
    assert device.request.await_count == 2
    assert 7 < sleep.await_args_list[0].args[0] <= 8
    assert sleep.await_args_list[1].args == (3,)


@pytest.mark.parametrize(("first", "last", "expected"), [
    (-30, 30, (-3, 10)), (0, 4, (0, 4)), (-1, 2, (-1, 2)), (-20, 1, (-3, 1)),
])
def test_clip_window_respects_motion_recording_boundaries(first, last, expected):
    moment = datetime(2026, 1, 1, 12, tzinfo=UTC)
    stamp = lambda seconds: (moment + timedelta(seconds=seconds)).isoformat()
    rows = [{"startTime": stamp(first), "endTime": stamp(last), "playbackURI": "rtsp://nvr/track"}]
    result = event_clips.clip_recording_window(rows, moment, moment - timedelta(seconds=3),
                                              moment + timedelta(seconds=10))
    assert result == ("rtsp://nvr/track", moment + timedelta(seconds=expected[0]),
                      moment + timedelta(seconds=expected[1]))


def test_clip_window_skips_unrelated_or_invalid_recordings():
    moment = datetime(2026, 1, 1, 12, tzinfo=UTC)
    rows = [{"startTime": "bad"}, {"startTime": "2026-01-01T11:00:00Z",
            "endTime": moment.isoformat(), "playbackURI": "rtsp://nvr/track"}]
    assert event_clips.clip_recording_window(rows, moment, moment - timedelta(seconds=3),
                                             moment + timedelta(seconds=10)) is None


async def test_old_clip_does_not_wait_for_index(monkeypatch):
    moment = datetime.now(UTC) - timedelta(days=1)
    sleep = AsyncMock()
    monkeypatch.setattr(event_clips.asyncio, "sleep", sleep)
    device = SimpleNamespace(request=AsyncMock(return_value="<root/>"))
    assert await event_clips.find_clip_recording(device, 1, moment, moment, moment) is None
    device.request.assert_awaited_once()
    sleep.assert_not_awaited()


async def test_clips_expire_and_are_bounded(monkeypatch):
    now = [100]
    monkeypatch.setattr(event_clips, "time", lambda: now[0])
    monkeypatch.setattr(event_clips, "MAX_TOTAL", 24)
    cache = event_clips.EventClips()
    clip = b"\x00\x00\x00\x0cftypisom"
    first = cache.put(clip, "entry", 1)
    second = cache.put(clip, "entry", 2)
    third = cache.put(clip, "entry", 3)
    assert cache.get(first) is None
    assert cache.get(second)[1:3] == ("entry", 2)
    assert cache.get(third)[0] == clip
    now[0] += event_clips.RETENTION
    assert cache.get(third) is None
    with pytest.raises(ValueError):
        cache.put(b"invalid", "entry", 1)


async def test_clips_survive_restart_and_discard_invalid_records(monkeypatch):
    now = [100]
    monkeypatch.setattr(event_clips, "time", lambda: now[0])
    stored = {}

    def save(serializer, _delay):
        stored.update(serializer())

    store = SimpleNamespace(async_delay_save=save, async_load=AsyncMock(side_effect=lambda: stored))
    cache = event_clips.EventClips(store)
    clip = b"\x00\x00\x00\x0cftypisom"
    token = cache.put(clip, "entry", 2, "2026-01-01T12:00:00Z")
    stored["entries"]["invalid"] = {"clip": "bad"}
    restored = event_clips.EventClips(store)
    await restored.load()
    assert restored.get(token)[:3] == (clip, "entry", 2)
    assert restored.get(token)[4] == "2026-01-01T12:00:00+00:00"
    assert "invalid" not in stored["entries"]
    now[0] += event_clips.RETENTION
    assert restored.get(token) is None
    assert stored["entries"] == {}


@pytest.mark.parametrize("permission", ["live", "playback"])
async def test_clip_requires_playback_permission(permission):
    user = SimpleNamespace(id="alice", is_admin=False)
    policy = {"local_networks": ["192.168.1.0/24"],
              "users": {"alice": {"rec:1": {"local": [permission], "remote": []}}}}
    cache = event_clips.EventClips()
    token = cache.put(b"\x00\x00\x00\x0cftypisom", "rec", 1)
    ex = SimpleNamespace(clips=cache, data={"policy": policy}, audit=Mock())
    request = {explorer.KEY_HASS_USER: user}
    class Request(dict):
        remote = "192.168.1.5"
        headers = {}
    request = Request(request)
    view = explorer.ExplorerClipView(ex)
    if permission == "live":
        with pytest.raises(web.HTTPForbidden):
            await view.get(request, token)
        ex.audit.assert_not_called()
    else:
        response = await view.get(request, token)
        assert response.content_type == "video/mp4"
        ex.audit.assert_called_once_with(user, "clip_fetch", "rec", 1)


@pytest.mark.parametrize(("header", "expected"), [
    ("bytes=0-3", (0, 4)), ("bytes=5-", (5, 12)), ("bytes=-4", (8, 12)),
    ("bytes=0-100", (0, 12)), ("bytes=-100", (0, 12)),
])
def test_clip_byte_ranges(header, expected):
    assert event_clips.clip_byte_range(header, 12) == expected


@pytest.mark.parametrize("header", ["bytes=12-", "bytes=4-2", "bytes=-0", "bytes=0-1,3-4", "items=1-2"])
def test_invalid_clip_byte_ranges(header):
    with pytest.raises(ValueError):
        event_clips.clip_byte_range(header, 12)


async def test_clip_range_response_requires_playback_permission():
    user = SimpleNamespace(id="alice", is_admin=True)
    cache = event_clips.EventClips()
    clip = b"\x00\x00\x00\x0cftypisom"
    token = cache.put(clip, "rec", 1, "2026-01-01T12:00:00Z")
    ex = SimpleNamespace(clips=cache, data={"policy": {}}, audit=Mock())
    class Request(dict):
        remote = "192.0.2.1"
        headers = {"Range": "bytes=4-7"}
    request = Request({explorer.KEY_HASS_USER: user})
    response = await explorer.ExplorerClipView(ex).get(request, token)
    assert response.status == 206
    assert response.body == b"ftyp"
    assert response.headers["Content-Range"] == "bytes 4-7/12"
    assert response.headers["Accept-Ranges"] == "bytes"
    ex.audit.assert_called_once_with(user, "clip_fetch", "rec", 1, "Notification event 2026-01-01T12:00:00+00:00")
    await explorer.ExplorerClipView(ex).get(request, token)
    assert ex.audit.call_count == 1
    request.headers = {"Range": "bytes=12-"}
    with pytest.raises(web.HTTPRequestRangeNotSatisfiable) as error:
        await explorer.ExplorerClipView(ex).get(request, token)
    assert error.value.headers["Content-Range"] == "bytes */12"


async def test_clip_selection_must_match_its_camera():
    cache = event_clips.EventClips()
    token = cache.put(b"\x00\x00\x00\x0cftypisom", "rec", 2)
    ex = SimpleNamespace(clips=cache, data={"policy": {}}, audit=Mock())

    class Request(dict):
        remote = "192.0.2.1"
        headers = {}
        query = {"entry": "rec", "channel": "1"}

    request = Request({explorer.KEY_HASS_USER: SimpleNamespace(id="admin", is_admin=True)})
    with pytest.raises(web.HTTPNotFound):
        await explorer.ExplorerClipView(ex).get(request, token)
    ex.audit.assert_not_called()
    request.query["channel"] = "2"
    assert (await explorer.ExplorerClipView(ex).get(request, token)).status == 200


async def test_clip_watch_tracks_authorized_playback_only(monkeypatch):
    cache = event_clips.EventClips()
    token = cache.put(b"\x00\x00\x00\x0cftypisom", "rec", 2, "2026-01-01T12:00:00Z")
    ex = SimpleNamespace(clips=cache, data={"policy": {}}, hass=object(), watch=Mock(return_value="watch-token"))
    user = SimpleNamespace(id="admin", is_admin=True)

    class Request(dict):
        remote = "192.0.2.1"
        headers = {}
        body = {"action": "clip_watch", "clip": token, "entry": "rec", "channel": 2}

        async def json(self):
            return self.body

    request = Request({explorer.KEY_HASS_USER: user})
    view = explorer.ExplorerView(ex)
    response = await view.post(request)
    assert response.status == 200
    import json
    assert "url" not in json.loads(response.body)
    ex.watch.assert_called_once_with(user, "rec", 2, "playback", None, "Notification review",
                                     "Event 2026-01-01T12:00:00+00:00", address="192.0.2.1")
    ex.watch.reset_mock()
    request.body = {**request.body, "channel": 3}
    with pytest.raises(web.HTTPNotFound):
        await view.post(request)
    request.body = {**request.body, "channel": 2}
    request[explorer.KEY_HASS_USER] = SimpleNamespace(id="guest", is_admin=False)
    with pytest.raises(web.HTTPForbidden):
        await view.post(request)
    ex.watch.assert_not_called()


async def test_clip_watch_signs_only_the_authorized_clip(monkeypatch):
    cache = event_clips.EventClips()
    token = cache.put(b"\x00\x00\x00\x0cftypisom", "rec", 2)
    hass = object()
    ex = SimpleNamespace(clips=cache, data={"policy": {}}, hass=hass, watch=Mock(return_value="watch-token"))
    sign = Mock(return_value="/signed")
    monkeypatch.setattr("homeassistant.components.http.auth.async_sign_path", sign)

    class Request(dict):
        remote = "192.0.2.1"
        headers = {}

        async def json(self):
            return {"action": "clip_watch", "clip": token, "entry": "rec", "channel": 2}

    request = Request({explorer.KEY_HASS_USER: SimpleNamespace(id="admin", is_admin=True),
                       explorer.KEY_HASS_REFRESH_TOKEN_ID: "refresh"})
    response = await explorer.ExplorerView(ex).post(request)
    import json
    assert json.loads(response.body)["url"] == "/signed"
    sign.assert_called_once_with(hass, f"/api/hik_assistant/explorer/clip/{token}?entry=rec&channel=2",
                                 timedelta(minutes=5), refresh_token_id="refresh")


@pytest.mark.parametrize(("audio", "audio_failure"), [(False, False), (True, False), (True, True)])
async def test_capture_exports_decodable_video(monkeypatch, tmp_path, audio, audio_failure):
    """Exercise the export with synthetic footage and a mocked recorder."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        ffmpeg = pytest.importorskip("imageio_ffmpeg").get_ffmpeg_exe()
    source = tmp_path / "source.mp4"
    audio_input = ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=24000", "-c:a", "aac"] if audio else []
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=5",
                    *audio_input, "-t", "2", "-c:v", "libx264", str(source)], check=True, timeout=20)
    monkeypatch.setattr("homeassistant.setup.async_setup_component", AsyncMock(return_value=True))
    monkeypatch.setitem(sys.modules, "homeassistant.components.ffmpeg",
                        SimpleNamespace(get_ffmpeg_manager=lambda _: SimpleNamespace(binary=ffmpeg)))
    create = asyncio.create_subprocess_exec
    attempts = []

    async def local_input(*args, **kwargs):
        attempts.append(args)
        if audio_failure and len(attempts) == 1:
            return SimpleNamespace(returncode=1, wait=AsyncMock(return_value=1))
        index = args.index("-rtsp_transport")
        return await create(*(args[:index] + args[index + 2:]), **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", local_input)
    relay = SimpleNamespace(close=AsyncMock())
    raw = """<root><searchMatchItem><startTime>2026-01-01T12:00:00Z</startTime>
    <endTime>2026-01-01T12:00:04Z</endTime><playbackURI>rtsp://nvr/Streaming/tracks/101</playbackURI>
    </searchMatchItem></root>"""
    device = SimpleNamespace(entry=SimpleNamespace(entry_id="rec"), request=AsyncMock(return_value=raw),
        async_playback_source=AsyncMock(return_value=(str(source), relay)),
        device_info=SimpleNamespace(ip_address="192.0.2.1"), rtsp_port_forced=554,
        username="test", password="test")
    hass = SimpleNamespace(async_add_executor_job=asyncio.to_thread)
    clip = await event_clips.EventClips().capture(hass, device, 1, "2026-01-01T12:00:00Z")
    assert clip and clip[4:8] == b"ftyp"
    query = parse_qs(urlsplit(device.async_playback_source.await_args.args[0]).query)
    assert query["starttime"] == ["20260101T120000Z"]
    assert query["endtime"] == ["20260101T120004Z"]
    decoded = subprocess.run([ffmpeg, "-v", "error", "-i", "pipe:0", "-f", "null", "-"],
                             input=clip, capture_output=True, timeout=20)
    assert decoded.returncode == 0
    audio_decode = subprocess.run([ffmpeg, "-v", "error", "-i", "pipe:0", "-map", "0:a:0",
                                   "-f", "null", "-"], input=clip, capture_output=True, timeout=20)
    assert (audio_decode.returncode == 0) is (audio and not audio_failure)
    assert len(attempts) == (2 if audio_failure else 1)
    assert all(args[args.index("-maxrate") + 1] == "1200k" for args in attempts)
    relay.close.assert_awaited_once()
    start = datetime(2026, 1, 1, 12, tzinfo=UTC)
    clips = event_clips.EventClips()
    exported = await clips.export_range(hass, device, 1, start, start + timedelta(seconds=2))
    assert exported and exported[4:8] == b"ftyp"
    assert await clips.export_range(hass, device, 1, start, start + timedelta(seconds=6)) is None
    assert await clips.export_range(hass, device, 1, start, start + timedelta(seconds=4)) is None
