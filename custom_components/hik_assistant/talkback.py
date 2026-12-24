"""Short, explicitly addressed ISAPI voice transmissions."""

import asyncio
import base64
from uuid import uuid4
from xml.etree import ElementTree as ET


async def speaker(device, channel):
    """Never assume an NVR's own audio output belongs to a camera."""
    doc = ET.fromstring(await device.request("GET", "System/TwoWayAudio/channels", present="xml"))
    for node in doc.iter():
        if node.tag.split("}")[-1] != "TwoWayAudioChannel":
            continue
        fields = {child.tag.split("}")[-1]: (child.text or "").strip() for child in node}
        target = fields.get("id", "")
        linked = fields.get("videoInputChannelID")
        if linked is None and not device.device_info.is_nvr:
            linked = target
        codec = fields.get("audioCompressionType", "").lower().replace(".", "")
        if (linked == str(channel) and target.isdecimal() and fields.get("enabled") != "false"
                and codec in ("g711ulaw", "g711alaw")
                and fields.get("audioSamplingRate", "8") in ("8", "8.0", "8000")):
            return target, codec
    return None


def check_status(raw):
    """Some firmware returns HTTP success with an ISAPI failure code."""
    if raw:
        for node in ET.fromstring(raw).iter():
            if node.tag.split("}")[-1] == "statusCode" and node.text != "1":
                raise ValueError("Camera rejected talkback")


def decode_voice(encoded, maximum):
    """Bound microphone data before decoding."""
    if not isinstance(encoded, str) or len(encoded) > (maximum+2)//3*4:
        raise ValueError("Invalid message")
    audio = base64.b64decode(encoded, validate=True)
    if not 800 <= len(audio) <= maximum:
        raise ValueError("Invalid duration")
    return audio


class LiveTalk:
    """Forward a single user's bounded, ordered microphone stream."""

    def __init__(self, owner):
        self.owner = owner
        self.token = str(uuid4())
        self.frames = asyncio.Queue(maxsize=3)
        self.sequence = 0
        self.task = None

    def push(self, body):
        if self.frames.full() or body.get("sequence") != self.sequence or self.sequence >= 300:
            raise ValueError("Audio stream out of sync")
        self.frames.put_nowait(decode_voice(body["audio"], 1600))
        self.sequence += 1

    async def chunks(self):
        while True:
            chunk = await asyncio.wait_for(self.frames.get(), timeout=3)
            if chunk is None:
                return
            yield chunk

    async def run(self, explorer, device, key):
        try:
            async with asyncio.timeout(65):
                await transmit(device, key[1], stream=self.chunks())
        except Exception:
            # The next authenticated packet reports expiry without exposing device URLs.
            return False
        finally:
            explorer.talk_sessions.pop(self.token, None)
            explorer.speakers.discard(key)
        return True


async def transmit(device, target, encoded=None, *, stream=None):
    """Close the device speaker even on cancellation or connection failure."""
    audio = decode_voice(encoded, 80000) if stream is None else stream
    path = f"System/TwoWayAudio/channels/{target}"
    check_status(await device.request("PUT", path + "/open", present="xml"))
    try:
        async with asyncio.timeout(16 if stream is None else 64):
            response = await device._session.request(
                "PUT", device.get_isapi_url(path + "/audioData"), auth=device._auth_method,
                content=audio, headers={"Content-Type": "application/octet-stream"}, timeout=15,
            )
            response.raise_for_status()
            if response.content.lstrip().startswith(b"<"):
                check_status(response.content)
            # Devices may acknowledge the upload before their speaker finishes.
            if stream is None:
                await asyncio.sleep(len(audio) / 8000)
    finally:
        await asyncio.shield(device.request("PUT", path + "/close", present="xml"))
