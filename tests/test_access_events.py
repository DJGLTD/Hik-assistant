"""Tests for the optional AK Access Control bridge."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.hikvision_next.access_events import (
    AccessFrames, history_events, linked_events, normalize_event,
)


def raw(**changes):
    return {"_key": "door:123", "_device_id": "door", "_device": "Gate",
            "_category": "access", "_t": 1700000000, "Type": "Card",
            "CardNo": "secret", "PIN": "1234", **changes}


def test_normalization_omits_credentials_and_rejects_bad_timestamps():
    event = normalize_event(raw())
    assert event["device"] == "door"
    assert event["time"] == "2023-11-14T22:13:20+00:00"
    assert "secret" not in str(event) and "1234" not in str(event)
    assert normalize_event(raw(_t=float("nan"))) is None
    assert normalize_event(raw(_device_id=None)) is None
    assert normalize_event(raw())["id"] == event["id"]


def test_history_is_optional_and_filtered():
    hass = SimpleNamespace(data={})
    assert history_events(hass) == []
    history = SimpleNamespace(snapshot=lambda: [raw(), raw(_key="other", _t=1700000100)])
    hass.data["akuvox_ac"] = {"access_history": history}
    assert len(history_events(hass, 1700000050, 1700000200)) == 1


def test_links_require_matching_device_camera_category_and_type():
    events = [normalize_event(raw())]
    link = {"device": "door", "entry": "nvr", "channel": 2, "category": "access", "type": "Card"}
    assert linked_events(events, [link], "nvr", 2) == events
    for changes in ({"device": "other"}, {"category": "call"}, {"type": "PIN"}):
        assert linked_events(events, [{**link, **changes}], "nvr", 2) == []
    assert linked_events(events, [link], "nvr", 1) == []
    assert linked_events(events, [link], "other", 2) == []
    assert linked_events(events, [{**link, "type": "all", "category": "all"}], "nvr", 2) == events


async def test_cached_frame_is_reused_without_recorder_access():
    frames = AccessFrames(SimpleNamespace(), SimpleNamespace())
    event = normalize_event(raw())
    entry = SimpleNamespace(entry_id="nvr", runtime_data=None)
    frames.frames[frames.key(event["id"], "nvr", 2)] = {"image": "an-image"}
    assert await frames.frame(event, entry, 2) == "an-image"


async def test_capture_requires_a_recording_at_the_event_time():
    frames = AccessFrames(SimpleNamespace(), SimpleNamespace())
    device = SimpleNamespace(get_camera_by_id=lambda channel: True, request=AsyncMock(return_value="<root/>"))
    entry = SimpleNamespace(entry_id="nvr", runtime_data=device)
    with pytest.raises(ValueError, match="No recording"):
        await frames.frame(normalize_event(raw()), entry, 2)
    assert not frames.frames
