"""Tests for CCTV automation services."""

from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.hik_assistant.const import DOMAIN


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_automation_search_and_mark(hass, init_integration, monkeypatch):
    from custom_components.hik_assistant import explorer, presence

    monkeypatch.setattr(explorer, "recorder_plates", AsyncMock(return_value=(
        [{"licensePlate": "ABC123", "image": {"filePath": "/picture"}}],
        {"id": "cursor", "offset": 100})))
    monkeypatch.setattr(explorer, "text_search", AsyncMock(return_value={"targetInfo": [
        {"channelID": 1, "targetType": "vehicle", "imageURL": "private"},
        {"channelID": 9, "targetType": "vehicle"}]}))
    monkeypatch.setattr(presence, "recorded_event_image", AsyncMock(return_value=b"jpeg"))
    picture = AsyncMock(return_value={"targetInfo": [{"channelID": 1, "similarity": 90}]})
    monkeypatch.setattr(explorer, "picture_search", picture)
    update = AsyncMock()
    monkeypatch.setattr(explorer, "update_recorder_plate", update)
    base = {"config_entry_id": init_integration.entry_id, "channel": 1,
            "start": "2026-01-01T12:00:00Z", "end": "2026-01-01T13:00:00Z"}
    result = await hass.services.async_call(DOMAIN, "search_plates", base, blocking=True, return_response=True)
    assert result["detections"] == [{"licensePlate": "ABC123"}]
    assert result["next_page"]["offset"] == 100
    search = {k: v for k, v in base.items() if k != "channel"} | {"channels": [1]}
    result = await hass.services.async_call(DOMAIN, "search_acuseek", search | {"text": "blue car"},
                                           blocking=True, return_response=True)
    assert result["results"] == [{"channelID": 1, "targetType": "vehicle"}]
    result = await hass.services.async_call(DOMAIN, "search_acusearch", search | {
        "source_channel": 1, "event_time": "2026-01-01T12:10:00Z", "type": "vehicle"},
        blocking=True, return_response=True)
    assert result["results"][0]["similarity"] == 90
    assert picture.await_args.args[1]["image"] == b"jpeg"
    await hass.services.async_call(DOMAIN, "mark_plate", {
        "config_entry_id": init_integration.entry_id, "channel": 1,
        "plate": "abc123", "label": "Reviewed", "nvr_list": "allow"}, blocking=True)
    update.assert_awaited_once()
    assert hass.data[f"{DOMAIN}_explorer"].data["marks"][f"{init_integration.entry_id}:1"]["ABC123"] == "Reviewed"
    await hass.services.async_call(DOMAIN, "mark_plate", {
        "config_entry_id": init_integration.entry_id, "channel": 1, "plate": "def456",
        "label": "Visitor", "nvr_list": "block", "nvr_scope": "channel"}, blocking=True)
    assert update.await_args.args[2:] == ("DEF456", 0)
    assert update.await_args.kwargs == {"channel": 1}
    with pytest.raises(HomeAssistantError, match="Choose an NVR list"):
        await hass.services.async_call(DOMAIN, "mark_plate", {
            "config_entry_id": init_integration.entry_id, "channel": 1, "plate": "xyz",
            "label": "Review", "nvr_scope": "channel"}, blocking=True)


def test_search_window_requires_timezone_and_bounds():
    from custom_components.hik_assistant.automation import search_window

    with pytest.raises(HomeAssistantError):
        search_window("2026-01-01T12:00:00", "2026-01-01T13:00:00Z", 7)
    with pytest.raises(HomeAssistantError):
        search_window("2026-01-01T12:00:00Z", "2026-02-01T13:00:00Z", 7)
