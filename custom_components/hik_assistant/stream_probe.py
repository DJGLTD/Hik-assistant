"""Bounded, read-only video decoding checks for configured recorder streams."""

import asyncio
from contextlib import suppress
import re

from .hikvision_device import verification_code_for_channel
from .live_relay import LiveRelay


async def probe_stream(hass, device, entry, camera, stream, *, timeout=30):
    """Decode a few frames through an isolated relay without retaining footage."""
    from homeassistant.setup import async_setup_component

    if not await async_setup_component(hass, "ffmpeg", {}):
        return {"state": "ffmpeg_unavailable", "frames": 0}
    from homeassistant.components.ffmpeg import get_ffmpeg_manager
    relay = LiveRelay(device.device_info.ip_address,
                      device.rtsp_port_forced or device.protocols.rtsp_port,
                      str(stream.id), device.username, device.password,
                      verification_code_for_channel(entry.options, camera.id))
    process = None
    try:
        async with asyncio.timeout(timeout):
            source = await relay.start()
            process = await asyncio.create_subprocess_exec(
                get_ffmpeg_manager(hass).binary, "-nostdin", "-loglevel", "error",
                "-threads", "1", "-rtsp_transport", "tcp", "-i", source,
                "-map", "0:v:0", "-an", "-frames:v", "3", "-progress", "pipe:1",
                "-f", "null", "-", stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            output, _ = await process.communicate()
            frames = max((int(n) for n in re.findall(rb"(?m)^frame=(\d+)", output)), default=0)
            return {"state": "decoded" if frames else "relay_rejected" if relay.failure else "no_frames",
                    "frames": frames}
    except TimeoutError:
        return {"state": "timeout", "frames": 0}
    except OSError:
        return {"state": "ffmpeg_unavailable", "frames": 0}
    finally:
        if process and process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()
        await relay.close()
