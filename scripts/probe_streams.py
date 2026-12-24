"""Check live and recorded stream decoding without saving footage or credentials."""

import argparse
import asyncio
from datetime import UTC, datetime, timedelta
from getpass import getpass
import importlib.util
import logging
import os
from pathlib import Path
import re
import shutil
import sys
from time import monotonic
from urllib.parse import parse_qsl, urlencode, urlsplit
from xml.etree import ElementTree as ET

import httpx


def load_relay():
    """Load the production relay without starting Home Assistant."""
    path = Path(__file__).resolve().parents[1] / "custom_components/hik_assistant/live_relay.py"
    spec = importlib.util.spec_from_file_location("hik_assistant_probe_relay", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def field(node, name):
    """Find an XML field independent of the device namespace."""
    return next((item.text for item in node.iter() if item.tag.rsplit("}", 1)[-1] == name), None)


def stream_ids(raw):
    """Return advertised stream IDs, excluding unrelated XML identifiers."""
    root = ET.fromstring(raw)
    return [int(value) for node in root.iter() if node.tag.rsplit("}", 1)[-1] == "StreamingChannel"
            and (value := field(node, "id")) and value.isdigit()]


def recording_description(channel, start, end):
    """Build a bounded read-only recording search."""
    root = ET.Element("CMSearchDescription", version="2.0", xmlns="http://www.isapi.org/ver20/XMLSchema")
    from uuid import uuid4
    ET.SubElement(root, "searchID").text = str(uuid4())
    ET.SubElement(ET.SubElement(root, "trackIDList"), "trackID").text = str(channel * 100 + 1)
    span = ET.SubElement(ET.SubElement(root, "timeSpanList"), "timeSpan")
    for name, moment in (("startTime", start), ("endTime", end)):
        ET.SubElement(span, name).text = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    ET.SubElement(root, "maxResults").text = "100"
    ET.SubElement(root, "searchResultPostion").text = "0"
    ET.SubElement(ET.SubElement(root, "contentTypeList"), "contentType").text = "video"
    ET.SubElement(ET.SubElement(root, "metadataList"), "metadataDescriptor").text = "recordType.meta.hikvision.com/CMR"
    return ET.tostring(root)


async def decode(relay_module, binary, host, port, user, password, code, stream_id, path, seconds, audio_only=False):
    """Decode to the null muxer and return only non-sensitive measurements."""
    relay = relay_module.LiveRelay(host, port, stream_id, user, password, code, resource_path=path)
    process = None
    started = monotonic()
    try:
        source = await relay.start()
        process = await asyncio.create_subprocess_exec(
            binary, "-nostdin", "-loglevel", "error", "-threads", "1", "-rtsp_transport", "tcp",
            "-i", source, "-t", str(seconds),
            *(("-map", "0:a:0", "-vn") if audio_only else ("-map", "0:v:0", "-an")),
            "-progress", "pipe:1", "-f", "null", "-",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        async with asyncio.timeout(seconds + 30):
            output, errors = await process.communicate()
        frames = [int(n) for n in re.findall(rb"(?m)^frame=(\d+)", output)]
        times = [int(n) for n in re.findall(rb"(?m)^out_time_us=(-?\d+)", output)]
        status = re.search(rb"(?:failed: |returned )(\d{3})", errors)
        return {"frames": max(frames, default=0), "output_us": max(times, default=0), "exit": process.returncode,
                "rtsp_status": int(status[1]) if status else None,
                "relay_rejected": bool(relay.failure), "seconds": round(monotonic() - started, 1),
                "audio": relay.audio_status["state"]}
    finally:
        if process and process.returncode is None:
            process.kill()
            await process.wait()
        await relay.close()


async def main(args):
    """Discover the requested channel and test only its read-only streams."""
    origin = urlsplit(args.host)
    if (origin.scheme not in ("http", "https") or not origin.hostname or origin.username or origin.password
            or origin.path not in ("", "/") or origin.query or origin.fragment):
        raise ValueError("Use an HTTP(S) recorder origin without credentials")
    base = args.host.rstrip("/")
    user = args.username
    password = os.environ.get("HIK_PROBE_PASSWORD") or getpass("Recorder password: ")
    code = getpass("Stream verification code: ") if args.encrypted else None
    binary = args.ffmpeg or shutil.which("ffmpeg")
    if not binary:
        import imageio_ffmpeg
        binary = imageio_ffmpeg.get_ffmpeg_exe()
    relay = load_relay()
    success = True

    async def check(label, stream_id, path):
        nonlocal success
        for audio_only in ([False, True] if args.audio else [False]):
            result = await decode(relay, binary, origin.hostname, args.rtsp_port, user, password, code,
                                  stream_id, path, args.seconds, audio_only)
            print(label, "audio" if audio_only else "video", result)
            success &= result["exit"] == 0 and (result["output_us"] > 0 if audio_only else result["frames"] > 0)
    async with httpx.AsyncClient(auth=httpx.DigestAuth(user, password), timeout=30, follow_redirects=False) as client:
        response = await client.get(base + "/ISAPI/Streaming/channels")
        response.raise_for_status()
        ids = stream_ids(response.content)
        channel = args.channel or next((value // 100 for value in ids if value % 100 == 1), None)
        stream_id = channel * 100 + (2 if args.sub else 1) if channel else None
        if stream_id not in ids:
            raise ValueError("Requested stream is not advertised by the recorder")
        if args.mode in ("live", "both"):
            await check("Live", str(stream_id), None)
        if args.mode in ("recorded", "both"):
            start = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=args.minutes_ago)
            end = start + timedelta(seconds=args.seconds + 5)
            response = await client.post(base + "/ISAPI/ContentMgmt/search",
                                         content=recording_description(channel, start, end),
                                         headers={"Content-Type": "application/xml"})
            response.raise_for_status()
            root = ET.fromstring(response.content)
            paths = [field(node, "playbackURI") for node in root.iter()
                     if node.tag.rsplit("}", 1)[-1] == "searchMatchItem"]
            path = next((urlsplit(uri) for uri in paths if uri and
                         re.match(rf"^/streaming/tracks/{channel}01(?:/|$)", urlsplit(uri).path, re.I)), None)
            if not path:
                print("Recorded: no indexed recording for the selected interval")
                return False
            query = dict(parse_qsl(path.query))
            query.update(starttime=start.strftime("%Y%m%dT%H%M%SZ"), endtime=end.strftime("%Y%m%dT%H%M%SZ"))
            await check("Recorded", "", path.path + "?" + urlencode(query))
    return success


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--username", required=True)
    parser.add_argument("--channel", type=int)
    parser.add_argument("--rtsp-port", type=int, default=554)
    parser.add_argument("--sub", action="store_true")
    parser.add_argument("--encrypted", action="store_true")
    parser.add_argument("--audio", action="store_true", help="Also check audio decoding")
    parser.add_argument("--mode", choices=("live", "recorded", "both"), default="both")
    parser.add_argument("--seconds", type=int, choices=range(1, 11), default=3)
    parser.add_argument("--minutes-ago", type=int, default=120)
    parser.add_argument("--ffmpeg")
    args = parser.parse_args()
    if not 1 <= args.minutes_ago <= 1440:
        parser.error("--minutes-ago must be between 1 and 1440")
    logging.disable(logging.CRITICAL)
    try:
        sys.exit(0 if asyncio.run(main(args)) else 1)
    except Exception as exc:
        print("Stream probe failed", type(exc).__name__)
        sys.exit(1)
