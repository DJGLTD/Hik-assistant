"""Loopback H.264 conversion for browsers without HEVC decoding."""

import asyncio
from contextlib import suppress
import logging
import re
import secrets

_LOGGER = logging.getLogger(__name__)


class TranscodeRelay:
    """Serve a single browser-compatible MPEG-TS stream over loopback HTTP."""

    def __init__(self, binary, source, snapshot=None):
        self.binary = binary
        self.source = source
        self.snapshot = snapshot
        self.token = secrets.token_urlsafe(32)
        self.server = None
        self.tasks = set()

    async def start(self):
        self.server = await asyncio.start_server(self._accept, "127.0.0.1", 0, limit=8192)
        port = self.server.sockets[0].getsockname()[1]
        return f"http://127.0.0.1:{port}/{self.token}"

    async def _accept(self, reader, writer):
        task = asyncio.current_task()
        self.tasks.add(task)
        process = errors = feeder = None
        try:
            async with asyncio.timeout(10):
                request = await reader.readuntil(b"\r\n\r\n")
            if request.split(b"\r\n", 1)[0].split()[:2] != [b"GET", ("/" + self.token).encode()]:
                return
            # Stream clients can reopen while an earlier probe is shutting down.
            if len(self.tasks) > 4:
                return
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: video/mp2t\r\nConnection: close\r\n\r\n")
            output = ("-an", "-vf", "scale=w='min(1280,iw)':h=-2", "-c:v", "libx264", "-threads", "2",
                      "-preset", "veryfast", "-tune", "zerolatency", "-pix_fmt", "yuv420p", "-g", "12",
                      "-f", "mpegts", "pipe:1")
            process = await asyncio.create_subprocess_exec(
                self.binary, "-nostdin", "-loglevel", "error", "-xerror", "-err_detect", "explode", "-threads", "2",
                "-rtsp_transport", "tcp", "-i", self.source,
                *output, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            errors = asyncio.create_task(self._read_errors(process.stderr))
            try:
                async with asyncio.timeout(12):
                    # A TS header alone does not establish that video decoded successfully.
                    chunk = await process.stdout.readexactly(32768) if self.snapshot else await process.stdout.read(64 * 1024)
            except (TimeoutError, asyncio.IncompleteReadError):
                chunk = b""
            if not chunk and self.snapshot:
                await self._stop_process(process)
                await errors
                _LOGGER.info("Using camera snapshots for preview after video conversion failed")
                process = await asyncio.create_subprocess_exec(
                    self.binary, "-nostdin", "-loglevel", "error", "-f", "image2pipe", "-framerate", "2",
                    "-c:v", "mjpeg", "-i", "pipe:0", *output, stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                )
                errors = asyncio.create_task(self._read_errors(process.stderr))
                feeder = asyncio.create_task(self._feed_snapshots(process.stdin))
                chunk = await process.stdout.read(64 * 1024)
            while chunk:
                writer.write(chunk)
                await writer.drain()
                chunk = await process.stdout.read(64 * 1024)
        except (OSError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            if feeder:
                feeder.cancel()
                await asyncio.gather(feeder, return_exceptions=True)
            if process:
                await self._stop_process(process)
            if process and errors:
                await errors
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()
            self.tasks.discard(task)

    @staticmethod
    async def _stop_process(process):
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.terminate()
            try:
                async with asyncio.timeout(3):
                    await process.wait()
            except TimeoutError:
                with suppress(ProcessLookupError):
                    process.kill()
                await process.wait()

    async def _feed_snapshots(self, pipe):
        """Provide a low-frame-rate preview when the recorder video is unavailable."""
        try:
            while True:
                image = await self.snapshot()
                if image and image.startswith(b"\xff\xd8\xff"):
                    pipe.write(image)
                    await pipe.drain()
                await asyncio.sleep(0.5)
        except (OSError, TimeoutError):
            pass
        finally:
            pipe.close()

    async def _read_errors(self, reader):
        """Drain FFmpeg diagnostics without exposing stream URLs."""
        last = b""
        while chunk := await reader.read(2048):
            last = (last + chunk)[-2048:]
        if last:
            message = re.sub(r"[a-zA-Z]+://\S+", "[stream]", last.decode(errors="replace"))
            _LOGGER.warning("Camera conversion ended: %s", message.strip())

    async def close(self):
        if self.server:
            self.server.close()
            await self.server.wait_closed()
            self.server = None
        tasks = list(self.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
