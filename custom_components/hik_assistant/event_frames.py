"""Extract a single recorded frame for an authorized image search."""

import asyncio
from contextlib import suppress


def normalized_rect(value):
    """Validate a rectangle in Hikvision's 0–1000 coordinate space."""
    if not isinstance(value, dict):
        raise ValueError("Invalid target rectangle")
    rect = {key: int(value[key]) for key in ("x", "y", "width", "height")}
    if (min(rect["x"], rect["y"]) < 0 or min(rect["width"], rect["height"]) < 1
            or rect["x"] + rect["width"] > 1000 or rect["y"] + rect["height"] > 1000):
        raise ValueError("Invalid target rectangle")
    return rect


async def extract_frame(hass, device, uri, channel=None):
    """Decode one frame through the authenticated local playback relay."""
    from homeassistant.setup import async_setup_component

    if not await async_setup_component(hass, "ffmpeg", {}):
        raise ValueError("FFmpeg unavailable")
    from homeassistant.components.ffmpeg import get_ffmpeg_manager
    source, relay = await device.async_playback_source(uri, channel)
    process = None
    try:
        process = await asyncio.create_subprocess_exec(
            get_ffmpeg_manager(hass).binary, "-nostdin", "-loglevel", "error",
            "-rtsp_transport", "tcp", "-i", source, "-an", "-frames:v", "1",
            "-vf", "scale=w='min(1280,iw)':h=-2", "-c:v", "mjpeg", "-f", "image2pipe", "pipe:1",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        async with asyncio.timeout(35):
            image, _ = await process.communicate()
        if process.returncode or not image.startswith(b"\xff\xd8") or len(image) > 8 * 1024 * 1024:
            raise ValueError("Could not decode the recorded frame")
        return image
    finally:
        if process and process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()
        await relay.close()
