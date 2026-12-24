"""Short, access-controlled recording clips for companion notifications."""

import asyncio
import base64
import binascii
from collections import OrderedDict
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
import re
import tempfile
from time import monotonic, time
from uuid import UUID, uuid4

MAX_CLIP = 8 * 1024 * 1024
MAX_TOTAL = 32 * 1024 * 1024
MAX_ITEMS = 64
RETENTION = 48 * 3600


def clip_stamp(value):
    """Keep only timezone-aware event timestamps in retained metadata."""
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.astimezone(UTC).isoformat() if stamp.tzinfo else None
    except (ValueError, OverflowError):
        return None


def clip_byte_range(header, size):
    """Resolve a single HTTP byte range to an exclusive end offset."""
    if not header:
        return 0, size
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header.strip())
    if not match or not size or not any(match.groups()):
        raise ValueError("Invalid byte range")
    first, last = match.groups()
    if not first:
        length = int(last)
        if not length:
            raise ValueError("Invalid byte range")
        return max(0, size - length), size
    start = int(first)
    end = min(size, int(last) + 1) if last else size
    if start >= end or start >= size:
        raise ValueError("Invalid byte range")
    return start, end


def clip_recording_window(rows, moment, start, end):
    """Limit the export to the actual recording containing the event."""
    from .explorer import parse_time

    for row in rows:
        try:
            first, last = parse_time(row["startTime"]), parse_time(row["endTime"])
            uri = row["playbackURI"]
            if uri and first <= moment < last:
                return uri, max(start, first), min(end, last)
        except (KeyError, TypeError, ValueError):
            continue
    return None


async def find_clip_recording(device, channel, moment, start, end):
    """Wait briefly for a recent event's post-roll and recorder indexing."""
    from .explorer import recording_at

    age = (datetime.now(UTC) - moment).total_seconds()
    recent = 0 <= age <= 120
    if recent and age < 10:
        await asyncio.sleep(10 - age)
    for delay in (0, 3, 6, 10) if recent else (0,):
        if delay:
            await asyncio.sleep(delay)
        row = await recording_at(device, channel, start, end, moment)
        if row:
            return clip_recording_window([row], moment, start, end)
    return None


