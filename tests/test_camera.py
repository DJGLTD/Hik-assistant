"""Tests for camera platform."""

import pytest
import respx
import httpx
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from homeassistant.components.http.const import KEY_HASS_USER
from homeassistant.core import HomeAssistant
from homeassistant.const import STATE_IDLE
from homeassistant.components.camera.helper import get_camera_from_entity_id
from homeassistant.components.camera import DOMAIN as CAMERA_DOMAIN
from custom_components.hik_assistant.hikvision_device import HikvisionDevice
from custom_components.hik_assistant.live_relay import LiveRelay
from pytest_homeassistant_custom_component.common import MockConfigEntry
from tests.conftest import load_fixture
from tests.conftest import TEST_HOST
import homeassistant.helpers.entity_registry as er


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_native_camera_access_repair_requires_confirmation(hass, init_integration):
    """Legacy entries retain native cards until the administrator confirms restriction."""
    from homeassistant.helpers import issue_registry as ir
    from custom_components.hik_assistant.explorer import ExplorerView
    from custom_components.hik_assistant.repairs import async_create_fix_flow
    import json

    entry = init_integration
    entity_id = hass.states.async_entity_ids("camera")[0]
    key = ("hik_assistant", f"native_camera_access_{entry.entry_id}")
    issue = ir.async_get(hass).issues[key]
    assert issue.is_fixable
    assert not entry.options.get("panel_only", False)
    flow = await async_create_fix_flow(hass, key[1], {"entry_id": entry.entry_id})
    flow.hass = hass
    form = await flow.async_step_init()
    assert form["type"] == "form" and form["step_id"] == "confirm"
    assert not entry.options.get("panel_only", False)
    result = await flow.async_step_confirm({})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["panel_only"] is True
    assert key not in ir.async_get(hass).issues
    assert all(hass.states.get(entity_id).state == "unavailable"
               for entity_id in hass.states.async_entity_ids("camera"))
    # Existing Hik Assistant cards can still resolve their registry identity.
    user = SimpleNamespace(id="admin", is_admin=True)
    class Request:
        remote = "127.0.0.1"

        async def json(self):
            return {"action": "resolve_camera", "entity_id": entity_id}

        def __getitem__(self, key):
            if key == KEY_HASS_USER:
                return user
            raise KeyError(key)

    response = await ExplorerView(hass.data["hik_assistant_explorer"]).post(Request())
    assert json.loads(response.body)["entry"] == entry.entry_id


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_panel_only_removes_native_entities_and_blocks_native_stream(hass, init_integration):
    """Panel-only mode removes native endpoints while retaining policy-controlled access."""
    from aiohttp import web
    from custom_components.hik_assistant.explorer import ExplorerView

    entry = init_integration
    hass.config_entries.async_update_entry(entry, options={"panel_only": True})
    await hass.async_block_till_done()
    assert all(hass.states.get(entity_id).state == "unavailable"
               for entity_id in hass.states.async_entity_ids("camera"))
    assert all(hass.states.get(entity_id).state == "unavailable"
               for entity_id in hass.states.async_entity_ids("image"))
    view = ExplorerView(hass.data["hik_assistant_explorer"])
    user = SimpleNamespace(id="admin", name="Admin", is_admin=True)

    class Request:
        remote = "127.0.0.1"

        async def json(self):
            return {"action": "native_live", "entry": entry.entry_id, "channel": 1}

        def __getitem__(self, key):
            if key == KEY_HASS_USER:
                return user
            raise KeyError(key)

    with pytest.raises(web.HTTPNotFound):
        await view.post(Request())
    hass.config_entries.async_update_entry(entry, options={"panel_only": False})
    await hass.async_block_till_done()
    assert hass.states.async_entity_ids("camera")


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_channel_codes_reach_live_and_playback_relays(hass, init_integration, monkeypatch):
    """Use the selected channel code for both relay types."""
    device = init_integration.runtime_data
    monkeypatch.setattr(LiveRelay, "start", AsyncMock(return_value="rtsp://127.0.0.1/test"))
    hass.config_entries.async_update_entry(init_integration, options={
        "verification_code": "recorder", "camera_verification_codes": {"1": "camera", "2": ""},
    })
    stream = device.get_camera_by_id(1).streams[0]
    await device.async_stream_source(stream, 1)
    assert device.live_relays[stream.id].code == "camera"
    _, relay = await device.async_playback_source("rtsp://recorder/Streaming/tracks/201", 2)
    assert relay.code is None
    with pytest.raises(ValueError, match="channel mismatch"):
        await device.async_playback_source("rtsp://recorder/Streaming/tracks/201", 1)


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_stream_failure_creates_and_clears_repair(hass, init_integration, monkeypatch):
    from homeassistant.helpers import issue_registry as ir

    device = init_integration.runtime_data
    hass.config_entries.async_update_entry(init_integration, options={"verification_code": "test-code"})
    monkeypatch.setattr(LiveRelay, "start", AsyncMock(return_value="rtsp://127.0.0.1/test"))
    stream = device.get_camera_by_id(1).streams[0]
    await device.async_stream_source(stream, 1)
    relay = device.live_relays[stream.id]
    key = ("hik_assistant", f"stream_{init_integration.entry_id}_{stream.id}")
    relay.on_failure()
    assert key in ir.async_get(hass).issues
    relay.on_ready()
    assert key not in ir.async_get(hass).issues


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_native_camera_uses_standard_stream(hass, init_integration, monkeypatch):
    """Native cameras expose their stream and stills to Home Assistant."""
    entity = get_camera_from_entity_id(hass, "camera.hik_assistant_ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_101")
    source = AsyncMock(return_value="rtsp://127.0.0.1/test")
    image = AsyncMock(return_value=b"\xff\xd8\xffimage")
    monkeypatch.setattr(entity.device, "async_stream_source", source)
    monkeypatch.setattr(entity.device, "get_camera_image", image)
    monkeypatch.setattr(entity, "stream_info", SimpleNamespace(codec="H.264", audio=False))
    assert await entity.stream_source() == "rtsp://127.0.0.1/test"
    assert await entity.async_camera_image() == b"\xff\xd8\xffimage"
    assert type(entity).async_create_stream is not None
    assert er.async_get(hass).async_get(entity.entity_id).hidden_by is None


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
@pytest.mark.parametrize("audio", [None, True])
async def test_native_h264_camera_converts_optional_audio(hass, init_integration, monkeypatch, audio):
    """Native H.264 streams preserve video while converting possible audio."""
    entity = get_camera_from_entity_id(hass, "camera.hik_assistant_ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_101")
    monkeypatch.setattr(entity, "stream_info", SimpleNamespace(codec="H.264", audio=audio))
    monkeypatch.setattr(entity.device, "async_stream_source", AsyncMock(return_value="rtsp://127.0.0.1/test"))
    def setup_ffmpeg(*args):
        monkeypatch.setitem(sys.modules, "homeassistant.components.ffmpeg", SimpleNamespace(
            get_ffmpeg_manager=MagicMock(return_value=SimpleNamespace(binary="ffmpeg"))))
        return True

    setup = AsyncMock(side_effect=setup_ffmpeg)
    monkeypatch.setattr("homeassistant.setup.async_setup_component", setup)
    converter = SimpleNamespace(start=AsyncMock(return_value="http://127.0.0.1/converted"), close=AsyncMock())
    factory = MagicMock(return_value=converter)
    monkeypatch.setattr("custom_components.hik_assistant.transcode.TranscodeRelay", factory)
    assert await entity.stream_source() == "http://127.0.0.1/converted"
    assert await entity.stream_source() == "http://127.0.0.1/converted"
    setup.assert_awaited_once_with(hass, "ffmpeg", {})
    factory.assert_called_once_with("ffmpeg", "rtsp://127.0.0.1/test", copy_video=True)


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_snapshot_remains_available_when_video_fails(hass, init_integration, monkeypatch):
    """A failed video worker must not hide a working JPEG preview."""
    entity = get_camera_from_entity_id(hass, "camera.hik_assistant_ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_101")
    entity.stream = SimpleNamespace(available=False)
    assert entity.available
    image = AsyncMock(side_effect=[b"<error/>", b"\xff\xd8\xffimage"])
    monkeypatch.setattr(entity.device, "get_camera_image", image)
    assert await entity.async_camera_image() == b"\xff\xd8\xffimage"
    assert entity.stream_info.use_alternate_picture_url
    entity.stream = None


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_lovelace_camera_resolution_checks_permissions(hass, init_integration):
    """Resolve only Hik Assistant cameras with live permission."""
    import json
    from aiohttp import web
    from custom_components.hik_assistant.explorer import ExplorerView

    ex = hass.data["hik_assistant_explorer"]
    view = ExplorerView(ex)
    entity_id = "camera.hik_assistant_ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_101"
    user = SimpleNamespace(id="alice", name="Alice", is_admin=False)
    request = SimpleNamespace(remote="203.0.113.1", json=AsyncMock(
        return_value={"action": "resolve_camera", "entity_id": entity_id}))

    class AuthenticatedRequest:
        remote = request.remote
        json = request.json

        def __getitem__(self, key):
            if key == KEY_HASS_USER:
                return user
            raise KeyError(key)

    with pytest.raises(web.HTTPForbidden):
        await view.post(AuthenticatedRequest())
    ex.data["policy"]["users"] = {"alice": {f"{init_integration.entry_id}:1": {"remote": ["live"]}}}
    response = await view.post(AuthenticatedRequest())
    result = json.loads(response.body)
    assert result["entry"] == init_integration.entry_id and result["channel"] == 1


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_camera(hass: HomeAssistant, init_integration: MockConfigEntry, monkeypatch) -> None:
    """Test camera initialization."""
    monkeypatch.setattr(LiveRelay, "start", AsyncMock(return_value="rtsp://127.0.0.1:12345/test"))

    assert len(hass.states.async_entity_ids(CAMERA_DOMAIN)) == 3

    entity_id = "camera.hik_assistant_ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_101"
    assert hass.states.get(entity_id)

    camera_entity = get_camera_from_entity_id(hass, entity_id)
    assert camera_entity.state == STATE_IDLE
    assert camera_entity.name == "garden"

    stream_url = await camera_entity.stream_source()
    from urllib.parse import urlsplit
    parsed = urlsplit(stream_url)
    assert parsed.hostname == "127.0.0.1"
    relay = camera_entity.device.live_relays[camera_entity.stream_info.id]
    assert relay.upstream.endswith(":" + str(relay.port) + "/Streaming/Channels/" + str(camera_entity.stream_info.id))

    entity_registry = er.async_get(hass)
    entity_id = "camera.hik_assistant_ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_102"
    camera_entity = entity_registry.async_get(entity_id)
    assert camera_entity.disabled
    assert camera_entity.original_name == "Sub-Stream"

    entity_id = "camera.hik_assistant_ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_104"
    camera_entity = entity_registry.async_get(entity_id)
    assert camera_entity.disabled
    assert camera_entity.original_name == "Transcoded Stream"


