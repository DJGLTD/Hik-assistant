"""Continuous live route and additive NVR discovery tests."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from time import monotonic
import subprocess

from aiohttp import web
import pytest

from custom_components.hik_assistant import discovery, explorer, live_pipe
from custom_components.hik_assistant.transcode import TranscodeRelay


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_daily_inventory_additions(hass, init_integration):
    entry = init_integration
    device = entry.runtime_data
    from copy import deepcopy
    from unittest.mock import patch
    from custom_components.hik_assistant.hikvision_device import HikvisionDevice

    existing = list(device.cameras)
    camera = deepcopy(next(c for c in existing if c.streams))
    camera.id, camera.serial_no, camera.name = 97, "new97", "New test camera"
    for stream in camera.streams:
        stream.id = 9700 + stream.type_id
    before = len(hass.states.async_all("event"))

    async def inventory(probe, *, known_channels):
        assert probe is not device
        probe.cameras.append(camera)

    with patch.object(HikvisionDevice, "get_cameras", inventory):
        for _ in range(2):
            await discovery.discover(hass, entry, device)
            await hass.async_block_till_done()
            assert device.cameras == [*existing, camera]
            assert len(hass.states.async_all("event")) == before + 2


@pytest.mark.parametrize("convert", [True, False])
async def test_fragmented_video_with_optional_audio(convert):
    ffmpeg = pytest.importorskip("imageio_ffmpeg").get_ffmpeg_exe()
    relay = TranscodeRelay(ffmpeg, "", copy_video=not convert)
    source = subprocess.check_output([ffmpeg, "-v", "error", "-f", "lavfi", "-i",
        "color=size=160x90:rate=15", "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono",
        "-t", "1", "-c:v", "libx264", "-bf", "0", "-c:a", "pcm_mulaw", "-f", "matroska", "-"])
    data = subprocess.check_output([ffmpeg, "-v", "error", "-i", "-", *relay.output_arguments(fragmented=True)],
                                   input=source)
    reader = asyncio.StreamReader()
    reader.feed_data(data)
    reader.feed_eof()
    init = await live_pipe.read_init(reader)
    codecs = live_pipe.get_codec_string(init)
    assert "avc1" in codecs and "mp4a" in codecs
    assert (await reader.read()).count(b"moof") >= 4


async def test_native_hevc_fragments_keep_resolution():
    ffmpeg = pytest.importorskip("imageio_ffmpeg").get_ffmpeg_exe()
    relay = TranscodeRelay(ffmpeg, "", copy_video=True)
    source = subprocess.check_output([ffmpeg, "-v", "error", "-f", "lavfi", "-i",
        "color=size=1920x1080:rate=15", "-t", "1", "-c:v", "libx265", "-preset", "ultrafast",
        "-x265-params", "pools=2:log-level=error", "-f", "matroska", "-"])
    args = relay.output_arguments(fragmented=True, native_hevc=True)
    assert "copy" in args and "-vf" not in args
    data = subprocess.check_output([ffmpeg, "-v", "error", "-i", "-", *args], input=source)
    reader = asyncio.StreamReader()
    reader.feed_data(data)
    reader.feed_eof()
    assert "hvc1." in live_pipe.get_codec_string(await live_pipe.read_init(reader))
    assert (await reader.read()).count(b"moof") >= 4
    subprocess.run([ffmpeg, "-v", "error", "-xerror", "-i", "-", "-f", "null", "-"],
                   input=data, check=True)


def test_nvr_track_request():
    device = SimpleNamespace(device_info=SimpleNamespace(is_nvr=True))
    start = explorer.parse_time("2026-09-01T10:00:00+01:00")
    end = explorer.parse_time("2026-09-01T10:03:00+01:00")
    uri = "rtsp://rec/Streaming/tracks/301/?name=file&size=500"
    assert explorer.nvr_track_request(device, 3, uri, start, end) == (
        "/Streaming/tracks/301?starttime=20260901t090000z&endtime=20260901t090300z")
    assert explorer.nvr_track_request(device, 2, uri, start, end) is None
    assert explorer.nvr_track_request(device, 3, uri, end, start) is None
    device.device_info.is_nvr = False
    assert explorer.nvr_track_request(device, 3, uri, start, end) is None


@pytest.mark.parametrize("kind,trial", [
    ("live", None), ("playback", None), ("playback", "accepted"), ("playback", "rejected"),
])
async def test_continuous_stream_revocation(monkeypatch, kind, trial):
    owner = SimpleNamespace(id="alice", is_admin=True, is_active=True)
    device = SimpleNamespace(async_stream_source=AsyncMock(return_value="rtsp://127.0.0.1/local"))
    session = dict(user=owner, entry="rec", channel=1, kind=kind, worker=None,
                   pipe=(device, "rtsp://127.0.0.1/recording", False), seen=monotonic())
    temporary = SimpleNamespace(close=AsyncMock())
    if trial:
        device.async_playback_source = AsyncMock(return_value=("rtsp://127.0.0.1/track", temporary))
        session["nvr_track"] = (device, "/Streaming/tracks/101")
    ex = SimpleNamespace(prune=lambda: None, hass=Mock(), active={"token": session}, data={"policy": {}})
    view = explorer.ExplorerStreamView(ex)

    class Request(dict):
        remote = "192.0.2.1"

    async def revoke(size):
        del ex.active["token"]
        return b"after revocation"

    proc = Mock(returncode=None, communicate=AsyncMock())
    proc.stdout.read = revoke
    output = Mock(prepare=AsyncMock(), write=AsyncMock())
    monkeypatch.setattr(live_pipe, "async_setup_component", AsyncMock(return_value=True))
    monkeypatch.setattr("homeassistant.components.ffmpeg.get_ffmpeg_manager", lambda _: SimpleNamespace(binary="ffmpeg"))
    monkeypatch.setattr(live_pipe, "read_init", AsyncMock(return_value=b"init"))
    monkeypatch.setattr(live_pipe, "get_codec_string", lambda _: "avc1.42c01e")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=proc))
    monkeypatch.setattr(web, "StreamResponse", Mock(return_value=output))
    if trial == "rejected":
        live_pipe.read_init.side_effect = [ValueError("no header"), b"init"]
    with pytest.raises(web.HTTPNotFound):
        await view.get(Request({explorer.KEY_HASS_USER: SimpleNamespace(id="bob")}), "token", "live.mp4")
    assert await view.get(Request({explorer.KEY_HASS_USER: owner}), "token", "live.mp4") is output
    if kind == "playback":
        device.async_stream_source.assert_not_awaited()
        expected = "track" if trial == "accepted" else "recording"
        assert f"rtsp://127.0.0.1/{expected}" in asyncio.create_subprocess_exec.call_args.args
        mode = web.StreamResponse.call_args.kwargs["headers"]["X-Hik-Playback-Mode"]
        assert mode == ("track-time" if trial == "accepted" else "indexed")
        if trial:
            device.async_playback_source.assert_awaited_once_with("/Streaming/tracks/101", 1)
            temporary.close.assert_awaited_once()
    output.write.assert_awaited_once_with(b"init")
    assert proc.kill.call_count == proc.communicate.await_count == (2 if trial == "rejected" else 1)


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_daily_check_keeps_profiles_on_partial_inventory(hass, init_integration, monkeypatch):
    from datetime import timedelta
    from unittest.mock import patch

    device = init_integration.runtime_data
    existing = list(device.cameras)
    timer = Mock(return_value=Mock())
    monkeypatch.setattr(discovery, "async_track_time_interval", timer)
    discovery.schedule_discovery(hass, init_integration)
    _, run, interval = timer.call_args.args
    assert interval == timedelta(days=1)
    with patch.object(type(device), "get_cameras", AsyncMock(side_effect=TimeoutError)):
        await run(None)
    assert device.cameras == existing
    with patch.object(type(device), "get_cameras", AsyncMock()):
        await run(None)
    assert device.cameras == existing


async def test_live_pipe_limits_initialization():
    reader = asyncio.StreamReader()
    reader.feed_data((1024 * 1024).to_bytes(4, "big") + b"moov")
    with pytest.raises(ValueError):
        await live_pipe.read_init(reader)

@pytest.mark.parametrize("codec", ["libx264", "libx265"])
async def test_late_viewer_can_decode_last_group(codec):
    from custom_components.hik_assistant.shared_video import Feed, fragment

    ffmpeg = pytest.importorskip("imageio_ffmpeg").get_ffmpeg_exe()
    relay = TranscodeRelay(ffmpeg, "", copy_video=True)
    args = relay.output_arguments(fragmented=True, native_hevc=codec == "libx265", ptz=True)
    source = subprocess.check_output([ffmpeg, "-v", "error", "-f", "lavfi", "-i",
        "testsrc2=size=320x180:rate=15", "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono",
        "-t", "3", "-c:v", codec, "-threads", "2", "-g", "15", "-bf", "0",
        *(["-x265-params", "pools=2:log-level=error"] if codec == "libx265" else []),
        "-c:a", "pcm_mulaw", "-f", "matroska", "-"])
    data = subprocess.check_output([ffmpeg, "-v", "error", "-i", "-", *args], input=source)
    reader = asyncio.StreamReader()
    reader.feed_data(data)
    reader.feed_eof()
    init = await live_pipe.read_init(reader)
    feed = Feed()
    groups = 0
    while True:
        try:
            sync, packet = await fragment(reader)
        except asyncio.IncompleteReadError:
            break
        groups += int(sync)
        feed.publish(sync, packet)
    # Audio interleaving may coalesce several frames into one fragment.
    assert groups >= 2
    assert feed.history[0][1] and feed.history[0][0] > 1
    decoded = subprocess.check_output([ffmpeg, "-v", "error", "-xerror", "-i", "-", "-map", "0:v",
        "-frames:v", "1", "-f", "rawvideo", "-"], input=init+b"".join(row[2] for row in feed.history))
    assert len(decoded) == 320*180*3//2


async def test_shared_feed_boundaries_and_expiry(hass, monkeypatch):
    from custom_components.hik_assistant.shared_video import Feed, Pool

    async def produce(self, *args):
        await asyncio.Event().wait()

    monkeypatch.setattr(Feed, "run", produce)
    pool = Pool(hass)
    def get(ch, priority=False):
        return pool.acquire(("nvr", ch), None, ch, None, False, False, False, warm=True, priority=priority)
    one = get(1)
    assert one is get(1)
    for ch in range(2,8):
        assert get(ch)
    assert get(8) is None
    assert get(8, True)
    assert len(pool.feeds) == 7
    pending = pool.acquire(("nvr", 8), None, 8, None, False, False, False)
    assert get(9, True)
    assert pool.feeds[("nvr", 8)] is pending
    await pool.close_entry("nvr")
    assert not pool.feeds


async def test_shared_feed_checks_each_viewer(monkeypatch):
    from custom_components.hik_assistant.shared_video import Feed

    feed = Feed()
    feed.init, feed.codecs = b"init", "avc1.42c01e"
    feed.publish(True,b"sync")
    feed.publish(False,b"next")
    first, second = [], []
    def output(**kwargs):
        writer = Mock(prepare=AsyncMock())
        async def write(data):
            bucket.append(data)
        bucket = second if first else first
        writer.write = write
        return writer

    monkeypatch.setattr(web, "StreamResponse", output)
    async def send(bucket, count):
        return await feed.serve(None,lambda:len(bucket)<count)
    first_task = asyncio.create_task(send(first,2))
    await asyncio.sleep(0)
    second_task = asyncio.create_task(send(second,3))
    await asyncio.sleep(0)
    feed.publish(False,b"revoked")
    await asyncio.gather(first_task,second_task)
    assert first == [b"init", b"sync"]
    assert second == [b"init", b"sync", b"next"]
    assert not feed.readers

async def test_active_viewer_keeps_tail_on_keyframe(monkeypatch):
    from custom_components.hik_assistant.shared_video import Feed

    feed = Feed()
    feed.init, feed.codecs = b"init", "avc1.42c01e"
    feed.publish(True, b"first")
    sent = []

    async def write(chunk):
        sent.append(chunk)
        if chunk == b"first":
            feed.publish(False, b"last")
            feed.publish(True, b"sync")

    writer = Mock(prepare=AsyncMock(), write=write)
    monkeypatch.setattr(web, "StreamResponse", Mock(return_value=writer))
    await feed.serve(None, lambda: len(sent) < 4)
    assert sent == [b"init", b"first", b"last", b"sync"]
    assert [item[2] for item in feed.history] == [b"sync"]
