"""Loopback H.264 conversion for browsers without HEVC decoding."""

import asyncio
from contextlib import suppress
import secrets


class TranscodeRelay:
    """Serve a single browser-compatible MPEG-TS stream over loopback HTTP."""

    def __init__(self, binary, source):
        self.binary = binary
        self.source = source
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
        process = None
        try:
            async with asyncio.timeout(10):
                request = await reader.readuntil(b"\r\n\r\n")
            if request.split(b"\r\n", 1)[0].split()[:2] != [b"GET", ("/" + self.token).encode()]:
                return
            if len(self.tasks) > 1:
                return
            process = await asyncio.create_subprocess_exec(
                self.binary, "-nostdin", "-loglevel", "error", "-rtsp_transport", "tcp", "-i", self.source,
                "-an", "-vf", "scale=w='min(1280,iw)':h=-2", "-c:v", "libx264", "-preset", "veryfast",
                "-tune", "zerolatency", "-pix_fmt", "yuv420p", "-f", "mpegts", "pipe:1",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            )
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: video/mp2t\r\nConnection: close\r\n\r\n")
            while chunk := await process.stdout.read(64 * 1024):
                writer.write(chunk)
                await writer.drain()
        except (OSError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            if process and process.returncode is None:
                with suppress(ProcessLookupError):
                    process.terminate()
                try:
                    async with asyncio.timeout(3):
                        await process.wait()
                except TimeoutError:
                    with suppress(ProcessLookupError):
                        process.kill()
                    await process.wait()
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()
            self.tasks.discard(task)

    async def close(self):
        if self.server:
            self.server.close()
            await self.server.wait_closed()
            self.server = None
        tasks = list(self.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