@respx.mock
@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_camera_snapshot(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    """Test camera snapshot."""

    entity_id = "camera.hik_assistant_ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_101"
    camera_entity = get_camera_from_entity_id(hass, entity_id)

    image_url = f"{TEST_HOST}/ISAPI/Streaming/channels/101/picture"
    respx.get(image_url).respond(content=b"\xff\xd8\xffimage")
    image = await camera_entity.async_camera_image()
    assert image == b"\xff\xd8\xffimage"


@respx.mock
@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_camera_snapshot_device_error(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    """Test camera snapshot with 2 attempts."""

    entity_id = "camera.hik_assistant_ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_101"
    camera_entity = get_camera_from_entity_id(hass, entity_id)

    image_url = f"{TEST_HOST}/ISAPI/Streaming/channels/101/picture"
    route = respx.get(image_url)
    error_response = load_fixture("ISAPI/Streaming.channels.x0y.picture", "deviceError")
    route.side_effect = [
        httpx.Response(200, content=error_response),
        httpx.Response(200, content=error_response),
        httpx.Response(200, content=b"\xff\xd8\xffimage"),
    ]
    image = await camera_entity.async_camera_image()
    assert image == b"\xff\xd8\xffimage"


@respx.mock
@pytest.mark.parametrize("init_integration", ["DS-7616NI-Q2"], indirect=True)
async def test_camera_snapshot_alternate_url(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    """Test camera snapshot with alternate url."""

    entity_id = "camera.hik_assistant_ds_7616ni_q2_00p0000000000ccrre00000000wcvu_101"
    camera_entity = get_camera_from_entity_id(hass, entity_id)

    error_response = load_fixture("ISAPI/Streaming.channels.x0y.picture", "badXmlContent")
    image_url = f"{TEST_HOST}/ISAPI/Streaming/channels/101/picture"
    respx.get(image_url).respond(content=error_response)
    image_url = f"{TEST_HOST}/ISAPI/ContentMgmt/StreamingProxy/channels/101/picture"
    respx.get(image_url).respond(content=b"\xff\xd8\xffimage")
    image = await camera_entity.async_camera_image()
    assert image == b"\xff\xd8\xffimage"


device_data = {
    "DS-7608NXI-I2": {
        "entity_id": "camera.hik_assistant_ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_101",
        "codec": "H.264",
        "width": "3840",
        "height": "2160",
        "rtsp_port": 10554,
    },
    "DS-7616NI-Q2": {
        "entity_id": "camera.hik_assistant_ds_7616ni_q2_00p0000000000ccrre00000000wcvu_101",
        "codec": "H.265",
        "width": "2560",
        "height": "1440",
        "rtsp_port": 554,
    },
}

@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2", "DS-7616NI-Q2"], indirect=True)
async def test_camera_stream_info(hass: HomeAssistant, init_integration: MockConfigEntry, monkeypatch) -> None:
    """Test camera snapshot with alternate url."""
    monkeypatch.setattr(LiveRelay, "start", AsyncMock(return_value="rtsp://127.0.0.1:12345/test"))

    data = device_data[init_integration.title]
    entity_id = data["entity_id"]
    camera_entity = get_camera_from_entity_id(hass, entity_id)

    assert camera_entity.stream_info.codec == data["codec"]
    assert camera_entity.stream_info.width == data["width"]
    assert camera_entity.stream_info.height == data["height"]

    stream_url = await camera_entity.device.async_stream_source(camera_entity.stream_info, camera_entity.channel_id)
    from urllib.parse import urlsplit
    parsed = urlsplit(stream_url)
    assert parsed.hostname == "127.0.0.1"
    relay = camera_entity.device.live_relays[camera_entity.stream_info.id]
    assert str(relay.port) == str(data["rtsp_port"])

@pytest.mark.parametrize("init_integration", ["DS-2TD1228-2-QA"], indirect=True)
async def test_camera_multichannel(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    entry = init_integration

    device: HikvisionDevice = entry.runtime_data
    assert len(device.cameras) == 2 # video channel + thermal channel
    assert device.cameras[0].input_port == 1
    assert device.cameras[1].input_port == 2


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2", "DS-7732NI-M4"], indirect=True)
async def test_nvr_with_onvif_cameras(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    """Test proxy cameras with repeated serial no."""

    entry = init_integration
    device: HikvisionDevice = entry.runtime_data

    unique_serial_no = set()
    for camera in device.cameras:
        unique_serial_no.add(camera.serial_no)

    assert len(device.cameras) == len(unique_serial_no)
