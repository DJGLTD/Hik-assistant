"""Decode a recorded event image and clip without changing recorder settings."""

import argparse
import asyncio
from datetime import UTC, datetime, timedelta
from getpass import getpass
import logging
import os
from types import MethodType, SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit

import httpx

from custom_components.hik_assistant.event_clips import EventClips
from custom_components.hik_assistant.event_frames import extract_frame
from custom_components.hik_assistant.explorer import parse_time, recording_page, safe_rtsp
from custom_components.hik_assistant.hikvision_device import HikvisionDevice


async def probe(args):
    origin = urlsplit(args.host)
    if (origin.scheme not in ("http", "https") or not origin.hostname or origin.username
            or origin.password or origin.path not in ("", "/") or origin.query or origin.fragment):
        raise ValueError("Invalid recorder origin")
    password = os.environ.get("HIK_PROBE_PASSWORD") or getpass("Recorder password: ")
    code = getpass("Stream verification code: ") if args.encrypted else None
    binary = args.ffmpeg
    if not binary:
        import shutil
        binary = shutil.which("ffmpeg")
    if not binary:
        import imageio_ffmpeg
        binary = imageio_ffmpeg.get_ffmpeg_exe()
    device = SimpleNamespace(device_info=SimpleNamespace(ip_address=origin.hostname),
                             rtsp_port_forced=args.rtsp_port, protocols=SimpleNamespace(rtsp_port=args.rtsp_port),
                             username=args.username, password=password,
                             entry=SimpleNamespace(options={"verification_code": code}))
    device.async_playback_source = MethodType(HikvisionDevice.async_playback_source, device)
    hass = SimpleNamespace(async_add_executor_job=asyncio.to_thread)
    async with httpx.AsyncClient(auth=httpx.DigestAuth(args.username, password), timeout=30) as client:
        async def request(method, path, *, present=None, data=None):
            response = await client.request(method, args.host.rstrip("/") + "/ISAPI/" + path,
                                            content=data, headers={"Content-Type": "application/xml"})
            response.raise_for_status()
            return response.text
        device.request = request
        if args.check_speaker:
            from custom_components.hik_assistant.talkback import speaker
            device.device_info.is_nvr = True
            try:
                mapping = await speaker(device, args.channel)
                print("Mapped recorder speaker:", mapping[1] if mapping else "none")
            except httpx.HTTPStatusError as error:
                print("Speaker discovery HTTP status:", error.response.status_code)
        end = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=args.minutes_ago)
        start = end - timedelta(minutes=10)
        page = None
        selected = None
        while True:
            rows, page = await recording_page(device, args.channel, start, end, page)
            for row in rows:
                try:
                    first, last = parse_time(row["startTime"]), parse_time(row["endTime"])
                    if last - first >= timedelta(seconds=20):
                        selected = row, first + min((last - first) / 2, timedelta(seconds=30))
                        break
                except (KeyError, TypeError, ValueError):
                    continue
            if selected or not page:
                break
        if not selected:
            raise ValueError("No suitable indexed recording")
        row, moment = selected
        # Exercise the same frame and notification clip extraction used by the integration.
        with patch("homeassistant.setup.async_setup_component", new=AsyncMock(return_value=True)), patch(
            "homeassistant.components.ffmpeg.get_ffmpeg_manager", return_value=SimpleNamespace(binary=binary)
        ):
            async with asyncio.timeout(75):
                if args.export:
                    import subprocess
                    clip = await EventClips().export_range(hass, device, args.channel, moment,
                                                           moment + timedelta(seconds=5))
                    if not clip:
                        raise ValueError("No export")
                    await asyncio.to_thread(subprocess.run, [binary, "-v", "error", "-i", "pipe:0", "-map",
                                            "0:v:0", "-f", "null", "-"], input=clip, check=True,
                                            capture_output=True, timeout=20)
                    print("Decoded five-second recording export:", len(clip), "bytes")
                    return
                image = await extract_frame(hass, device, safe_rtsp(device, row["playbackURI"], moment,
                                            moment + timedelta(seconds=5)), args.channel)
                clip = await EventClips()._capture(hass, device, args.channel, moment.isoformat())
        if not clip or clip[4:8] != b"ftyp":
            raise ValueError("Clip decoding failed")
        print(f"Recorded JPEG: {len(image)} bytes; notification MP4: {len(clip)} bytes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--username", required=True)
    parser.add_argument("--channel", required=True, type=int)
    parser.add_argument("--rtsp-port", default=554, type=int)
    parser.add_argument("--minutes-ago", default=120, type=int)
    parser.add_argument("--encrypted", action="store_true")
    parser.add_argument("--export", action="store_true", help="Decode a five-second recording export in memory")
    parser.add_argument("--check-speaker", action="store_true", help="Read NVR speaker mapping without opening audio")
    parser.add_argument("--ffmpeg")
    args = parser.parse_args()
    if args.channel < 1 or not 1 <= args.minutes_ago <= 1440:
        parser.error("Invalid channel or time window")
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(probe(args))
    except Exception as exc:
        print("Event media probe failed", type(exc).__name__)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
