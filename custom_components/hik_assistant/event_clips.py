"""Short, access-controlled recording clips for companion notifications."""

import asyncio
from collections import OrderedDict
from contextlib import suppress
from datetime import timedelta
from pathlib import Path
import tempfile
from time import monotonic
from uuid import uuid4

MAX_CLIP = 8 * 1024 * 1024
MAX_TOTAL = 32 * 1024 * 1024
MAX_ITEMS = 64
RETENTION = 3600


class EventClips:
    """Bound memory use and concurrent recording exports."""

    def __init__(self):
        self.entries = OrderedDict()
        self.exports = asyncio.Semaphore(2)

    def _prune(self):
        now = monotonic()
        for token, (_, _, _, expires) in list(self.entries.items()):
            if expires <= now:
                del self.entries[token]
        while (len(self.entries) > MAX_ITEMS
               or sum(len(item[0]) for item in self.entries.values()) > MAX_TOTAL):
            self.entries.popitem(last=False)

    def put(self, clip, entry, channel):
        if len(clip) > MAX_CLIP or clip[4:8] != b"ftyp":
            raise ValueError("Invalid event clip")
        token = str(uuid4())
        self.entries[token] = (clip, entry, int(channel), monotonic() + RETENTION)
        self._prune()
        return token

    def get(self, token):
        self._prune()
        return self.entries.get(token)

    async def capture(self, hass, device, channel, stamp):
        """Export a short recording around the event using the playback relay."""
        from homeassistant.setup import async_setup_component
        from homeassistant.components.ffmpeg import get_ffmpeg_manager
        from .explorer import parse_time, recording_query, safe_rtsp, select_recording, xml_items
        from .hikvision_device import recording_channel

        async with self.exports:
            if not await async_setup_component(hass, "ffmpeg", {}):
                return None
            moment = parse_time(stamp)
            start, end = moment - timedelta(seconds=3), moment + timedelta(seconds=10)
            raw = await device.request("POST", "ContentMgmt/search", present="xml",
                                       data=recording_query(channel, start, end))
            rows = [row for row in xml_items(raw, "searchMatchItem")
                    if recording_channel(row.get("playbackURI")) == channel]
            uri = select_recording(rows, moment.isoformat())
            if not uri:
                return None
            source, relay = await device.async_playback_source(safe_rtsp(device, uri, start, end), channel)
            directory = None
            process = None
            try:
                directory = await hass.async_add_executor_job(tempfile.TemporaryDirectory)
                path = Path(directory.name) / "event.mp4"
                process = await asyncio.create_subprocess_exec(
                    get_ffmpeg_manager(hass).binary, "-nostdin", "-loglevel", "error",
                    "-rtsp_transport", "tcp", "-i", source, "-t", "13",
                    "-an", "-vf", "scale=w='min(960,iw)':h=-2", "-c:v", "libx264",
                    "-preset", "ultrafast", "-crf", "26", "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart", "-fs", str(MAX_CLIP), str(path),
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                )
                await process.wait()
                if process.returncode:
                    return None
                def read_clip():
                    with path.open("rb") as file:
                        return file.read(MAX_CLIP + 1)
                clip = await hass.async_add_executor_job(read_clip)
                return clip if len(clip) <= MAX_CLIP and clip[4:8] == b"ftyp" else None
            finally:
                if process and process.returncode is None:
                    with suppress(ProcessLookupError):
                        process.kill()
                    await process.wait()
                await relay.close()
                if directory:
                    await hass.async_add_executor_job(directory.cleanup)
