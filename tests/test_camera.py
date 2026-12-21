"""Tests for camera platform."""

import pytest
import respx
import httpx
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from homeassistant.components.http.const import KEY_HASS_USER
from homeassistant.core import HomeAssistant
from homeassistant.const import STATE_IDLE
from homeassistant.components.camera.helper import get_camera_from_entity_id
from homeassistant.components.camera import DOMAIN as CAMERA_DOMAIN
from custom_components.hikvision_next.hikvision_device import HikvisionDevice
from custom_components.hikvision_next.live_relay import LiveRelay
from pytest_homeassistant_custom_component.common import MockConfigEntry
from tests.conftest import load_fixture
from tests.conftest import TEST_HOST
import homeassistant.helpers.entity_registry as er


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


@pytest.fixture
def native_camera_access(hass, init_integration, monkeypatch):
    """Supply an authenticated administrator request for native snapshots."""
    from custom_components.hikvision_next import camera
    request = {KEY_HASS_USER: SimpleNamespace(id="admin", name="Admin", is_admin=True)}
    monkeypatch.setattr(camera, "current_request", SimpleNamespace(
        get=lambda: SimpleNamespace(get=request.get, remote="127.0.0.1")))


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_native_preview_requires_user_and_channel_permission(hass, init_integration, monkeypatch):
    """Token-only requests and unassigned users cannot retrieve native stills."""
    from custom_components.hikvision_next import camera

    entity = get_camera_from_entity_id(hass, "camera.ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_101")
    fetch = AsyncMock(return_value=b"jpeg")
    monkeypatch.setattr(entity.device, "get_camera_image", fetch)
    request = [None]
    monkeypatch.setattr(camera, "current_request", SimpleNamespace(get=lambda: request[0]))
    assert await entity.async_camera_image() is None
    user = SimpleNamespace(id="alice", name="Alice", is_admin=False)
    request[0] = SimpleNamespace(get={KEY_HASS_USER: user}.get, remote="203.0.113.1")
    policy = hass.data["hikvision_next_explorer"].data["policy"]
    policy["enforce_panel_only"] = False
    assert await entity.async_camera_image() is None
    fetch.assert_not_awaited()
    policy["users"] = {"alice": {f"{init_integration.entry_id}:1": {"remote": ["live"]}}}
    assert await entity.async_camera_image() == b"jpeg"
    from custom_components.hikvision_next.image import SnapshotFile
    snapshot = SnapshotFile(hass, entity.device, entity.device.get_camera_by_id(1), entity.stream_info)
    snapshot.hass = hass
    monkeypatch.setattr(snapshot, "image", lambda: b"saved jpeg")
    assert await snapshot.async_image() == b"saved jpeg"
    request[0].remote = "127.0.0.1"
    policy["local_networks"] = ["127.0.0.0/8"]
    assert await entity.async_camera_image() is None
    assert await snapshot.async_image() is None
    assert await entity.async_create_stream() is None
    registry = er.async_get(hass)
    assert registry.async_get(entity.entity_id).hidden_by is None


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_native_stream_is_user_bound(hass, init_integration, monkeypatch):
    """Native camera players obtain a session only with live permission."""
    from custom_components.hikvision_next import camera

    entity = get_camera_from_entity_id(hass, "camera.ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_101")
    user = SimpleNamespace(id="alice", name="Alice", is_admin=False, is_active=True)
    request = SimpleNamespace(remote="203.0.113.1")
    connection = SimpleNamespace(user=user, refresh_token_id="refresh")
    monkeypatch.setattr(camera, "current_connection", SimpleNamespace(get=lambda: connection))
    monkeypatch.setattr(camera, "current_request", SimpleNamespace(get=lambda: request))
    ex = hass.data["hikvision_next_explorer"]
    source = AsyncMock(return_value="rtsp://127.0.0.1/test")
    worker = MagicMock()
    worker.dynamic_stream_settings = SimpleNamespace(preload_stream=False)
    worker.stop = AsyncMock()
    play = AsyncMock(return_value=worker)
    monkeypatch.setattr(entity.device, "async_stream_source", source)
    monkeypatch.setattr(ex, "play", play)
    assert await entity.async_create_stream() is None
    source.assert_not_awaited()
    ex.data["policy"]["users"] = {"alice": {f"{init_integration.entry_id}:1": {"remote": ["live"]}}}
    stream = await entity.async_create_stream()
    assert isinstance(stream, camera.NativeHlsStream)
    assert ex.active[stream.token]["user"] == user
    assert ex.active[stream.token]["native"]
    assert stream.refresh_token_id == "refresh"
    play.assert_awaited_once()


