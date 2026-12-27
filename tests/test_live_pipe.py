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


@pytest.mark.parametrize("kind", ["live", "playback"])
async def test_continuous_stream_revocation(monkeypatch, kind):
    owner = SimpleNamespace(id="alice", is_admin=True, is_active=True)
    device = SimpleNamespace(async_stream_source=AsyncMock(return_value="rtsp://127.0.0.1/local"))
    session = dict(user=owner, entry="rec", channel=1, kind=kind, worker=None,
                   pipe=(device, "rtsp://127.0.0.1/recording", False), seen=monotonic())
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
    with pytest.raises(web.HTTPNotFound):
        await view.get(Request({explorer.KEY_HASS_USER: SimpleNamespace(id="bob")}), "token", "live.mp4")
    assert await view.get(Request({explorer.KEY_HASS_USER: owner}), "token", "live.mp4") is output
    if kind == "playback":
        device.async_stream_source.assert_not_awaited()
        assert "rtsp://127.0.0.1/recording" in asyncio.create_subprocess_exec.call_args.args
    output.write.assert_awaited_once_with(b"init")
    proc.kill.assert_called_once()
    proc.communicate.assert_awaited_once()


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
