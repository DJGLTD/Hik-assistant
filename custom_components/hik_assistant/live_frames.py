"""Bounded still-image extraction from authenticated live video."""

import asyncio
from collections import OrderedDict
from contextlib import suppress
from time import monotonic

import httpx

MAX_IMAGE = 8 * 1024 * 1024


class LiveFrames:
    """Share short-lived live frame extraction across preview requests."""

    def __init__(self, hass, device):
        self.hass, self.device = hass, device
        self.cache = OrderedDict()
        self.snapshot_failures = OrderedDict()
        self.pending = {}
        self.slots = asyncio.Semaphore(2)

    async def frame(self, stream, channel, width=1280):
        width = max(160, min(1280, width or 1280))
        key = (stream.id, channel, width)
        cached = self.cache.get(key)
        if cached and cached[0] > monotonic():
            self.cache.move_to_end(key)
            return cached[1]
        task = self.pending.get(key)
        if task is None:
            if len(self.pending) >= 32:
                return None
            task = asyncio.create_task(self._capture(key, stream, channel, width))
            self.pending[key] = task

            def finished(done):
                if self.pending.get(key) is done:
                    self.pending.pop(key, None)
                if not done.cancelled():
                    done.exception()

            task.add_done_callback(finished)
        return await asyncio.shield(task)

    async def _capture(self, key, stream, channel, width):
        image = None
        try:
            async with self.slots:
                image = await self._extract(stream, channel, width)
        except (OSError, ValueError, TimeoutError, httpx.HTTPError):
            pass
        if not image or not image.startswith(b"\xff\xd8") or len(image) > MAX_IMAGE:
            image = None
        self.cache[key] = (monotonic() + (2 if image else 15), image)
        self.cache.move_to_end(key)
        while len(self.cache) > 32:
            self.cache.popitem(last=False)
        return image

    async def _extract(self, stream, channel, width):
        from homeassistant.setup import async_setup_component

        if not await async_setup_component(self.hass, "ffmpeg", {}):
            return None
        from homeassistant.components.ffmpeg import get_ffmpeg_manager

        source = await self.device.async_stream_source(stream, channel)
        process = None
        try:
            process = await asyncio.create_subprocess_exec(
                get_ffmpeg_manager(self.hass).binary, "-nostdin", "-loglevel", "error",
                "-rtsp_transport", "tcp", "-i", source, "-an", "-frames:v", "1",
                "-vf", f"scale=w='min({width},iw)':h=-2", "-c:v", "mjpeg", "-f", "image2pipe", "pipe:1",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            )
            async with asyncio.timeout(25):
                image = await process.stdout.read(MAX_IMAGE + 1)
                if len(image) > MAX_IMAGE:
                    return None
                # read() may return a partial pipe buffer before EOF.
                while chunk := await process.stdout.read(65536):
                    image += chunk
                    if len(image) > MAX_IMAGE:
                        return None
                await process.wait()
            return image if process.returncode == 0 else None
        finally:
            if process and process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()
                await process.wait()

    async def close(self):
        tasks = list(self.pending.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.pending.clear()
        self.cache.clear()
        self.snapshot_failures.clear()

    def snapshot_failed(self, key):
        return self.snapshot_failures.get(key, 0) > monotonic()

    def defer_snapshot(self, key):
        self.snapshot_failures[key] = monotonic() + 30
        self.snapshot_failures.move_to_end(key)
        while len(self.snapshot_failures) > 64:
            self.snapshot_failures.popitem(last=False)


async def preview_image(device, stream, channel, width=None, height=None):
    """Prefer camera JPEGs, then decode the configured live stream if needed."""
    frames = getattr(device, "live_frames", None)
    key = (stream.id, channel) if frames else None
    if frames and frames.snapshot_failed(key):
        return await frames.frame(stream, channel, width)
    try:
        image = await asyncio.wait_for(device.get_camera_image(stream, width, height), 15)
        if image and image.startswith(b"\xff\xd8") and len(image) <= MAX_IMAGE:
            return image
    except (OSError, TimeoutError, httpx.HTTPError, ValueError):
        pass
    if hasattr(stream, "use_alternate_picture_url") and not stream.use_alternate_picture_url:
        stream.use_alternate_picture_url = True
        try:
            image = await asyncio.wait_for(device.get_camera_image(stream, width, height), 8)
            if image and image.startswith(b"\xff\xd8") and len(image) <= MAX_IMAGE:
                return image
        except (OSError, TimeoutError, httpx.HTTPError, ValueError):
            pass
    if frames:
        frames.defer_snapshot(key)
    return await frames.frame(stream, channel, width) if frames else None
