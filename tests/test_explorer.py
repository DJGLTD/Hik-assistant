"""Tests for CCTV access rules and search construction."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from xml.etree import ElementTree as ET

import pytest

from custom_components.hikvision_next import explorer
from custom_components.hikvision_next.explorer import parse_time, permitted, recording_query, xml_items
from custom_components.hikvision_next.presence import all_away


def test_access_is_per_user_recorder_camera_and_network():
    user = SimpleNamespace(id="alice", is_admin=False)
    policy = {"local_networks": ["192.168.1.0/24"], "users": {
        "alice": {"rec:1": {"local": ["live", "playback", "acusearch"], "remote": ["live"]}}
    }}
    assert permitted(policy, user, 1, "playback", "192.168.1.5", "rec")
    assert not permitted(policy, user, 1, "playback", "203.0.113.1", "rec")
    assert permitted(policy, user, 1, "live", "203.0.113.1", "rec")
    assert not permitted(policy, user, 1, "acuseek", "192.168.1.5", "rec")
    assert not permitted(policy, user, 1, "live", "192.168.1.5", "other")
    assert not permitted(policy, user, 2, "live", "192.168.1.5", "rec")


def test_unknown_user_defaults_to_admin_only():
    assert not permitted({}, SimpleNamespace(id="a", is_admin=False), 1, "live", "127.0.0.1")
    assert permitted({}, SimpleNamespace(id="a", is_admin=True), 1, "live", "127.0.0.1")


def test_recording_search_and_xml_results():
    start = parse_time("2026-01-01T00:00:00Z")
    root = ET.fromstring(recording_query(2, start, start.replace(hour=1)))
    assert next(n.text for n in root.iter() if n.tag.endswith("trackID")) == "201"
    assert xml_items('<root><Plate><licensePlate>ABC</licensePlate></Plate></root>', "Plate") == [
        {"licensePlate": "ABC"}
    ]
    with pytest.raises(ValueError):
        parse_time("2026-01-01T00:00:00")


def test_presence_fails_closed():
    states = {"person.a": SimpleNamespace(state="not_home"), "person.b": SimpleNamespace(state="unknown")}
    hass = SimpleNamespace(states=SimpleNamespace(get=states.get))
    assert not all_away(hass, [])
    assert not all_away(hass, ["person.a", "person.b"])
    states["person.b"].state = "home"
    assert not all_away(hass, ["person.a", "person.b"])
    states["person.b"].state = "not_home"
    assert all_away(hass, ["person.a", "person.b"])


async def test_text_task_polls_and_releases(monkeypatch):
    request = AsyncMock(side_effect=[
        {"taskID": "task"}, {"runStatus": "completed", "progress": 100}, {"statusCode": 1}
    ])
    monkeypatch.setattr(explorer, "json_request", request)
    result = await explorer.text_search(object(), {"text": "vehicle"})
    assert result["progress"] == 100
    assert request.await_count == 3
    assert request.await_args_list[-1].args[1] == "ContentMgmt/DeleteAsynSearchByTextTask"


def test_encrypted_nal_round_trip():
    from aiohikvision.services.crypto import cipher_key
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from custom_components.hikvision_next.live_relay import H264Decryptor

    plain = b"\x65" + bytes(range(1, 48))
    cipher = Cipher(algorithms.AES(cipher_key("ABCDEF")), modes.ECB()).encryptor()
    wrapped = plain[:1] + cipher.update(plain) + cipher.finalize()
    assert H264Decryptor("ABCDEF").nal(wrapped) == plain
