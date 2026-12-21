"""Tests for continuous video conversion."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.hikvision_next.transcode import TranscodeRelay


@pytest.mark.parametrize("chunks", [[b"transport-stream", b""], [b""]])
async def test_conversion_uses_video_only_even_when_decoding_fails(monkeypatch, chunks):
    relay = TranscodeRelay("ffmpeg", "rtsp://127.0.0.1/camera")
    process = SimpleNamespace(
        stdout=SimpleNamespace(read=AsyncMock(side_effect=chunks)),
        stderr=SimpleNamespace(read=AsyncMock(return_value=b"")),
        returncode=0,
    )
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr("asyncio.create_subprocess_exec", spawn)
    reader = SimpleNamespace(readuntil=AsyncMock(
        return_value=f"GET /{relay.token} HTTP/1.1\r\n\r\n".encode()))
    writer = SimpleNamespace(write=MagicMock(), drain=AsyncMock(), close=MagicMock(), wait_closed=AsyncMock())
    await relay._accept(reader, writer)
    spawn.assert_awaited_once()
    args = spawn.await_args.args
    assert "rtsp://127.0.0.1/camera" in args
    assert "-xerror" not in args and "explode" not in args and "image2pipe" not in args
    writer.close.assert_called_once()
