"""Tests for CCTV notification presence gating without sending real notifications."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.hikvision_next.presence import all_away, setup_presence


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        ({"person.a": "not_home", "device_tracker.b": "away"}, True),
        ({"person.a": "home", "device_tracker.b": "away"}, False),
        ({"person.a": "not_home", "device_tracker.b": "unknown"}, False),
        ({"person.a": "not_home"}, False),
    ],
)
def test_all_away_requires_known_away_states(states, expected):
    """Suppress alerts when any selected presence is home or unknown."""
    hass = SimpleNamespace(states=SimpleNamespace(get=lambda key: (
        SimpleNamespace(state=states[key]) if key in states else None
    )))
    assert all_away(hass, ["person.a", "device_tracker.b"]) is expected
    assert not all_away(hass, [])


@pytest.mark.parametrize("presence,service,expected", [
    ("home", "notify.mobile_app_test", False),
    ("unknown", "notify.mobile_app_test", False),
    ("not_home", "", False),
    ("not_home", "notify.mobile_app_test", True),
])
async def test_notification_targets_only_configured_service(presence, service, expected):
    """Exercise routing with a mocked service and no real push delivery."""
    hass = SimpleNamespace(
        states=SimpleNamespace(get=lambda _: SimpleNamespace(state=presence)),
        bus=SimpleNamespace(async_listen=Mock(return_value=lambda: None)),
        services=SimpleNamespace(async_call=AsyncMock()),
        data={},
    )
    entry = SimpleNamespace(entry_id="entry", options={
        "presence_entities": ["person.a"], "notify_service": service,
    }, async_on_unload=Mock())
    setup_presence(hass, entry, SimpleNamespace())
    listener = hass.bus.async_listen.call_args.args[1]
    await listener(SimpleNamespace(data={"entry_id": "entry", "event_id": "motion"}))
    if expected:
        assert hass.services.async_call.await_args.args[:2] == ("notify", "mobile_app_test")
        assert hass.services.async_call.await_count == 1
    else:
        hass.services.async_call.assert_not_awaited()
