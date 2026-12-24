"""Run an explicitly requested, read-only AcuSeek probe against a recorder."""

import argparse
import asyncio
from datetime import UTC, datetime, timedelta
from getpass import getpass
import os
import json
import re
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx

from custom_components.hik_assistant.explorer import (
    DeviceSearchError, indexed_events, picture_search, recorder_picture, seek_capabilities, text_search,
)


async def probe(args, password):
    """Create and release one search task without printing footage or credentials."""
    async def report_search_stage(response):
        if args.mode != "human-check" or not any(part in response.request.url.path for part in
                ("/humanModel", "/humanRecognition/searchByPic")):
            return
        await response.aread()
        try:
            data = response.json()
            code = str(data.get("subStatusCode", ""))
            code = code if re.fullmatch(r"[A-Za-z0-9_-]{0,64}", code) else "redacted"
            print(f"{response.request.method} {response.request.url.path.rsplit('/', 1)[-1]}: "
                  f"HTTP {response.status_code}, code {code}, model available {bool(data.get('modelData'))}")
        except (ValueError, AttributeError):
            print(f"Search stage: HTTP {response.status_code}, non-JSON response")

    async with httpx.AsyncClient(timeout=90, follow_redirects=False,
                                 event_hooks={"response": [report_search_stage]}) as client:
        device = SimpleNamespace(
            _session=client,
            _auth_method=httpx.DigestAuth(args.username, password),
            host=args.host.rstrip("/"),
            get_isapi_url=lambda path: f"{args.host.rstrip('/')}/ISAPI/{path}",
        )
        end = datetime.now(UTC)
        payload = {
            "channelList": [args.channel],
            "startTime": (end - timedelta(minutes=args.minutes)).isoformat(timespec="seconds"),
            "endTime": end.isoformat(timespec="seconds"),
            "text": "person",
            "language": "English",
            "similarity": 60,
        }
        try:
            async with asyncio.timeout(args.timeout):
                if args.mode == "status":
                    status = await seek_capabilities(device, args.channel, overview=True)
                    print(f"Consent: {status['consent']}; linked camera engines: {len(status['engines'] or [])}")
                    print(f"Recorder engines: {status['engineOverview']}")
                    return 0
                if args.mode == "human-capabilities":
                    response = await client.get(device.get_isapi_url("Intelligent/humanRecognition/capabilities?format=json"),
                                                auth=device._auth_method)
                    response.raise_for_status()
                    data = response.json()
                    print(f"Human search capabilities: sync={data.get('isSupportSync', 'unknown')}, "
                          f"async={data.get('isSupportAsync', 'unknown')}")
                    return 0
                if args.mode in ("picture", "image-check", "model-check", "face-check", "human-check"):
                    events = await indexed_events(device, args.channel, end - timedelta(minutes=args.minutes), end)
                    if args.mode == "human-check":
                        human = next((item for item in events if item.get("targetType") == "human"
                                      and item.get("image", {}).get("filePath")), None)
                        if not human:
                            print("No indexed person image found in the requested interval.")
                            return 1
                        result = await picture_search(device, {"target": {"type": "human"},
                            "path": human["image"]["filePath"]}, [args.channel],
                            end - timedelta(minutes=args.minutes), end)
                        print(f"Person search completed. Matches: {result.get('totalMatches', 'unknown')}")
                        return 0
                    if args.mode == "face-check":
                        face = next((item for item in events if item.get("targetType") == "face" and item.get("image")), None)
                        if not face:
                            print("No indexed face image found in the requested interval.")
                            return 1
                        result = await picture_search(device, {
                            "target": {"type": "face"}, "path": face["image"]["filePath"],
                        }, [args.channel], end - timedelta(minutes=args.minutes), end)
                        print(f"Face search completed. Matches: {result.get('totalMatches', 'unknown')}")
                        return 0
                    event = next((item for item in events if item.get("targetType") and item.get("image")), None)
                    if not event:
                        print("No indexed person, vehicle or face image found in the requested interval.")
                        return 1
                    if args.mode == "image-check":
                        try:
                            image = await recorder_picture(device, event["image"]["filePath"])
                            print(f"Indexed JPEG retrieved. Size: {len(image)} bytes.")
                            return 0
                        except (httpx.HTTPError, ValueError) as error:
                            print(f"Indexed JPEG unavailable: {type(error).__name__}.")
                            return 1
                    if args.mode == "model-check":
                        path = event["image"]["filePath"]
                        image = await recorder_picture(device, path)
                        rect = {"x": 0, "y": 0, "width": 1, "height": 1}
                        variants = [
                            ("multipart", {"files": {
                                "humanModel": (None, json.dumps({"Rect": rect}), "text/json"),
                                "human": ("picture.jpg", image, "application/octet-stream"),
                            }}),
                            ("url", {"json": {"URL": device.host.rstrip("/") + path, "Rect": rect}}),
                        ]
                        for label, kwargs in variants:
                            response = await client.post(device.get_isapi_url("Intelligent/humanModel?format=json"),
                                auth=device._auth_method, follow_redirects=False, **kwargs)
                            try:
                                data = response.json()
                            except ValueError:
                                print(f"{label}: HTTP {response.status_code}, non-JSON response")
                                continue
                            code = str(data.get("subStatusCode", ""))
                            code = code if re.fullmatch(r"[A-Za-z0-9_-]{0,64}", code) else "redacted"
                            message = str(data.get("errorMsg", ""))
                            message = message if re.fullmatch(r"[A-Za-z0-9 _.,:()-]{0,80}", message) else "redacted"
                            print(f"{label}: HTTP {response.status_code}, status {data.get('statusCode')}, "
                                  f"code {code}, error {data.get('errorCode')}, message {message}, "
                                  f"model available: {bool(data.get('modelData'))}")
                            if data.get("modelData"):
                                return 0
                        return 1
                    result = await picture_search(device, {
                        "target": {"type": event["targetType"]},
                        "path": event["image"]["filePath"],
                    }, [args.channel], end - timedelta(minutes=args.minutes), end)
                else:
                    result = await text_search(device, payload)
            print(f"Search completed. Matches: {result.get('totalMatches', 'unknown')}")
        except TimeoutError:
            print("Search timed out. Check the recorder's search status.")
            return 1
        except DeviceSearchError as error:
            print(f"Search failed: {error}")
            return 1
        except httpx.HTTPError:
            print("Recorder connection failed.")
            return 1
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, help="Recorder origin, including http:// or https://")
    parser.add_argument("--username", required=True)
    parser.add_argument("--channel", type=int, required=True)
    parser.add_argument("--mode", choices=("text", "picture", "image-check", "model-check", "face-check", "human-check", "status",
                                           "human-capabilities"), default="text")
    parser.add_argument("--minutes", type=int, default=60)
    parser.add_argument("--timeout", type=int, default=90)
    args = parser.parse_args()
    if args.channel < 1 or not 1 <= args.minutes <= 1440 or not 1 <= args.timeout <= 300:
        parser.error("Invalid channel, duration or timeout")
    origin = urlsplit(args.host)
    if (origin.scheme not in ("http", "https") or not origin.hostname or origin.username
            or origin.password or origin.path not in ("", "/") or origin.query or origin.fragment):
        parser.error("Host must be an HTTP or HTTPS origin")
    password = os.environ.get("HIK_PROBE_PASSWORD") or getpass("Recorder password: ")
    raise SystemExit(asyncio.run(probe(args, password)))


if __name__ == "__main__":
    main()
