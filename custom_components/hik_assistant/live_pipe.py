"""Send fragmented video over a single authenticated HTTP response."""

import asyncio
from contextlib import suppress

from aiohttp import web
from homeassistant.components.stream.hls import get_codec_string
from homeassistant.setup import async_setup_component

from .transcode import TranscodeRelay


async def read_init(reader):
    """Read a bounded MP4 header before committing response headers."""
    data = bytearray()
    while True:
        header = await reader.readexactly(8)
        length = int.from_bytes(header[:4], "big")
        if length < 8 or length + len(data) > 512 * 1024:
            raise ValueError("Invalid live header")
        data.extend(header)
        data.extend(await reader.readexactly(length - 8))
        if header[4:] == b"moov":
            return bytes(data)


async def serve(request, hass, session, allowed):
    """Consume each ticket once, using only a server-selected loopback source."""
    device, stream, convert = session.pop("pipe")
    process = response = None
    try:
        async with asyncio.timeout(7):
            if not await async_setup_component(hass, "ffmpeg", {}):
                raise ValueError("No FFmpeg")
            from homeassistant.components.ffmpeg import get_ffmpeg_manager

            recording = session.get("kind") == "playback"
            source = stream if recording else await device.async_stream_source(stream, session["channel"])
            native = session.get("native_hevc", False)
            relay = TranscodeRelay(get_ffmpeg_manager(hass).binary, source, copy_video=native or not convert)
            if not allowed():
                raise web.HTTPForbidden()
            process = await asyncio.create_subprocess_exec(
                relay.binary, "-nostdin", "-loglevel", "error", "-threads", "2",
                "-filter_threads", "2", "-rtsp_transport", "tcp", "-analyzeduration", "60000",
                "-probesize", "131072", "-max_delay", "0",
                "-i", source, *relay.output_arguments(fragmented=True, native_hevc=native and not recording),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            init = await read_init(process.stdout)
            codecs = get_codec_string(init)
            if "avc1" not in codecs and not (native and ("hvc1" in codecs or "hev1" in codecs)):
                raise ValueError("Unsupported video")
            if not allowed():
                raise web.HTTPForbidden()
            response = web.StreamResponse(headers={
                "Content-Type": f'video/mp4; codecs="{codecs}"',
                "Cache-Control": "private, no-store", "X-Accel-Buffering": "no",
            })
            await response.prepare(request)
            await response.write(init)
        while allowed():
            async with asyncio.timeout(5):
                chunk = await process.stdout.read(65536)
                if not chunk or not allowed():
                    break
                await response.write(chunk)
    except (TimeoutError, OSError, ValueError, asyncio.IncompleteReadError, RuntimeError):
        if response is None:
            raise web.HTTPBadGateway() from None
    finally:
        if process:
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()
            await process.communicate()
    return response
