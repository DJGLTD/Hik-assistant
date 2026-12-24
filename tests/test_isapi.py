"""Tests for specific ISAPI responses."""

import respx
import httpx
import asyncio
from contextlib import suppress
from unittest.mock import AsyncMock
import pytest
from custom_components.hik_assistant.isapi import StorageInfo
from tests.conftest import mock_endpoint, load_fixture


@pytest.mark.parametrize("value,expected", [("false", False), ("true", True), (False, False), (True, True)])
async def test_stream_enabled_is_boolean(mock_isapi, value, expected):
    mock_isapi.request = AsyncMock(return_value={"StreamingChannel": {
        "id": "101", "channelName": "Main", "enabled": value,
        "Video": {"videoCodecType": "H.264"},
    }})
    streams = await mock_isapi.get_camera_streams(1)
    assert streams and all(stream.enabled is expected for stream in streams)


@pytest.mark.parametrize("audio,expected", [(None, None), ({}, None), ({"enabled": "true"}, True),
                                           ({"enabled": "false"}, False), ({"enabled": True}, True)])
async def test_stream_audio_flag_can_be_unknown(mock_isapi, audio, expected):
    info = {"id": "101", "channelName": "Main", "enabled": "true", "Video": {"videoCodecType": "H.264"}}
    if audio is not None:
        info["Audio"] = audio
    mock_isapi.request = AsyncMock(return_value={"StreamingChannel": info})
    streams = await mock_isapi.get_camera_streams(1)
    assert streams and all(stream.audio is expected for stream in streams)


async def test_camera_stream_discovery_is_bounded_and_preserves_order(mock_isapi):
    client = mock_isapi
    client.device_info.is_nvr = True
    client.capabilities.digital_cameras_inputs = 8
    client.capabilities.analog_cameras_inputs = 0
    rows = [{"id": str(i), "name": f"Camera {i}",
             "sourceInputPortDescriptor": {"serialNumber": str(i), "srcInputPort": "1"}}
            for i in range(1, 9)]
    client.request = AsyncMock(return_value={"InputProxyChannelList": {"InputProxyChannel": rows}})
    active = peak = 0

    async def streams(channel):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return [channel]

    client.get_camera_streams = streams
    await client.get_cameras()
    assert 1 < peak <= 4
    assert [camera.id for camera in client.cameras] == list(range(1, 9))
    assert [camera.streams for camera in client.cameras] == [[i] for i in range(1, 9)]


@respx.mock
async def test_storage(mock_isapi):
    isapi = mock_isapi

    mock_endpoint("ContentMgmt/Storage", "hdd1")
    storage_list = await isapi.get_storage_devices()
    assert len(storage_list) == 1
    assert storage_list[0] == StorageInfo(
        id=1,
        name="hdd1",
        type="SATA",
        status="ok",
        capacity=1907729,
        freespace=0,
        property="RW",
        ip="",
    )

    mock_endpoint("ContentMgmt/Storage", "hdd1_nas1")
    storage_list = await isapi.get_storage_devices()
    assert len(storage_list) == 2
    assert storage_list[0].type == "SATA"
    assert storage_list[1].type == "NFS"
    assert storage_list[1].ip != ""

    mock_endpoint("ContentMgmt/Storage", status_code=500)
    with suppress(Exception):
        storage_list = await isapi.get_storage_devices()
        assert len(storage_list) == 0


@respx.mock
async def test_notification_hosts(mock_isapi):
    isapi = mock_isapi

    mock_endpoint("Event/notification/httpHosts", "nvr_single_item")
    host_nvr = await isapi.get_alarm_server()

    mock_endpoint("Event/notification/httpHosts", "ipc_list")
    host_ipc = await isapi.get_alarm_server()

    assert host_nvr == host_ipc


@respx.mock
async def test_update_notification_hosts(mock_isapi):
    isapi = mock_isapi

    def update_side_effect(request, route):
        payload = load_fixture("ISAPI/Event.notification.httpHosts", "set_alarm_server_payload")
        if request.content.decode("utf-8") != payload:
            raise AssertionError("Request content does not match expected payload")
        return httpx.Response(200)

    mock_endpoint("Event/notification/httpHosts", "nvr_single_item")
    url = f"{isapi.host}/ISAPI/Event/notification/httpHosts"
    endpoint = respx.put(url).mock(side_effect=update_side_effect)
    await isapi.set_alarm_server("http://1.0.0.11:8123", "/api/hikvision")

    assert endpoint.called


@respx.mock
async def test_update_notification_hosts_from_ipaddress_to_hostname(mock_isapi):
    isapi = mock_isapi

    def update_side_effect(request, route):
        payload = load_fixture("ISAPI/Event.notification.httpHosts", "set_alarm_server_outside_network_payload")
        if request.content.decode("utf-8") != payload:
            raise AssertionError("Request content does not match expected payload")
        return httpx.Response(200)

    mock_endpoint("Event/notification/httpHosts", "nvr_single_item")
    url = f"{isapi.host}/ISAPI/Event/notification/httpHosts"
    endpoint = respx.put(url).mock(side_effect=update_side_effect)
    await isapi.set_alarm_server("https://ha.hostname.domain", "/api/hikvision")

    assert endpoint.called
