"""Recorded event preview fallback and shared extraction tests."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import web

from custom_components.hik_assistant import explorer, presence
from custom_components.hik_assistant.recorded_previews import RecordedPreviews


def test_motion_without_picture_gets_scoped_recorded_reference(monkeypatch):
    monkeypatch.setattr(explorer, "Store", Mock())
    ex = explorer.Explorer(None)
    events = [{"type": "VMD", "time": "2026-01-01T12:00:00+00:00"},
              {"type": "peopleDetection", "time": "2026-01-01T12:00:01+00:00",
               "image": {"filePath": "/picture?id=1"}}]
    user = SimpleNamespace(id="alice")
    ex.attach_images(events, user, "rec", 1, "acusearch", require_playback=True)
    ex.attach_recorded_previews(events, user, "rec", 1, "acusearch")
    for event in events:
        ref = ex.images[event["image"]["previewToken"]]
        assert ref["user"] == "alice" and ref["channel"] == 1
        assert ref["requires_playback"] and ref["recorded_time"] == event["time"]
    assert "path" not in ex.images[events[0]["image"]["previewToken"]]
    assert ex.images[events[1]["image"]["previewToken"]]["path"] == "/picture?id=1"


async def test_recorded_preview_shares_capture_and_caches(monkeypatch):
    capture = AsyncMock(return_value=b"\xff\xd8frame")
    monkeypatch.setattr(presence, "recorded_event_image", capture)
    previews = RecordedPreviews(None)
    entry = SimpleNamespace(entry_id="rec", runtime_data=object())
    frames = await asyncio.gather(*(previews.frame(entry, 1, "time") for _ in range(4)))
    assert frames == [b"\xff\xd8frame"] * 4
    assert await previews.frame(entry, 1, "time") == frames[0]
    capture.assert_awaited_once_with(None, entry.runtime_data, 1, "time")


async def test_missing_recording_backs_off_and_returns_not_found(monkeypatch):
    capture = AsyncMock(return_value=None)
    monkeypatch.setattr(presence, "recorded_event_image", capture)
    previews = RecordedPreviews(None)
    entry = SimpleNamespace(entry_id="rec", runtime_data=object())
    view = explorer.ExplorerImageView(SimpleNamespace(recorded_previews=previews))
    for _ in range(2):
        with pytest.raises(web.HTTPNotFound):
            await view.recorded_response(entry, {"channel": 1, "recorded_time": "time"})
    capture.assert_awaited_once()