def test_native_playlist_signs_resources_and_removes_low_latency_tags():
    """Native playlists use individually signed full segments."""
    from custom_components.hikvision_next.explorer import native_playlist

    playlist = ('#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\n'
                '#EXT-X-PART:DURATION=0.5,URI="./segment/1.0.m4s"\n'
                '#EXT-X-PRELOAD-HINT:TYPE=PART,URI="./segment/1.1.m4s"\n'
                '#EXT-X-SERVER-CONTROL:CAN-BLOCK-RELOAD=YES\n'
                '#EXTINF:2,\n./segment/1.m4s\nplaylist.m3u8\n')
    result = native_playlist(playlist, "abc", lambda path: path + "?signed")
    assert 'URI="/api/hikvision_next/stream/abc/init.mp4?signed"' in result
    assert "/api/hikvision_next/stream/abc/segment/1.m4s?signed" in result
    assert "/api/hikvision_next/stream/abc/playlist.m3u8?signed" in result
    assert "#EXT-X-PART" not in result and "#EXT-X-SERVER-CONTROL" not in result


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_lovelace_camera_resolution_checks_permissions(hass, init_integration):
    """Resolve only Hik Assistant cameras with live permission."""
    import json
    from aiohttp import web
    from custom_components.hikvision_next.explorer import ExplorerView

    ex = hass.data["hikvision_next_explorer"]
    view = ExplorerView(ex)
    entity_id = "camera.ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_101"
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
async def test_camera(hass: HomeAssistant, init_integration: MockConfigEntry, monkeypatch, native_camera_access) -> None:
    """Test camera initialization."""

    assert len(hass.states.async_entity_ids(CAMERA_DOMAIN)) == 3

    entity_id = "camera.ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_101"
    assert hass.states.get(entity_id)

    camera_entity = get_camera_from_entity_id(hass, entity_id)
    assert camera_entity.state == STATE_IDLE
    assert camera_entity.name == "garden"

    monkeypatch.setattr(LiveRelay, "start", AsyncMock(return_value="rtsp://127.0.0.1:12345/test"))
    assert await camera_entity.stream_source() is None
    stream_url = await camera_entity.device.async_stream_source(camera_entity.stream_info, camera_entity.channel_id)
    assert stream_url == "rtsp://127.0.0.1:12345/test"
    relay = camera_entity.device.live_relays[camera_entity.stream_info.id]
    assert relay.host == "1.0.0.255" and relay.port == 10554

    entity_registry = er.async_get(hass)
    entity_id = "camera.ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_102"
    camera_entity = entity_registry.async_get(entity_id)
    assert camera_entity.disabled
    assert camera_entity.original_name == "Sub-Stream"

    entity_id = "camera.ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_104"
    camera_entity = entity_registry.async_get(entity_id)
    assert camera_entity.disabled
    assert camera_entity.original_name == "Transcoded Stream"


@respx.mock
@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_camera_snapshot(hass: HomeAssistant, init_integration: MockConfigEntry, native_camera_access) -> None:
    """Test camera snapshot."""

    entity_id = "camera.ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_101"
    camera_entity = get_camera_from_entity_id(hass, entity_id)

    image_url = f"{TEST_HOST}/ISAPI/Streaming/channels/101/picture"
    respx.get(image_url).respond(content=b"binary image data")
    image = await camera_entity.async_camera_image()
    assert image == b"binary image data"


@respx.mock
@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_camera_snapshot_device_error(hass: HomeAssistant, init_integration: MockConfigEntry, native_camera_access) -> None:
    """Test camera snapshot with 2 attempts."""

    entity_id = "camera.ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_101"
    camera_entity = get_camera_from_entity_id(hass, entity_id)

    image_url = f"{TEST_HOST}/ISAPI/Streaming/channels/101/picture"
    route = respx.get(image_url)
    error_response = load_fixture("ISAPI/Streaming.channels.x0y.picture", "deviceError")
    route.side_effect = [
        httpx.Response(200, content=error_response),
        httpx.Response(200, content=error_response),
        httpx.Response(200, content=b"binary image data"),
    ]
    image = await camera_entity.async_camera_image()
    assert image == b"binary image data"


@respx.mock
@pytest.mark.parametrize("init_integration", ["DS-7616NI-Q2"], indirect=True)
async def test_camera_snapshot_alternate_url(hass: HomeAssistant, init_integration: MockConfigEntry, native_camera_access) -> None:
    """Test camera snapshot with alternate url."""

    entity_id = "camera.ds_7616ni_q2_00p0000000000ccrre00000000wcvu_101"
    camera_entity = get_camera_from_entity_id(hass, entity_id)

    error_response = load_fixture("ISAPI/Streaming.channels.x0y.picture", "badXmlContent")
    image_url = f"{TEST_HOST}/ISAPI/Streaming/channels/101/picture"
    respx.get(image_url).respond(content=error_response)
    image_url = f"{TEST_HOST}/ISAPI/ContentMgmt/StreamingProxy/channels/101/picture"
    respx.get(image_url).respond(content=b"binary image data")
    image = await camera_entity.async_camera_image()
    assert image == b"binary image data"


device_data = {
    "DS-7608NXI-I2": {
        "entity_id": "camera.ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_101",
        "codec": "H.264",
        "width": "3840",
        "height": "2160",
        "rtsp_port": 10554,
    },
    "DS-7616NI-Q2": {
        "entity_id": "camera.ds_7616ni_q2_00p0000000000ccrre00000000wcvu_101",
        "codec": "H.265",
        "width": "2560",
        "height": "1440",
        "rtsp_port": 554,
    },
}

@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2", "DS-7616NI-Q2"], indirect=True)
async def test_camera_stream_info(hass: HomeAssistant, init_integration: MockConfigEntry, monkeypatch, native_camera_access) -> None:
    """Test camera snapshot with alternate url."""

    data = device_data[init_integration.title]
    entity_id = data["entity_id"]
    camera_entity = get_camera_from_entity_id(hass, entity_id)

    assert camera_entity.stream_info.codec == data["codec"]
    assert camera_entity.stream_info.width == data["width"]
    assert camera_entity.stream_info.height == data["height"]

    monkeypatch.setattr(LiveRelay, "start", AsyncMock(return_value="rtsp://127.0.0.1:12345/test"))
    assert await camera_entity.stream_source() is None
    stream_url = await camera_entity.device.async_stream_source(camera_entity.stream_info, camera_entity.channel_id)
    assert stream_url == "rtsp://127.0.0.1:12345/test"
    relay = camera_entity.device.live_relays[camera_entity.stream_info.id]
    assert relay.host == "1.0.0.255" and relay.port == data["rtsp_port"]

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