class EventClips:
    """Bound memory use and concurrent recording exports."""

    def __init__(self, store=None):
        self.entries = OrderedDict()
        self.exports = asyncio.Semaphore(2)
        self.pending = {}
        self.waiters = {}
        self.store = store
        self.views = OrderedDict()

    def _save(self):
        if self.store:
            def serialize():
                return {"entries": {token: {"clip": base64.b64encode(clip).decode("ascii"),
                        "entry": entry, "channel": channel, "expires": expires, "stamp": stamp}
                        for token, (clip, entry, channel, expires, stamp) in self.entries.items()}}
            self.store.async_delay_save(serialize, 1)

    async def load(self):
        """Restore bounded, unexpired clips after a Home Assistant restart."""
        if not self.store:
            return
        data = await self.store.async_load() or {}
        if not isinstance(data, dict):
            return
        records = data.get("entries", {})
        if not isinstance(records, dict):
            return
        now = time()
        for token, record in list(records.items())[-MAX_ITEMS:]:
            try:
                if not isinstance(token, str) or not isinstance(record, dict):
                    continue
                UUID(token)
                encoded, entry, channel, expires = (record[k] for k in ("clip", "entry", "channel", "expires"))
                if (not isinstance(encoded, str) or len(encoded) > (MAX_CLIP + 2) // 3 * 4
                        or not isinstance(entry, str) or type(channel) is not int
                        or not isinstance(expires, (int, float)) or not now < expires <= now + RETENTION):
                    continue
                clip = base64.b64decode(encoded, validate=True)
                if len(clip) <= MAX_CLIP and clip[4:8] == b"ftyp":
                    self.entries[token] = (clip, entry, channel, expires, clip_stamp(record.get("stamp")))
                    self._prune()
            except (ValueError, TypeError, KeyError, binascii.Error):
                continue
        if len(self.entries) != len(records):
            self._save()

    def cleanup(self):
        """Remove expired clips and persist any changes."""
        count = len(self.entries)
        self._prune()
        if count != len(self.entries):
            self._save()

    def _prune(self):
        now = time()
        for token, (_, _, _, expires, _) in list(self.entries.items()):
            if expires <= now:
                del self.entries[token]
        while (len(self.entries) > MAX_ITEMS
               or sum(len(item[0]) for item in self.entries.values()) > MAX_TOTAL):
            self.entries.popitem(last=False)

    def put(self, clip, entry, channel, stamp=None):
        if len(clip) > MAX_CLIP or clip[4:8] != b"ftyp":
            raise ValueError("Invalid event clip")
        token = str(uuid4())
        self.entries[token] = (clip, entry, int(channel), time() + RETENTION, clip_stamp(stamp))
        self._prune()
        self._save()
        return token

    def get(self, token):
        self.cleanup()
        return self.entries.get(token)

    def first_view(self, user_id, token):
        """Coalesce range requests from the same clip playback."""
        now = monotonic()
        key = (user_id, token)
        previous = self.views.pop(key, None)
        self.views[key] = now
        while len(self.views) > 1024:
            self.views.popitem(last=False)
        return previous is None or now - previous > 60

    async def capture(self, hass, device, channel, stamp):
        """Share an in-flight export for identical camera timestamps."""
        normalized = clip_stamp(stamp)
        if not normalized:
            raise ValueError("Invalid event timestamp")
        key = (device.entry.entry_id, int(channel), normalized)
        task = self.pending.get(key)
        if task is None:
            if len(self.pending) >= MAX_ITEMS:
                return None
            async def bounded_capture():
                async with asyncio.timeout(60):
                    return await self._capture(hass, device, channel, normalized)

            task = asyncio.create_task(bounded_capture())
            self.pending[key] = task

            def finished(done):
                if self.pending.get(key) is done:
                    self.pending.pop(key, None)
                if not done.cancelled():
                    done.exception()

            task.add_done_callback(finished)
        # One notification timing out must not cancel another's shared export.
        self.waiters[task] = self.waiters.get(task, 0) + 1
        try:
            return await asyncio.shield(task)
        finally:
            count = self.waiters[task] - 1
            if count:
                self.waiters[task] = count
            else:
                self.waiters.pop(task)
                if not task.done():
                    if self.pending.get(key) is task:
                        self.pending.pop(key)
                    task.cancel()

    def close_entry(self, entry_id):
        """Cancel exports belonging to an unloaded recorder."""
        for key, task in list(self.pending.items()):
            if key[0] == entry_id:
                task.cancel()
                self.pending.pop(key, None)

    async def export_range(self, hass, device, channel, start, end):
        """Require complete coverage before opening the recording relay."""
        from homeassistant.setup import async_setup_component
        from .explorer import recording_at

        row = await recording_at(device, channel, start, end, start)
        window = clip_recording_window([row], start, start, end) if row else None
        if not window or window[2] < end or not await async_setup_component(hass, "ffmpeg", {}):
            return None
        return await self._encode(hass, device, channel, window, download=True)

    async def _capture(self, hass, device, channel, stamp):
        """Export a short recording around the event using the playback relay."""
        from homeassistant.setup import async_setup_component
        from .explorer import parse_time

        moment = parse_time(stamp)
        start, end = moment - timedelta(seconds=3), moment + timedelta(seconds=10)
        async with self.exports:
            if not await async_setup_component(hass, "ffmpeg", {}):
                return None
        recording = await find_clip_recording(device, channel, moment, start, end)
        if not recording:
            return None
        return await self._encode(hass, device, channel, recording)

    async def _encode(self, hass, device, channel, recording, download=False):
        from homeassistant.components.ffmpeg import get_ffmpeg_manager
        from .explorer import safe_rtsp

        uri, start, end = recording
        limit = 48 * 1024 * 1024 if download else MAX_CLIP
        async with self.exports:
            source, relay = await device.async_playback_source(safe_rtsp(device, uri, start, end), channel)
            directory = None
            process = None
            try:
                directory = await hass.async_add_executor_job(tempfile.TemporaryDirectory)
                path = Path(directory.name) / "event.mp4"
                # Preserve available audio for expanded notifications. Retry video-only
                # when a recorder advertises an audio codec FFmpeg cannot decode.
                for audio in (True, False):
                    audio_args = ("-map", "0:a:0?", "-c:a", "aac", "-b:a", "64k", "-ac", "1") if audio else ("-an",)
                    process = await asyncio.create_subprocess_exec(
                        get_ffmpeg_manager(hass).binary, "-nostdin", "-y", "-loglevel", "error",
                        "-rtsp_transport", "tcp", "-i", source, "-t", str((end - start).total_seconds()),
                        "-map", "0:v:0", *audio_args, "-vf", "scale=w='min(960,iw)':h=-2", "-c:v", "libx264",
                        "-preset", "ultrafast", "-crf", "26", "-maxrate", "1200k", "-bufsize", "2400k",
                        "-pix_fmt", "yuv420p",
                        "-movflags", "+faststart", "-fs", str(limit),
                        *(("-progress", "pipe:1") if download else ()), str(path),
                        stdout=asyncio.subprocess.PIPE if download else asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    if download:
                        progress, _ = await process.communicate()
                        times = re.findall(rb"(?m)^out_time_us=(\d+)", progress)
                        if not process.returncode and (not times or int(times[-1]) / 1e6 < (end-start).total_seconds() - .25):
                            return None
                    else:
                        await process.wait()
                    if not process.returncode:
                        break
                if process.returncode:
                    return None
                def read_clip():
                    with path.open("rb") as file:
                        return file.read(limit + 1)
                clip = await hass.async_add_executor_job(read_clip)
                return clip if len(clip) <= limit and clip[4:8] == b"ftyp" else None
            finally:
                if process and process.returncode is None:
                    with suppress(ProcessLookupError):
                        process.kill()
                    await process.wait()
                await relay.close()
                if directory:
                    await hass.async_add_executor_job(directory.cleanup)
