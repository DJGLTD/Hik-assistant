"""Time Home Assistant's first HLS master playlist with synthetic MPEG-TS."""

import asyncio
from contextlib import suppress
import tempfile
from time import monotonic

from homeassistant.components.camera.prefs import DynamicStreamSettings
from homeassistant.components.stream import Stream
from homeassistant.components.stream.core import StreamSettings
from homeassistant.components.stream.hls import HlsMasterPlaylistView
from homeassistant.core import HomeAssistant
from imageio_ffmpeg import get_ffmpeg_exe

from custom_components.hik_assistant.transcode import tune_recording_worker


async def synthetic(reader, writer):
    """Serve real-time test footage with two-second keyframes on loopback."""
    await reader.readuntil(b"\r\n\r\n")
    writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: video/mp2t\r\nConnection: close\r\n\r\n")
    process = await asyncio.create_subprocess_exec(
        get_ffmpeg_exe(), "-v", "error", "-re", "-f", "lavfi", "-i",
        "testsrc2=size=640x360:rate=15", "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono",
        "-t", "20", "-c:v", "libx264", "-g", "30", "-sc_threshold", "0",
        "-preset", "ultrafast", "-tune", "zerolatency", "-c:a", "aac",
        "-muxdelay", "0", "-flush_packets", "1", "-f", "mpegts", "pipe:1",
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        with suppress(ConnectionError):
            while chunk := await process.stdout.read(65536):
                writer.write(chunk)
                await writer.drain()
    finally:
        writer.close()
        if process.returncode is None:
            process.kill()
        await process.communicate()


async def measure(hass, url, tuned):
    worker = Stream(hass, url, pyav_options={}, stream_settings=StreamSettings(
        ll_hls=True, min_segment_duration=5.9, part_target_duration=1,
        hls_advance_part_limit=3, hls_part_timeout=2,
    ), dynamic_stream_settings=DynamicStreamSettings(), stream_label="synthetic")
    if tuned != "Baseline":
        tune_recording_worker(worker, short_lead=tuned == "Access")
    start = monotonic()
    try:
        async with asyncio.timeout(25):
            response = await HlsMasterPlaylistView().handle(None, worker, "", "")
        assert response.status == 200 and "avc1" in response.text and "mp4a" in response.text
        return monotonic() - start
    finally:
        await worker.stop()


async def main():
    with tempfile.TemporaryDirectory() as root:
        hass = HomeAssistant(root)
        async with await asyncio.start_server(synthetic, "127.0.0.1", 0) as server:
            url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/synthetic"
            for tuned in ("Baseline", "Regular", "Access"):
                result = await measure(hass, url, tuned)
                print(f"{tuned} master playlist {result:.2f}s", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
