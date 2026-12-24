"""Exercise bounded stream diagnostics without exposing recorder credentials."""

import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.hik_assistant import stream_probe


@pytest.mark.parametrize(("log", "code", "status", "expected"), [
    (b"mean_volume: -25.0 dB\nmax_volume: -8.0 dB", 0, {},
     {"state": "decoded", "mean_db": -25.0, "peak_db": -8.0}),
    (b"private input", 1, {"state": "encrypted"}, {"state": "encrypted_audio"}),
    (b"private input", 1, {"state": "none"}, {"state": "no_audio"}),
])
def test_audio_summary_excludes_decoder_logs(log, code, status, expected):
    assert stream_probe.audio_result(log, code, status) == expected


async def test_audio_test_decodes_and_closes_relay(monkeypatch):
    relay = SimpleNamespace(start=AsyncMock(return_value="rtsp://127.0.0.1/private"),
                            close=AsyncMock(), failure=None, audio_status={"state": "clear"})
    process = SimpleNamespace(returncode=0, communicate=AsyncMock(
        return_value=(b"", b"mean_volume: -22.0 dB\nmax_volume: -4.0 dB")))
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr(stream_probe, "LiveRelay", Mock(return_value=relay))
    monkeypatch.setattr("homeassistant.setup.async_setup_component", AsyncMock(return_value=True))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    device = SimpleNamespace(device_info=SimpleNamespace(ip_address="192.0.2.1"), rtsp_port_forced=554,
                             username="user", password="secret")
    result = await stream_probe.probe_stream(None, device, SimpleNamespace(options={}),
                                             SimpleNamespace(id=1), SimpleNamespace(id=101), kind="audio")
    assert result == {"state": "decoded", "mean_db": -22.0, "peak_db": -4.0}
    assert "volumedetect" in spawn.await_args.args
    relay.close.assert_awaited_once()


@pytest.fixture(autouse=True)
def mock_ffmpeg_module(monkeypatch):
    """Keep unit tests independent of the optional Home Assistant FFmpeg package."""
    module = SimpleNamespace(get_ffmpeg_manager=lambda _: SimpleNamespace(binary="ffmpeg"))
    monkeypatch.setitem(sys.modules, "homeassistant.components.ffmpeg", module)


@pytest.mark.parametrize(("output", "failure", "state", "frames"), [
    (b"frame=3\nprogress=end\n", None, "decoded", 3),
    (b"frame=0\n", "rejected", "relay_rejected", 0),
    (b"frame=0\n", None, "no_frames", 0),
])
async def test_video_test_closes_private_relay(monkeypatch, output, failure, state, frames):
    relay = SimpleNamespace(start=AsyncMock(return_value="rtsp://127.0.0.1/private"),
                            close=AsyncMock(), failure=failure)
    factory = Mock(return_value=relay)
    process = SimpleNamespace(communicate=AsyncMock(return_value=(output, None)), returncode=0)
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr(stream_probe, "LiveRelay", factory)
    monkeypatch.setattr("homeassistant.setup.async_setup_component", AsyncMock(return_value=True))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    device = SimpleNamespace(device_info=SimpleNamespace(ip_address="192.0.2.1"), rtsp_port_forced=None,
                             protocols=SimpleNamespace(rtsp_port=554), username="user", password="secret")
    entry = SimpleNamespace(options={"verification_code": "private"})
    result = await stream_probe.probe_stream(None, device, entry, SimpleNamespace(id=1), SimpleNamespace(id=101))
    assert result == {"state": state, "frames": frames}
    relay.close.assert_awaited_once()
    assert "secret" not in str(result) and "private" not in str(result)
    assert spawn.await_args.args[0] == "ffmpeg"


async def test_video_test_timeout_kills_process(monkeypatch):
    async def hang():
        await asyncio.sleep(10)
    relay = SimpleNamespace(start=AsyncMock(return_value="rtsp://127.0.0.1/private"), close=AsyncMock(), failure=None)
    process = SimpleNamespace(communicate=hang, returncode=None, kill=Mock(), wait=AsyncMock())
    monkeypatch.setattr(stream_probe, "LiveRelay", Mock(return_value=relay))
    monkeypatch.setattr("homeassistant.setup.async_setup_component", AsyncMock(return_value=True))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=process))
    device = SimpleNamespace(device_info=SimpleNamespace(ip_address="192.0.2.1"), rtsp_port_forced=554,
                             username="user", password="secret")
    result = await stream_probe.probe_stream(None, device, SimpleNamespace(options={}),
                                           SimpleNamespace(id=1), SimpleNamespace(id=101), timeout=0.01)
    assert result["state"] == "timeout"
    process.kill.assert_called_once()
    process.wait.assert_awaited_once()
    relay.close.assert_awaited_once()
