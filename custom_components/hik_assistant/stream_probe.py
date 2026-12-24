"""Bounded, read-only decoding checks for configured recorder streams."""

import asyncio
from contextlib import suppress
import re

from .hikvision_device import verification_code_for_channel
from .live_relay import LiveRelay


def audio_result(log, returncode, status):
    """Summarize decoded audio without returning samples or FFmpeg logs."""
    mean = re.search(rb"mean_volume:\s*(-?[\d.]+) dB", log)
    peak = re.search(rb"max_volume:\s*(-?[\d.]+) dB", log)
    if returncode == 0 and mean and peak:
        return {"state": "decoded", "mean_db": float(mean[1]), "peak_db": float(peak[1])}
    state = "encrypted_audio" if status.get("state") == "encrypted" else "no_audio"
    return {"state": state}


async def probe_stream(hass, device, entry, camera, stream, *, kind="video", timeout=30):
    """Decode video or audio through an isolated relay without retaining media."""
    if kind not in ("video", "audio"):
        raise ValueError("Invalid stream test type")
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
            if kind == "audio":
                arguments = ("-nostdin", "-hide_banner", "-nostats", "-loglevel", "info",
                             "-threads", "1", "-rtsp_transport", "tcp", "-i", source,
                             "-map", "0:a:0", "-vn", "-t", "3", "-af", "volumedetect", "-f", "null", "-")
            else:
                arguments = ("-nostdin", "-loglevel", "error", "-threads", "1", "-rtsp_transport", "tcp",
                             "-i", source, "-map", "0:v:0", "-an", "-frames:v", "3", "-progress", "pipe:1",
                             "-f", "null", "-")
            process = await asyncio.create_subprocess_exec(
                get_ffmpeg_manager(hass).binary, *arguments, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE if kind == "audio" else asyncio.subprocess.DEVNULL,
            )
            output, errors = await process.communicate()
            if kind == "audio":
                if relay.failure:
                    return {"state": "relay_rejected"}
                return audio_result(errors or b"", process.returncode, relay.audio_status)
            frames = max((int(n) for n in re.findall(rb"(?m)^frame=(\d+)", output)), default=0)
            return {"state": "decoded" if frames else "relay_rejected" if relay.failure else "no_frames",
                    "frames": frames}
    except TimeoutError:
        if kind == "audio" and relay.audio_status.get("state") == "encrypted":
            return {"state": "encrypted_audio"}
        return {"state": "timeout", "frames": 0}
    except OSError:
        return {"state": "ffmpeg_unavailable", "frames": 0}
    finally:
        if process and process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()
        await relay.close()
