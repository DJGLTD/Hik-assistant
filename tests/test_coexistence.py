"""Regression tests for running alongside Hikvision Next."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hik_assistant.const import ALARM_SERVER_PATH, DOMAIN
from custom_components.hik_assistant.hikvision_device import (
    HikvisionDevice,
    alarm_server_available,
    alarm_server_matches,
)
from custom_components.hik_assistant.services import get_owned_device
from tests.conftest import TEST_CONFIG_WITH_ALARM_SERVER


def server(host="", ip="0.0.0.0", path="/", port=8123, protocol="HTTP"):
    return SimpleNamespace(host_name=host, ip_address=ip, url=path,
                           port_no=port, protocol_type=protocol)


def test_alarm_destination_ownership():
    address = "http://192.0.2.1:8123"
    own = server(ip="192.0.2.1", path=ALARM_SERVER_PATH)
    upstream = server(ip="192.0.2.1", path="/api/hikvision")
    assert alarm_server_matches(own, address)
    assert alarm_server_available(own, address)
    assert alarm_server_available(server(), address)
    assert not alarm_server_available(upstream, address)
    assert not alarm_server_available(server(ip="192.0.2.2", path=ALARM_SERVER_PATH), address)
    assert not alarm_server_available(None, address)


async def test_same_recorder_has_separate_registry_records(hass):
    upstream = MockConfigEntry(domain="hikvision_next", data={})
    assistant = MockConfigEntry(domain=DOMAIN, data={})
    upstream.add_to_hass(hass)
    assistant.add_to_hass(hass)
    devices = dr.async_get(hass)
    original = devices.async_get_or_create(
        config_entry_id=upstream.entry_id,
        identifiers={("hikvision_next", "serial")},
        connections={("mac", "00:11:22:33:44:55")},
    )
    device = SimpleNamespace(device_info=SimpleNamespace(
        manufacturer="Hikvision", serial_no="serial", model="NVR",
        name="Recorder", firmware="1.0",
    ))
    info = HikvisionDevice.hass_device_info(device)
    assert "connections" not in info
    separate = devices.async_get_or_create(config_entry_id=assistant.entry_id, **info)
    assert original.id != separate.id
    entities = er.async_get(hass)
    original_camera = entities.async_get_or_create(
        "camera", "hikvision_next", "serial_101", config_entry=upstream,
        suggested_object_id="serial_101",
    )
    assistant_camera = entities.async_get_or_create(
        "camera", DOMAIN, "serial_101", config_entry=assistant,
        suggested_object_id="hik_assistant_serial_101",
    )
    assert original_camera.entity_id != assistant_camera.entity_id
    assert assistant_camera.entity_id == "camera.hik_assistant_serial_101"


async def test_services_reject_other_integration_entries(hass):
    upstream = MockConfigEntry(domain="hikvision_next", data={})
    upstream.add_to_hass(hass)
    with pytest.raises(HomeAssistantError):
        get_owned_device(hass, upstream.entry_id)


@pytest.mark.parametrize("mock_config_entry", [TEST_CONFIG_WITH_ALARM_SERVER], indirect=True)
@pytest.mark.parametrize("init_integration", [("DS-7608NXI-I2", True)], indirect=True)
async def test_occupied_alarm_destination_is_never_overwritten(hass, init_integration, monkeypatch):
    read = AsyncMock(return_value=server(ip="192.0.2.1", path="/api/hikvision"))
    write = AsyncMock()
    monkeypatch.setattr(HikvisionDevice, "get_alarm_server", read)
    monkeypatch.setattr(HikvisionDevice, "set_alarm_server", write)
    assert await hass.config_entries.async_setup(init_integration.entry_id)
    await hass.async_block_till_done()
    issue = (DOMAIN, f"alarm_server_conflict_{init_integration.entry_id}")
    assert issue in ir.async_get(hass).issues
    assert await hass.config_entries.async_unload(init_integration.entry_id)
    write.assert_not_awaited()
    assert issue not in ir.async_get(hass).issues
