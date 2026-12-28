"""Loopback H.264 conversion for browsers without HEVC decoding."""

import asyncio
from contextlib import suppress
from dataclasses import replace
import logging
import re
import secrets

_LOGGER = logging.getLogger(__name__)


def tune_live_worker(worker, *, relayed=False):
    """Shorten LL-HLS parts locally without changing the keyframe window."""
    # Only our loopback relay has a known MPEG-TS layout. Keep direct RTSP
    # probing and explicit Home Assistant overrides intact.
    options = getattr(worker, "pyav_options", None)
    if relayed and isinstance(options, dict):
        worker.pyav_options = {"analyzeduration": "350000", **options}
    settings = getattr(worker, "_stream_settings", None)
    if not getattr(settings, "ll_hls", False):
        return
    # Preserve HA's full segment duration. Shorter initial segments can cause
    # a second startup stall while a long-GOP camera prepares the next segment.
    with suppress(AttributeError, TypeError, ValueError):
        if settings.part_target_duration > 2 / 15:
            worker._stream_settings = replace(
                settings, part_target_duration=2 / 15,
                hls_advance_part_limit=max(settings.hls_advance_part_limit, 23),
            )


def tune_recording_worker(worker, *, short_lead=False):
    """Reduce the first playlist wait for our MPEG-TS recording relay only."""
    # HA exposes no per-stream duration argument. Replace the worker's copy
    # before add_provider, never edit the global settings or a live worker.
    settings = getattr(worker, "_stream_settings", None)
    if getattr(settings, "ll_hls", False):
        with suppress(AttributeError, TypeError, ValueError):
            # Keep the requested offset inside the first complete segment.
            # HA allows 100ms tolerance for keyframe alignment.
            part = min(settings.part_target_duration, 0.2) if short_lead else settings.part_target_duration
            target = max(2.0 if short_lead else 3.0, 3 * part) - 0.1
            if settings.min_segment_duration > target:
                worker._stream_settings = replace(
                    settings, min_segment_duration=target, part_target_duration=part,
                    hls_advance_part_limit=max(settings.hls_advance_part_limit, int(3 / part)),
                )
    options = getattr(worker, "pyav_options", None)
    if isinstance(options, dict):
        # Our relay emits MPEG-TS with optional AAC, so avoid a long probe.
        worker.pyav_options = {"analyzeduration": "350000", **options}


def needs_h264(codec):
    """Return whether a source needs browser-compatible H.264 conversion."""
    return str(codec).lower() in ("h265", "h.265", "hevc", "h265+", "h.265+")


def may_have_audio(stream):
    """Treat missing recorder audio metadata as an optional audio track."""
    return getattr(stream, "audio", None) is not False


def dashboard_stream(streams, prefer_secondary=True):
    """Prefer the recorder's regular substream for automatic browser viewing."""
    main = streams[0]
    if prefer_secondary:
        for stream in streams[1:]:
            if (getattr(stream, "type_id", None) == 2 and stream.enabled
                    and (needs_h264(stream.codec) or str(stream.codec).lower() in
                         ("h264", "h.264", "avc", "h264+", "h.264+"))):
                return stream
    if prefer_secondary and needs_h264(main.codec):
        for stream in streams[1:]:
            if stream.enabled and str(stream.codec).lower() in ("h264", "h.264", "avc", "h264+", "h.264+"):
                return stream
    return main


def quality_stream(streams, quality="auto"):
    """Choose the requested main or sub stream, falling back to an available stream."""
    if not streams:
        raise ValueError("No camera streams")
    if len(streams) == 1:
        return streams[0]
    main = next((s for s in streams if getattr(s, "type_id", None) == 1), streams[0])
    if quality == "main":
        return main
    return next((s for s in streams if getattr(s, "type_id", None) == 2 and s.enabled), main)


def stream_quality(stream):
    """Label the selected stream by its actual Hikvision stream number."""
    return "sub" if getattr(stream, "type_id", 1) == 2 else "main"


class TranscodeRelay:
    """Serve browser-compatible MPEG-TS over loopback HTTP."""

    def __init__(self, binary, source, *, copy_video=False, recording=False):
        self.binary = binary
        self.source = source
        self.copy_video = copy_video
        self.recording = recording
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
        process = errors = None
        try:
            async with asyncio.timeout(10):
                request = await reader.readuntil(b"\r\n\r\n")
            if request.split(b"\r\n", 1)[0].split()[:2] != [b"GET", ("/" + self.token).encode()]:
                return
            # Stream clients can reopen while an earlier probe is shutting down.
            if len(self.tasks) > 4:
                return
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: video/mp2t\r\nConnection: close\r\n\r\n")
            output = self.output_arguments()
            process = await asyncio.create_subprocess_exec(
                self.binary, "-nostdin", "-loglevel", "error", "-threads", "2",
                "-rtsp_transport", "tcp",
                "-analyzeduration", "350000" if self.recording else "500000",
                "-i", self.source,
                *output, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            errors = asyncio.create_task(self._read_errors(process.stderr))
            try:
                async with asyncio.timeout(12):
                    chunk = await process.stdout.read(64 * 1024)
            except (TimeoutError, asyncio.IncompleteReadError):
                chunk = b""
            while chunk:
                writer.write(chunk)
                await writer.drain()
                chunk = await process.stdout.read(64 * 1024)
        except (OSError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            if process:
                await self._stop_process(process)
            if process and errors:
                await errors
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()
            self.tasks.discard(task)

    def output_arguments(self, *, fragmented=False, native_hevc=False, ptz=False, live=False):
        """Convert camera audio to AAC while optionally preserving the video stream."""
        video = (("-c:v", "copy") if self.copy_video else
                 ("-vf", "scale=w='min(1280,iw)':h=-2", "-c:v", "libx264", "-threads", "2",
                  "-preset", "superfast" if self.recording else "ultrafast", "-tune", "zerolatency", "-bf", "0",
                  "-pix_fmt", "yuv420p", "-g", "12"))
        if fragmented and self.copy_video and native_hevc:
            video = (*video, "-tag:v", "hvc1")
        tracks = ("-map", "0:v:0", "-map", "0:a:0?", "-c:a", "aac", "-b:a", "96k", *video)
        if fragmented:
            return (*tracks, "-ar", "48000", "-max_interleave_delta", "50000" if ptz else "80000" if live else "150000",
                    "-movflags", "empty_moov+default_base_moof+frag_keyframe+delay_moov",
                    "-frag_duration", "40000" if ptz or live else "80000", "-flush_packets", "1", "-f", "mp4", "pipe:1")
        return (*tracks,
                # 8 kHz AAC priming starts 128 ms before zero. With low mux
                # delay it can arrive after video and wrap to 2**33 - 11520.
                # Shift both clocks equally without buffering extra packets.
                *(("-max_interleave_delta", "150000", "-output_ts_offset", "0.2")
                          if not self.recording else ()),
                "-muxdelay", "0", "-muxpreload", "0", "-flush_packets", "1",
                "-f", "mpegts", "pipe:1")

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
