"""Test event notifications."""

import pytest
from http import HTTPStatus
from homeassistant.core import HomeAssistant, Event
from custom_components.hik_assistant.notifications import EventNotificationsView, event_timestamp
from custom_components.hik_assistant.const import HIKVISION_EVENT, RTSP_PORT_FORCED
from pytest_homeassistant_custom_component.common import MockConfigEntry
from unittest.mock import MagicMock
from tests.conftest import load_fixture, TEST_HOST_IP, TEST_CONFIG, TEST_CONFIG_OUTSIDE_NETWORK
from homeassistant.const import (
    STATE_ON,
    STATE_OFF
)


@pytest.mark.parametrize(("value", "expected"), [
    ("2026-07-01T12:00:00", "2026-07-01T11:00:00+00:00"),
    ("2026-07-01T12:00:00+02:00", "2026-07-01T10:00:00+00:00"),
    ("2026-07-01T12:00:00Z", "2026-07-01T12:00:00+00:00"),
    ("2026-10-25T01:30:00", None),
    ("2026-03-29T01:30:00", None),
    ("invalid", None), (None, None),
])
def test_event_timestamp_respects_local_zone_and_clock_changes(value, expected):
    from zoneinfo import ZoneInfo

    result = event_timestamp(value, zone=ZoneInfo("Europe/London"))
    assert (result.isoformat() if result else None) == expected


