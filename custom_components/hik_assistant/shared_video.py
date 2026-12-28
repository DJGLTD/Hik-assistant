"""Short-lived shared live producers. Only authenticated views consume fragments."""

import asyncio
from collections import deque
from contextlib import suppress
from time import monotonic

from aiohttp import web
from homeassistant.components.stream.hls import get_codec_string
from homeassistant.setup import async_setup_component

from .live_pipe import read_init
from .transcode import TranscodeRelay

LIMIT = 8 * 1024 * 1024
MAX_WARM = 7


def boxes(data):
    """Walk the ordinary 32-bit MP4 boxes emitted by our local muxer."""
    while data:
        size = int.from_bytes(data[:4], "big")
        if not 8 <= size <= len(data):
            raise ValueError("Bad MP4 box")
        yield data[4:8], data[8:size]
        data = data[size:]


def independent(moof):
    """Find the sync flag of the first video sample. Video is mapped first."""
    for name, traf in boxes(moof):
        if name != b"traf":
            continue
        default = None
        video = False
        for kind, data in boxes(traf):
            flags = int.from_bytes(data[:4], "big")
            if kind == b"tfhd":
                video = data[4:8] == b"\0\0\0\1"
                if flags & 32:
                    pos = 8 + 8 * bool(flags & 1) + 4 * (flags & 26).bit_count()
                    default = data[pos:pos+4]
            if kind == b"trun" and video and int.from_bytes(data[4:8], "big"):
                pos = 8 + 4 * bool(flags & 1)
                if flags & 4:
                    default = data[pos:pos+4]
                elif flags & 1024:
                    pos += 4 * (flags & 768).bit_count()
                    default = data[pos:pos+4]
                return bool(default and len(default) == 4 and not int.from_bytes(default, "big") & 65536)
    return False


async def fragment(reader):
    data = bytearray()
    sync = False
    while True:
        header = await reader.readexactly(8)
        size = int.from_bytes(header[:4], "big")
        if size < 8 or size + len(data) > LIMIT:
            raise ValueError("Invalid fragment")
        body = await reader.readexactly(size - 8)
        data.extend(header)
        data.extend(body)
        if header[4:] == b"moof":
            sync = independent(body)
        if header[4:] == b"mdat":
            return sync, bytes(data)


