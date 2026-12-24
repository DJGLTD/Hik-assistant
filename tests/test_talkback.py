"""Exercise talkback without any physical speaker or microphone."""

import asyncio
import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from aiohttp import web
import pytest

from custom_components.hik_assistant import explorer, talkback


@pytest.mark.parametrize("nvr,link,expected", [
    (True, "", None), (False, "", ("1", "g711ulaw")),
    (True, "2", None), (True, "1", ("1", "g711ulaw")),
])
async def test_speaker_addressing(nvr, link, expected):
    mapping = f"<videoInputChannelID>{link}</videoInputChannelID>" if link else ""
    xml = (f"<TwoWayAudioChannel><id>1</id>{mapping}"
           "<audioCompressionType>G.711ulaw</audioCompressionType></TwoWayAudioChannel>")
    device = SimpleNamespace(device_info=SimpleNamespace(is_nvr=nvr), request=AsyncMock(return_value=xml))
    assert await talkback.speaker(device, 1) == expected


async def test_speaker_closes_on_error_and_rejects_oversized_upload():
    device = SimpleNamespace(request=AsyncMock(return_value="<ResponseStatus/>"),
                             get_isapi_url=str, _auth_method=None,
                             _session=SimpleNamespace(request=AsyncMock(side_effect=TimeoutError)))
    with pytest.raises(ValueError):
        await talkback.transmit(device, "1", "A" * 106669)
    device.request.assert_not_called()
    with pytest.raises(TimeoutError):
        await talkback.transmit(device, "1", base64.b64encode(bytes(800)).decode())
    assert [call.args[1].split("/")[-1] for call in device.request.await_args_list] == ["open", "close"]


async def test_live_talk_stream_and_cleanup():
    session = talkback.LiveTalk(("user", "rec", 1))
    key = ("rec", "1")
    ex = SimpleNamespace(talk_sessions={session.token: session}, speakers={key})
    received = []

    async def upload(method, path, **kwargs):
        assert method == "PUT" and path.endswith("/audioData")
        async for chunk in kwargs["content"]:
            received.append(chunk)
        return SimpleNamespace(raise_for_status=Mock(), content=b"")

    device = SimpleNamespace(request=AsyncMock(return_value="<ResponseStatus/>"),
                             get_isapi_url=str, _auth_method=None, _session=SimpleNamespace(request=upload))
    packet = {"sequence": 0, "audio": base64.b64encode(bytes(1600)).decode()}
    session.push(packet)
    with pytest.raises(ValueError):
        session.push(packet)
    session.push({**packet, "sequence": 1})
    await session.frames.put(None)
    assert await session.run(ex, device, key)
    assert received == [bytes(1600), bytes(1600)]
    assert not ex.talk_sessions and not ex.speakers
    assert device.request.await_args.args[1].endswith("/close")


@pytest.mark.parametrize("action,permissions", [
    ("talk", ["live"]), ("talk_status", ["talk"]), ("export", ["live"]),
    ("talk_open", ["live"]), ("talk_data", ["talk"]), ("talk_close", ["live"]),
])
async def test_media_policy(action, permissions):
    class Request(dict):
        remote = "203.0.113.1"

        async def json(self):
            return {"action": action, "entry": "rec", "channel": 1}

    device = SimpleNamespace(get_camera_by_id=Mock(return_value=True))
    entry = SimpleNamespace(entry_id="rec", domain=explorer.DOMAIN, runtime_data=device)
    ex = SimpleNamespace(hass=SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=lambda _: entry)),
                         data={"policy": {"users": {"a": {"rec:1": {"remote": permissions}}}}},
                         downloads=asyncio.Semaphore(1))
    user = SimpleNamespace(id="a", is_admin=False)
    with pytest.raises(web.HTTPForbidden):
        await explorer.ExplorerView(ex).post(Request({explorer.KEY_HASS_USER: user}))
