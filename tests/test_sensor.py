"""Tests for sensor platform."""

import pytest
from types import SimpleNamespace
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
import homeassistant.helpers.entity_registry as er


@pytest.mark.parametrize("data", [None, {}, {"alarm_server": None}, {"alarm_server": ""}])
def test_alarm_server_sensor_handles_missing_response(data):
    from custom_components.hik_assistant.const import CONF_ALARM_SERVER_HOST
    from custom_components.hik_assistant.sensor import AlarmServerSensor

    sensor = AlarmServerSensor.__new__(AlarmServerSensor)
    sensor.coordinator = SimpleNamespace(data=data)
    sensor.key = "address"
    assert sensor.native_value is None
    sensor.coordinator.data = {CONF_ALARM_SERVER_HOST: {"address": "example"}}
    assert sensor.native_value == "example"


@pytest.mark.parametrize("init_integration", ["DS-7608NXI-I2"], indirect=True)
async def test_sensor_value(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Test sensors value."""

    for entity_id, state in [
        ("sensor.hik_assistant_ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_alarm_server_address", "1.0.0.159"),
        ("sensor.hik_assistant_ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_alarm_server_port_no", "8123"),
        ("sensor.hik_assistant_ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_alarm_server_path", "/api/hikvision"),
        ("sensor.hik_assistant_ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_alarm_server_protocol_type", "HTTP"),
        ("sensor.hik_assistant_ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu_1_hdd1", "OK"),
    ]:
        assert (sensor := hass.states.get(entity_id))
        assert sensor.state == state

@pytest.mark.parametrize("init_integration", ["DS-2CD2T86G2-ISU"], indirect=True)
async def test_sensor_value_outside_network(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Test sensors value."""

    for entity_id, state in [
        ("sensor.hik_assistant_ds_2cd2t86g2_isu_sl00000000aawrae0000000_alarm_server_address", "ha.hostname.domain"),
        ("sensor.hik_assistant_ds_2cd2t86g2_isu_sl00000000aawrae0000000_alarm_server_port_no", "443"),
        ("sensor.hik_assistant_ds_2cd2t86g2_isu_sl00000000aawrae0000000_alarm_server_path", "/api/hikvision"),
        ("sensor.hik_assistant_ds_2cd2t86g2_isu_sl00000000aawrae0000000_alarm_server_protocol_type", "HTTPS"),
        ("sensor.hik_assistant_ds_2cd2t86g2_isu_sl00000000aawrae0000000_1_hdde", "OK"),
    ]:
        assert (sensor := hass.states.get(entity_id))
        assert sensor.state == state


@pytest.mark.parametrize("init_integration", ["DS-2CD2146G2-ISU", "DS-7608NXI-I2"], indirect=True)
async def test_scenechange_support(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
) -> None:
    """Test sensors value."""

    device_data = {
        "DS-7608NXI-I2": {
            "serial_no": "ds_7608nxi_i0_0p_s0000000000ccrrj00000000wcvu",
            "disabled": False,
        },
        "DS-2CD2146G2-ISU": {
            "serial_no": "ds_2cd2146g2_isu00000000aawrg00000000",
            "disabled": False,
        },
    }

    data = device_data[init_integration.title]
    entities = [
        f"binary_sensor.hik_assistant_{data['serial_no']}_1_scenechangedetection",
        f"switch.hik_assistant_{data['serial_no']}_1_scenechangedetection"
    ]

    entity_registry = er.async_get(hass)
    for entity_id in entities:
        assert (entity := entity_registry.async_get(entity_id))
        assert entity.disabled == data["disabled"]
