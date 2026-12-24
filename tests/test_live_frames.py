"""Live preview fallback and shared extraction tests."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.hik_assistant.live_frames import LiveFrames, preview_image


async def test_preview_uses_jpeg_before_stream_fallback():
    frames = LiveFrames(None, None)
    frames.frame = AsyncMock(return_value=b"\xff\xd8frame")
    device = SimpleNamespace(get_camera_image=AsyncMock(side_effect=[b"\xff\xd8jpeg", b"<error/>"]),
                             live_frames=frames)
    stream = SimpleNamespace(id=101)
    assert await preview_image(device, stream, 1, 640, 360) == b"\xff\xd8jpeg"
    frames.frame.assert_not_awaited()
    assert await preview_image(device, stream, 1, 640, 360) == b"\xff\xd8frame"
    frames.frame.assert_awaited_once_with(stream, 1, 640)
    assert await preview_image(device, stream, 1, 640, 360) == b"\xff\xd8frame"
    assert device.get_camera_image.await_count == 2


async def test_shared_live_frame_survives_one_viewer_cancelling(monkeypatch):
    frames = LiveFrames(None, None)
    started, finish = asyncio.Event(), asyncio.Event()

    async def extract(*args):
        started.set()
        await finish.wait()
        return b"\xff\xd8jpeg"

    capture = AsyncMock(side_effect=extract)
    monkeypatch.setattr(frames, "_extract", capture)
    stream = SimpleNamespace(id=101)
    first = asyncio.create_task(frames.frame(stream, 1, 640))
    await started.wait()
    second = asyncio.create_task(frames.frame(stream, 1, 640))
    await asyncio.sleep(0)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    finish.set()
    assert await second == b"\xff\xd8jpeg"
    assert await frames.frame(stream, 1, 640) == b"\xff\xd8jpeg"
    capture.assert_awaited_once()
    await frames.close()


async def test_failed_frame_is_cached_and_unload_cancels_pending(monkeypatch):
    frames = LiveFrames(None, None)
    capture = AsyncMock(side_effect=ValueError("unavailable"))
    monkeypatch.setattr(frames, "_extract", capture)
    stream = SimpleNamespace(id=101)
    assert await frames.frame(stream, 1) is None
    assert await frames.frame(stream, 1) is None
    capture.assert_awaited_once()
    started = asyncio.Event()

    async def block(*args):
        started.set()
        await asyncio.Future()

    monkeypatch.setattr(frames, "_extract", block)
    task = asyncio.create_task(frames.frame(stream, 2))
    await started.wait()
    await frames.close()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not frames.cache and not frames.pending
