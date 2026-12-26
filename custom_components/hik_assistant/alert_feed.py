"""Read smart detections without taking ownership of alarm destinations."""

import asyncio
import logging
from xml.etree import ElementTree as ET
from xml.parsers.expat import ExpatError

import httpx
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .const import DOMAIN
from .isapi import ISAPIClient
from .notifications import EventNotificationsView, event_timestamp

_LOGGER = logging.getLogger(__name__)
FEED = f"{DOMAIN}_feed"
STATUS = f"{DOMAIN}_feed_status"
START = b"<EventNotificationAlert"
END = b"</EventNotificationAlert>"
LIMIT = 128 * 1024


async def documents(chunks):
    """Extract bounded XML alerts across reads, discarding multipart images."""
    buf = bytearray()
    async for chunk in chunks:
        buf.extend(chunk)
        while True:
            start = buf.find(START)
            if start < 0:
                del buf[:-len(START)]
                break
            del buf[:start]
            end = buf.find(END)
            if end < 0:
                if len(buf) > LIMIT:
                    del buf[:-len(START)]
                break
            if end <= LIMIT:
                yield bytes(buf[:end + len(END)])
            del buf[:end + len(END)]


def detection(device, view, document):
    """Ignore heartbeats, inactive, unknown and unrelated camera notifications."""
    xml = document.decode("utf-8")
    fields = {n.tag.rsplit("}", 1)[-1]: (n.text or "").strip()
              for n in ET.fromstring(xml).iter() if len(n) == 0}
    if fields.get("eventState", "active").lower() != "active":
        return None
    alert = ISAPIClient.parse_event_notification(xml)
    if alert.event_id not in ("linedetection", "fielddetection"):
        return None
    view.update_alert_channel(device, alert)
    if not device.get_camera_by_id(alert.channel_id):
        return None
    stamp = event_timestamp(fields.get("dateTime"))
    data = {"entry_id": device.entry.entry_id, "channel_id": alert.channel_id, "event_id": alert.event_id}
    if stamp:
        data["time"] = stamp.isoformat()
    if alert.region_id:
        data["region_id"] = alert.region_id
    if isinstance(alert.detection_target, str):
        data["detection_target"] = alert.detection_target[:64]
    return data


async def listen(hass, device):
    """Use the existing authenticated client. Stop on access denial or unsupported firmware."""
    view = EventNotificationsView(hass)
    delay = 5
    url = device.get_isapi_url("Event/notification/alertStream")

    def connected(value):
        device.feed_connected = value
        async_dispatcher_send(hass, STATUS + device.entry.entry_id, value)

    while True:
        try:
            async with device._session.stream("GET", url, auth=device._auth_method,
                    follow_redirects=False, timeout=httpx.Timeout(15, read=90)) as response:
                if response.status_code in (401, 403, 404, 405, 501):
                    _LOGGER.warning("Smart alert feed unavailable (HTTP %s)", response.status_code)
                    return
                response.raise_for_status()
                async for doc in documents(response.aiter_bytes()):
                    if not getattr(device, "feed_connected", False):
                        connected(True)
                    delay = 5
                    try:
                        data = detection(device, view, doc)
                    except (ET.ParseError, ExpatError, ValueError, KeyError, TypeError, AttributeError):
                        continue
                    if data:
                        async_dispatcher_send(hass, FEED + device.entry.entry_id, data)
        except (httpx.HTTPError, OSError, TimeoutError) as exc:
            _LOGGER.debug("Smart alert connection interrupted (%s)", type(exc).__name__)
        finally:
            connected(False)
        await asyncio.sleep(delay)
        delay = min(120, 2 * delay)