async def test_concurrent_alerts_keep_their_own_device(monkeypatch):
    """Interleaved source checks must not route one recorder's event to another."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    view = EventNotificationsView(Mock())
    devices = {address: SimpleNamespace(address=address) for address in ("a", "b")}
    ready = asyncio.Event()
    entered = []

    async def source_matches(device, address):
        entered.append(address)
        if len(entered) == 2:
            ready.set()
        await ready.wait()
        return device is devices[address]

    async def get_device(address, alert):
        return devices[address]

    monkeypatch.setattr(view, "get_isapi_device", get_device)
    monkeypatch.setattr(view, "source_matches", source_matches)
    monkeypatch.setattr(view, "parse_event_request", AsyncMock(return_value=("<event />", None)))
    monkeypatch.setattr(view, "process_plate_event", AsyncMock(return_value=False))
    monkeypatch.setattr("custom_components.hik_assistant.notifications.ISAPIClient.parse_event_notification",
                        lambda _: SimpleNamespace())
    update, trigger = Mock(), Mock()
    monkeypatch.setattr(view, "update_alert_channel", update)
    monkeypatch.setattr(view, "trigger_sensor", trigger)
    responses = await asyncio.gather(*(view.post(SimpleNamespace(remote=a)) for a in devices))
    assert all(r.status == HTTPStatus.OK for r in responses)
    assert {call.args[0].address for call in trigger.call_args_list} == {"a", "b"}
    assert {call.args[0].address for call in update.call_args_list} == {"a", "b"}


def mock_event_notification(file) -> MagicMock:
    """Mock incoming event notification request."""

    mock_request = MagicMock()
    mock_request.headers = {
        'Content-Type': 'application/xml; charset="UTF-8"',
    }
    mock_request.remote = TEST_HOST_IP
    async def read():
        payload = load_fixture("ISAPI/EventNotificationAlert", file)
        return payload.encode()
    mock_request.read = read
    return mock_request


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_nvr_intrusion_detection_alert(
    hass: HomeAssistant, init_integration: MockConfigEntry,
) -> None:
    """Test incoming intrusion detection event alert from nvr."""

    entity_id = "binary_sensor.hik_assistant_ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_2_fielddetection"
    bus_events = []
    def bus_event_listener(event: Event) -> None:
        bus_events.append(event)
    hass.bus.async_listen(HIKVISION_EVENT, bus_event_listener)

    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_OFF

    view = EventNotificationsView(hass)
    mock_request = mock_event_notification("nvr_2_fielddetection")
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK
    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_ON

    await hass.async_block_till_done()
    assert len(bus_events) == 1
    data = bus_events[0].data
    assert data["channel_id"] == 2
    assert data["event_id"] == "fielddetection"
    assert data["camera_name"] == "home"


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_alert_forwarded_without_enabled_sensor(hass, init_integration, monkeypatch):
    """Notifications still work when the matching binary sensor is disabled."""
    from types import SimpleNamespace
    from custom_components.hik_assistant import notifications

    monkeypatch.setattr(notifications, "async_get", lambda _: SimpleNamespace(
        async_get_entity_id=lambda *args: None))
    events = []
    hass.bus.async_listen(HIKVISION_EVENT, lambda event: events.append(event.data))
    view = EventNotificationsView(hass)
    response = await view.post(mock_event_notification("nvr_2_fielddetection"))
    await hass.async_block_till_done()
    assert response.status == HTTPStatus.OK
    assert len(events) == 1
    assert events[0]["channel_id"] == 2
    assert "time" in events[0]


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_alert_rejects_unexpected_source(hass, init_integration):
    request = mock_event_notification("nvr_2_fielddetection")
    request.remote = "192.0.2.20"
    events = []
    hass.bus.async_listen(HIKVISION_EVENT, lambda event: events.append(event))
    response = await EventNotificationsView(hass).post(request)
    await hass.async_block_till_done()
    assert response.status == HTTPStatus.FORBIDDEN
    assert not events


@pytest.mark.parametrize("init_integration", ["DS-2CD2386G2-IU"], indirect=True)
async def test_ipc_intrusion_detection_alert(
    hass: HomeAssistant, init_integration: MockConfigEntry,
) -> None:
    """Test incoming intrusion detection event alert from ip camera."""

    entity_id = "binary_sensor.hik_assistant_ds_2cd2386g2_iu00000000aawrj00000000_1_fielddetection"

    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_OFF

    view = EventNotificationsView(hass)
    mock_request = mock_event_notification("ipc_1_fielddetection")
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK
    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_ON


@pytest.mark.parametrize("init_integration", ["DS-2TD1228-2-QA"], indirect=True)
async def test_ipc_motion_detection_on_thermometry_channel_alert(
    hass: HomeAssistant, init_integration: MockConfigEntry,
) -> None:
    """Test incoming motion detection event alert on thermometry channel from ip multi channel camera."""

    entity_id = "binary_sensor.hik_assistant_ds_2td1228_2_qa_xxxxxxxxxxxxxxxxxx_2_motiondetection"

    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_OFF

    view = EventNotificationsView(hass)
    mock_request = mock_event_notification("ipc_thermometry_motiondetection")
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK
    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_ON


@pytest.mark.parametrize("init_integration", ["DS-2CD2146G2-ISU"], indirect=True)
async def test_field_detection_alert(
    hass: HomeAssistant, init_integration: MockConfigEntry,
) -> None:
    """Test incoming field detection event with detection target."""

    entity_id = "binary_sensor.hik_assistant_ds_2cd2146g2_isu00000000aawrg00000000_1_fielddetection"
    bus_events = []
    def bus_event_listener(event: Event) -> None:
        bus_events.append(event)
    hass.bus.async_listen(HIKVISION_EVENT, bus_event_listener)

    view = EventNotificationsView(hass)
    mock_request = mock_event_notification("fielddetection_human")
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK
    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_ON

    await hass.async_block_till_done()
    assert len(bus_events) == 1
    data = bus_events[0].data
    assert data["channel_id"] == 1
    assert data["event_id"] == "fielddetection"
    assert data["detection_target"] == "human"
    assert data["region_id"] == 3

    mock_request = mock_event_notification("fielddetection_vehicle")
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK
    assert (sensor := hass.states.get(entity_id))
    assert sensor.state == STATE_ON

    await hass.async_block_till_done()
    assert len(bus_events) == 2
    data = bus_events[1].data
    assert data["channel_id"] == 1
    assert data["event_id"] == "fielddetection"
    assert data["detection_target"] == "vehicle"
    assert data["region_id"] == 2


@pytest.mark.parametrize(
    "init_multi_device_integration",
    [
        [
            {"model": "DS-7608NXI-I2", "config": TEST_CONFIG},
            {"model": "DS-2CD2T46G2-ISU", "config": TEST_CONFIG_OUTSIDE_NETWORK},
            {"model": "DS-2CD2346G2-ISU", "config": {**TEST_CONFIG_OUTSIDE_NETWORK, RTSP_PORT_FORCED: 5152}},
            {"model": "DS-2CD2T86G2-ISU", "config": {**TEST_CONFIG_OUTSIDE_NETWORK, RTSP_PORT_FORCED: 5153}},
        ]
    ],
    indirect=True,
)
async def test_nvr_and_cam_notification_alert(
    hass: HomeAssistant,
    init_multi_device_integration: list[MockConfigEntry],
    monkeypatch,
) -> None:
    """Test incoming multiple notifications with 1 NVR in the same network et 3 cameras outside."""

    monkeypatch.setattr(EventNotificationsView, "get_ip", lambda self, host: TEST_HOST_IP)
    """A NVR IN THE SAME NETWORK without macAddress in notification"""
    entity_nvr_1_id = "binary_sensor.hik_assistant_ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_2_fielddetection"

    """ANOTHER CAMERAS OUTSIDE THE NETWORK with macAddress in notification"""
    entity_cam_1_id = "binary_sensor.hik_assistant_ds_2cd2t46g2_isu_sl00000000aawrg00000000_1_io"
    entity_cam_2_id = "binary_sensor.hik_assistant_ds_2cd2346g2_isu_sl00000000aawrj00000000_1_io"
    entity_cam_3_id = "binary_sensor.hik_assistant_ds_2cd2t86g2_isu_sl00000000aawrae0000000_1_io"

    bus_events = []

    def bus_event_listener(event: Event) -> None:
        bus_events.append(event)

    hass.bus.async_listen(HIKVISION_EVENT, bus_event_listener)

    assert (sensor_cam_1 := hass.states.get(entity_cam_1_id))
    assert (sensor_cam_2 := hass.states.get(entity_cam_2_id))
    assert (sensor_cam_3 := hass.states.get(entity_cam_3_id))
    assert (sensor_nvr_1 := hass.states.get(entity_nvr_1_id))
    assert sensor_cam_1.state == STATE_OFF
    assert sensor_cam_2.state == STATE_OFF
    assert sensor_cam_3.state == STATE_OFF
    assert sensor_nvr_1.state == STATE_OFF

    """NOTIFICATION ON CAM 3 SENSOR"""
    view = EventNotificationsView(hass)
    mock_request = mock_event_notification("cam3_DS-2CD2T86G2-ISU_io_notification")
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK

    assert (sensor_cam_1 := hass.states.get(entity_cam_1_id))
    assert (sensor_cam_2 := hass.states.get(entity_cam_2_id))
    assert (sensor_cam_3 := hass.states.get(entity_cam_3_id))
    assert (sensor_nvr_1 := hass.states.get(entity_nvr_1_id))
    assert sensor_cam_1.state == STATE_OFF
    assert sensor_cam_2.state == STATE_OFF
    assert sensor_cam_3.state == STATE_ON
    assert sensor_nvr_1.state == STATE_OFF

    """NOTIFICATION ON CAM 1 SENSOR"""
    view = EventNotificationsView(hass)
    mock_request = mock_event_notification("cam1_DS-2CD2T46G2-ISU_io_notification")
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK

    assert (sensor_cam_1 := hass.states.get(entity_cam_1_id))
    assert (sensor_cam_2 := hass.states.get(entity_cam_2_id))
    assert (sensor_cam_3 := hass.states.get(entity_cam_3_id))
    assert (sensor_nvr_1 := hass.states.get(entity_nvr_1_id))
    assert sensor_cam_1.state == STATE_ON
    assert sensor_cam_2.state == STATE_OFF
    assert sensor_cam_3.state == STATE_ON
    assert sensor_nvr_1.state == STATE_OFF

    """NOTIFICATION WITHOUT MAC ADDRESS ON NVR"""
    view = EventNotificationsView(hass)
    mock_request = mock_event_notification("nvr_2_fielddetection")
    response = await view.post(mock_request)

    assert response.status == HTTPStatus.OK


    assert (sensor_cam_1 := hass.states.get(entity_cam_1_id))
    assert (sensor_cam_2 := hass.states.get(entity_cam_2_id))
    assert (sensor_cam_3 := hass.states.get(entity_cam_3_id))
    assert (sensor_nvr_1 := hass.states.get(entity_nvr_1_id))
    assert sensor_cam_1.state == STATE_ON
    assert sensor_cam_2.state == STATE_OFF
    assert sensor_cam_3.state == STATE_ON
    assert sensor_nvr_1.state == STATE_ON


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
@pytest.mark.parametrize(("raw", "kind"), [
    ("fielddetection", "intrusion_detection"), ("intrusionDetection", "intrusion_detection"),
    ("linedetection", "line_crossing"), ("lineCrossingDetection", "line_crossing"),
])
async def test_camera_detections(hass, init_integration, raw, kind):
    """Real notification parsing, channel isolation and repeated detections."""
    import asyncio
    from unittest.mock import AsyncMock

    view = EventNotificationsView(hass)
    request = mock_event_notification("nvr_2_fielddetection")
    xml = (await request.read()).decode().replace("fielddetection", raw)
    request.read = AsyncMock(return_value=xml.encode())
    before = {s.entity_id: s.state for s in hass.states.async_all("event")}
    for _ in range(2):
        await asyncio.sleep(0.005)
        assert (await view.post(request)).status == HTTPStatus.OK
        await hass.async_block_till_done()
        changed = [s for s in hass.states.async_all("event") if before[s.entity_id] != s.state]
        assert len(changed) == 1
        state = changed[0]
        assert state.attributes["channel_id"] == 2
        assert state.attributes["event_type"] == kind
        assert "snapshot" not in state.attributes
        before[state.entity_id] = state.state


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_alert_feed_and_push(hass, init_integration, monkeypatch):
    """Split XML interleaved with binary data, then duplicate by push."""
    import asyncio
    from contextlib import asynccontextmanager
    from custom_components.hik_assistant.alert_feed import listen

    device = init_integration.runtime_data
    request = mock_event_notification("nvr_2_fielddetection")
    xml = await request.read()
    xml = xml[xml.index(b"<EventNotificationAlert"):]
    ready = asyncio.Event()
    closed = asyncio.Event()

    async def chunks():
        yield b"multipart" + bytes(200000) + xml[:12]
        yield xml[12:] + bytes(500)
        ready.set()
        await asyncio.Event().wait()

    @asynccontextmanager
    async def stream(method, url, **kwargs):
        assert method == "GET" and url.endswith("/ISAPI/Event/notification/alertStream")
        assert kwargs["auth"] is device._auth_method and not kwargs["follow_redirects"]
        try:
            yield MagicMock(status_code=200, aiter_bytes=chunks)
        finally:
            closed.set()

    monkeypatch.setattr(device._session, "stream", stream)
    task = asyncio.create_task(listen(hass, device))
    try:
        await asyncio.wait_for(ready.wait(), 2)
        await hass.async_block_till_done()
        assert device.feed_connected
        events = [s for s in hass.states.async_all("event") if s.attributes.get("event_type")]
        assert len(events) == 1
        assert events[0].attributes["event_type"] == "intrusion_detection"
        await asyncio.sleep(.01)
        await EventNotificationsView(hass).post(request)
        await hass.async_block_till_done()
        assert hass.states.get(events[0].entity_id).state == events[0].state
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert closed.is_set() and not device.feed_connected
