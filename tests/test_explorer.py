"""Tests for CCTV access rules and search construction."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from xml.etree import ElementTree as ET

import httpx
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


def test_playback_uses_recorder_and_requested_window():
    device = SimpleNamespace(device_info=SimpleNamespace(ip_address="192.0.2.10"),
                             rtsp_port_forced=554, username="user", password="p@ss")
    start = parse_time("2026-01-01T12:00:00Z")
    url = explorer.safe_rtsp(device, "rtsp://elsewhere/Streaming/tracks/101/?starttime=old",
                             start, start.replace(minute=1))
    assert "@192.0.2.10:554/" in url
    assert "starttime=20260101T120000Z" in url
    assert "endtime=20260101T120100Z" in url
    assert "elsewhere" not in url


async def test_picture_search_uses_multipart_and_cleans_up():
    calls = []

    async def handler(request):
        calls.append((request.method, request.url.path))
        if request.method == "GET" and request.url.path == "/ISAPI/image":
            return httpx.Response(200, content=b"jpeg", headers={"content-type": "image/jpeg"})
        if request.method == "POST" and request.url.path.endswith("searchByPic"):
            body = await request.aread()
            assert b'name="searchByPic"' in body
            assert b'name="picInfo"' in body
            return httpx.Response(200, json={"taskID": "123"})
        if request.url.path.endswith("/progress"):
            return httpx.Response(200, json={"progress": 100})
        if request.url.path.endswith("/result"):
            return httpx.Response(200, json={"targetInfo": []})
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        device = SimpleNamespace(host="http://recorder", _session=client, _auth_method=httpx.BasicAuth("a", "b"),
                                 get_isapi_url=lambda path: "http://recorder/ISAPI/" + path)
        start = parse_time("2026-01-01T12:00:00Z")
        result = await explorer.picture_search(device, {"path": "/ISAPI/image",
            "target": {"type": "human", "rect": None}}, 1, start, start.replace(minute=1))
    assert result == {"targetInfo": []}
    assert calls[-1][0] == "DELETE"


def test_anpr_alert_is_forwarded_without_a_sensor():
    from custom_components.hikvision_next.notifications import EventNotificationsView

    fired = []
    camera = SimpleNamespace(id=1, name="Entrance")
    device = SimpleNamespace(device_info=SimpleNamespace(ip_address="192.0.2.1"),
        entry=SimpleNamespace(entry_id="rec"), get_camera_by_id=lambda _: camera)
    view = SimpleNamespace(get_isapi_device=lambda *_: device,
        hass=SimpleNamespace(bus=SimpleNamespace(async_fire=lambda *args: fired.append(args))))
    xml = ("<EventNotificationAlert><eventType>ANPR</eventType><channelID>1</channelID>"
           "<ANPR><licensePlate>TEST123</licensePlate></ANPR></EventNotificationAlert>")
    assert EventNotificationsView.process_plate_event(view, xml, "192.0.2.1")
    assert len(fired) == 2
    assert fired[0][1]["plate"] == "TEST123"
    fired.clear()
    assert EventNotificationsView.process_plate_event(view, xml, "192.0.2.2")
    assert not fired
