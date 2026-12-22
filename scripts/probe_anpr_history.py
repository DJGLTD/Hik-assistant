"""Validate ANPR history against a recorder without displaying plates or images."""

import argparse
import asyncio
from datetime import UTC, datetime, timedelta
from getpass import getpass
import os
import re
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

import httpx

from custom_components.hik_assistant.explorer import plate_history, recorder_picture
from custom_components.hik_assistant.explorer import NAMESPACE, xml_items


async def probe(args, password):
    """Exercise the same paged history and image paths used by the panel."""
    async def report_schema(response):
        if not args.schema or not response.request.url.path.endswith("/eventRecordSearch"):
            return
        await response.aread()
        try:
            data = response.json().get("EventSearchResult", {})
            targets = data.get("Targets") or []
            if isinstance(targets, dict):
                targets = [targets]
            keys = lambda obj: sorted(key for key in obj if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,60}", key))
            print(f"Index fields: {keys(data)}; total: {data.get('totalMatches', 'unknown')}; "
                  f"targets: {len(targets)}; first target fields: {keys(targets[0]) if targets else []}")
            if targets:
                for field in ("vehicleMatchResult", "metadataMatches"):
                    value = targets[0].get(field)
                    print(f"{field}: {keys(value) if isinstance(value, dict) else type(value).__name__}")
                print(f"Channel field types: {type(targets[0].get('channel')).__name__}; "
                      f"trigger: {type(targets[0].get('triggerChannel')).__name__}")
                event_types = sorted({str(t.get('eventType', '')) for t in targets
                                      if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,60}", str(t.get('eventType', '')))})
                print(f"Event types: {event_types}")
                print(f"Returned channels: {sorted({t['channel'] for t in targets if type(t.get('channel')) is int})}; "
                      f"trigger channels: {sorted({t['triggerChannel'] for t in targets if type(t.get('triggerChannel')) is int})}; "
                      f"nonempty plates: {sum(bool(t.get('vehicleMatchResult', {}).get('plateNo')) for t in targets)}")
        except (ValueError, AttributeError, TypeError):
            print("Index schema unavailable")

    async with httpx.AsyncClient(timeout=90, follow_redirects=False,
                                 event_hooks={"response": [report_schema]}) as client:
        class Recorder:
            _session = client
            _auth_method = httpx.DigestAuth(args.username, password)
            host = args.host.rstrip("/")

            def get_isapi_url(self, path):
                return f"{args.host.rstrip('/')}/ISAPI/{path}"

            async def request(self, method, path, **kwargs):
                response = await client.request(method, self.get_isapi_url(path),
                                                auth=self._auth_method, content=kwargs.get("data"))
                response.raise_for_status()
                return response.text

        device = Recorder()
        if args.discover:
            response = await client.get(device.get_isapi_url("ContentMgmt/InputProxy/channels"),
                                        auth=device._auth_method)
            response.raise_for_status()
            root = ET.fromstring(response.content)
            channels = []
            for item in root.iter():
                if item.tag.rsplit("}", 1)[-1] == "InputProxyChannel":
                    channel = next((child.text for child in item
                                    if child.tag.rsplit("}", 1)[-1] == "id"), None)
                    if channel and channel.isdigit() and int(channel) > 0:
                        channels.append(int(channel))
            channels = sorted(set(channels))
            print(f"Advertised channels: {len(channels)}")
        else:
            channels = [args.channel]
        end = datetime.now(UTC)
        start = end - timedelta(minutes=args.minutes)
        failures = 0
        for channel in channels:
            try:
                async with asyncio.timeout(30):
                    if args.channel_history:
                        root = ET.Element("AfterTime", version="2.0", xmlns=NAMESPACE)
                        ET.SubElement(root, "picTime").text = start.isoformat().replace("+00:00", "Z")
                        raw = await device.request("POST", f"Traffic/channels/{channel}/vehicleDetect/plates",
                                                   data=ET.tostring(root, encoding="unicode"))
                        rows = xml_items(raw, "Plate")
                        fields = sorted(rows[0]) if rows else []
                        print(f"Channel {channel}: {len(rows)} channel-history records; fields: {fields}")
                        continue
                    rows, cursor, warning = await plate_history(device, channel, start, end, {"offset": 0})
                    print(f"Channel {channel}: {len(rows)} plates; next page: {bool(cursor)}; notice: {bool(warning)}")
                    if warning:
                        print(warning)
                    image = next((row.get("image", {}).get("filePath") for row in rows
                                  if row.get("image", {}).get("filePath")), None)
                    if image:
                        content = await recorder_picture(device, image)
                        print(f"First referenced image retrieved: {len(content)} bytes")
                    if cursor:
                        more, following, _ = await plate_history(device, channel, start, end, cursor)
                        print(f"Second page: {len(more)} plates; next page: {bool(following)}")
            except Exception as error:
                failures += 1
                print(f"Channel {channel}: validation failed: {type(error).__name__}")
        if failures or not channels:
            return 1
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--username", required=True)
    parser.add_argument("--channel", type=int, required=True)
    parser.add_argument("--discover", action="store_true", help="Check advertised recorder channels")
    parser.add_argument("--schema", action="store_true", help="Report field names and counts only")
    parser.add_argument("--channel-history", action="store_true", help="Check the channel plate-history endpoint")
    parser.add_argument("--minutes", type=int, default=1440)
    args = parser.parse_args()
    origin = urlsplit(args.host)
    if (origin.scheme not in ("http", "https") or not origin.hostname or origin.username
            or origin.password or origin.path not in ("", "/") or origin.query or origin.fragment
            or args.channel < 1 or not 1 <= args.minutes <= 10080):
        parser.error("Invalid origin, channel or duration")
    password = os.environ.get("HIK_PROBE_PASSWORD") or getpass("Recorder password: ")
    return asyncio.run(probe(args, password))


if __name__ == "__main__":
    raise SystemExit(main())