class Feed:
    def __init__(self, pool=None):
        self.pool = pool
        self.readers = 0
        self.reserved = 0
        self.until = monotonic() + 8
        self.history = deque()
        # A writer awaiting socket drain can miss the last packets before a
        # sync sample. Keep a short tail for existing subscribers only.
        self.tail = deque()
        self.tail_size = 0
        self.size = self.sequence = 0
        self.changed = asyncio.Event()
        self.closed = False
        self.last = self.group_start = 0

    def publish(self, sync, chunk):
        if sync:
            self.tail.clear()
            self.tail_size = 0
            if self.readers:
                for item in reversed(self.history):
                    if len(self.tail) >= 16 or self.tail_size + len(item[2]) > LIMIT // 4:
                        break
                    self.tail.appendleft(item)
                    self.tail_size += len(item[2])
            self.history.clear()
            self.size = 0
            self.group_start = monotonic()
        self.last = monotonic()
        self.sequence += 1
        self.history.append((self.sequence, sync, chunk))
        self.size += len(chunk)
        while self.tail and self.tail_size + self.size > LIMIT:
            self.tail_size -= len(self.tail.popleft()[2])
        while self.size > LIMIT or len(self.history) > 160:
            self.size -= len(self.history.popleft()[2])
        self.changed.set()
        self.changed = asyncio.Event()

    async def run(self, hass, device, channel, stream, convert, native, ptz):
        process = None
        try:
            async with asyncio.timeout(8):
                if not await async_setup_component(hass, "ffmpeg", {}):
                    return
                from homeassistant.components.ffmpeg import get_ffmpeg_manager

                source = await device.async_stream_source(stream, channel)
                relay = TranscodeRelay(get_ffmpeg_manager(hass).binary, source, copy_video=native or not convert)
                process = await asyncio.create_subprocess_exec(
                    relay.binary, "-nostdin", "-loglevel", "error", "-threads", "2",
                    "-filter_threads", "2", "-rtsp_transport", "tcp", "-analyzeduration", "60000",
                    "-probesize", "131072", "-max_delay", "0", "-i", source,
                    *relay.output_arguments(fragmented=True, native_hevc=native, ptz=ptz, live=True),
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
                self.init = await read_init(process.stdout)
                self.codecs = get_codec_string(self.init)
                if "avc1" not in self.codecs and not (native and "hvc1" in self.codecs):
                    return
            while self.readers or monotonic() < self.until:
                async with asyncio.timeout(5):
                    self.publish(*await fragment(process.stdout))
        except (TimeoutError, OSError, ValueError, asyncio.IncompleteReadError, RuntimeError):
            return
        finally:
            self.closed = True
            self.changed.set()
            self.history.clear()
            if process:
                if process.returncode is None:
                    with suppress(ProcessLookupError):
                        process.kill()
                await process.communicate()

    async def serve(self, request, allowed):
        self.readers += 1
        self.reserved = 0
        response = None
        cursor = None
        try:
            while allowed() and not self.closed:
                event = self.changed
                batch = tuple(self.history)
                if (cursor is None and batch and batch[0][1] and monotonic() - self.last < .45
                        and monotonic() - self.group_start < 5):
                    cursor = batch[0][0] - 1
                    response = web.StreamResponse(headers={
                        "Content-Type": f'video/mp4; codecs="{self.codecs}"',
                        "X-Hik-Join-Bytes": str(len(self.init) + self.size),
                        "Cache-Control": "private, no-store", "X-Accel-Buffering": "no"})
                    await response.prepare(request)
                    if not allowed():
                        break
                    await response.write(self.init)
                if cursor is not None:
                    if batch and cursor + 1 < batch[0][0]:
                        batch = tuple(self.tail) + batch
                    for number, _, chunk in batch:
                        if number <= cursor:
                            continue
                        if not allowed() or number != cursor + 1:
                            return response
                        async with asyncio.timeout(2):
                            await response.write(chunk)
                        cursor = number
                if not allowed():
                    break
                await asyncio.wait_for(event.wait(), 5 if response is None else 3)
        except (TimeoutError, OSError):
            pass
        finally:
            self.readers -= 1
            self.until = max(self.until, monotonic() + 6)
            if self.pool:
                self.pool.trim()
        if response is None:
            raise web.HTTPBadGateway()
        return response


class Pool:
    def __init__(self, hass):
        self.hass = hass
        self.feeds = {}

    def trim(self):
        idle = sorted(((k, f) for k, f in self.feeds.items() if not f.readers and f.reserved <= monotonic()),
                      key=lambda item: item[1].until)
        for key, feed in idle[:-MAX_WARM]:
            self.feeds.pop(key)
            feed.task.cancel()

    def acquire(self, key, device, channel, stream, convert, native, ptz, *, warm=False, priority=False):
        feed = self.feeds.get(key)
        if feed and not feed.closed:
            if not warm:
                # Protect the gap between issuing a ticket and its media GET.
                feed.reserved = monotonic() + 5
            feed.until = monotonic() + (25 if warm else 8)
            return feed
        idle = [(k, f) for k, f in self.feeds.items() if not f.readers and f.reserved <= monotonic()]
        if len(idle) >= MAX_WARM or len(self.feeds) >= 8:
            # Let visible SD tiles reclaim idle HD slots after closing a viewer.
            if warm and not priority and getattr(stream, "type_id", None) == 2:
                idle = [(k, f) for k, f in idle if getattr(f, "main", False)]
                priority = bool(idle)
            if not idle or (warm and not priority):
                return None
            victim, old = min(idle, key=lambda item: item[1].until)
            self.feeds.pop(victim)
            old.task.cancel()
        feed = self.feeds[key] = Feed(self)
        feed.main = getattr(stream, "type_id", None) == 1
        if warm:
            feed.until = monotonic() + 25
        else:
            feed.reserved = monotonic() + 5
        feed.task = self.hass.async_create_background_task(
            feed.run(self.hass, device, channel, stream, convert, native, ptz), "Hik Assistant shared live video")

        def remove(_):
            feed.closed = True
            feed.changed.set()
            if self.feeds.get(key) is feed:
                self.feeds.pop(key)

        feed.task.add_done_callback(remove)
        return feed

    async def close_entry(self, entry):
        tasks = [f.task for key, f in self.feeds.items() if key[0] == entry]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
