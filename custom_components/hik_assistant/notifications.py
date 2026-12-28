"""Events listener."""

from __future__ import annotations

from http import HTTPStatus
import ipaddress
import logging
import socket
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import urlparse
from xml.etree import ElementTree as ET

from aiohttp import web
from requests_toolbelt.multipart import MultipartDecoder

from homeassistant.components.http import HomeAssistantView
from homeassistant.const import CONTENT_TYPE_TEXT_PLAIN, STATE_ON, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_registry import async_get
from homeassistant.util import slugify
from homeassistant.util import dt as dt_util

from .const import ALARM_SERVER_PATH, DOMAIN, HIKVISION_EVENT
from .hikvision_device import HikvisionDevice
from .isapi import AlertInfo, IPCamera, ISAPIClient
from .isapi.const import EVENT_IO

_LOGGER = logging.getLogger(__name__)

CONTENT_TYPE = "Content-Type"
CONTENT_TYPE_XML = (
    "application/xml",
    'application/xml; charset="UTF-8"',
    "text/xml",
)
CONTENT_TYPE_TEXT_HTML = "text/html"
CONTENT_TYPE_IMAGE = "image/jpeg"


def event_timestamp(value, *, zone=None):
    """Resolve device timestamps using the HA timezone when the offset is absent."""
    if not isinstance(value, str) or not value or len(value) > 64:
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            zone = zone or dt_util.DEFAULT_TIME_ZONE
            candidates = set()
            for fold in (0, 1):
                local = stamp.replace(tzinfo=zone, fold=fold)
                utc = local.astimezone(UTC)
                if utc.astimezone(zone).replace(tzinfo=None) == stamp:
                    candidates.add(utc)
            # A clock change can make local times ambiguous or nonexistent.
            if len(candidates) != 1:
                return None
            return candidates.pop()
        return stamp.astimezone(UTC)
    except (ValueError, OverflowError):
        return None


class EventNotificationsView(HomeAssistantView):
    """Event notifications listener."""

    def __init__(self, hass: HomeAssistant):
        """Initialize."""
        self.requires_auth = False
        self.url = ALARM_SERVER_PATH
        self.name = DOMAIN
        self.hass = hass

    async def post(self, request: web.Request):
        """Accept the POST request from NVR or IP Camera."""

        try:
            _LOGGER.debug("--- Incoming event notification ---")
            xml, image = await self.parse_event_request(request, with_image=True)
            if await self.process_plate_event(xml, request.remote, image):
                return web.Response(status=HTTPStatus.OK, content_type=CONTENT_TYPE_TEXT_PLAIN)
            fields = {node.tag.rsplit("}", 1)[-1]: (node.text or "").strip()
                      for node in ET.fromstring(xml).iter() if len(node) == 0}
            if fields.get("eventState", "active").lower() == "inactive":
                return web.Response(status=HTTPStatus.OK, content_type=CONTENT_TYPE_TEXT_PLAIN)
            event_time = event_timestamp(fields.get("dateTime"))
            alert = ISAPIClient.parse_event_notification(xml)
            device = await self.get_isapi_device(request.remote, alert)
            if not await self.source_matches(device, request.remote):
                _LOGGER.warning("Ignoring CCTV event from an unexpected address")
                return web.Response(status=HTTPStatus.FORBIDDEN)
            self.update_alert_channel(device, alert)
            self.trigger_sensor(device, alert, image, event_time.isoformat() if event_time else None)
        except Exception as ex:  # pylint: disable=broad-except
            _LOGGER.warning("Cannot process incoming event %s", ex)

        response = web.Response(status=HTTPStatus.OK, content_type=CONTENT_TYPE_TEXT_PLAIN)
        return response

    async def source_matches(self, device, remote):
        """Only accept alerts from the configured recorder address."""
        host = device.device_info.ip_address
        if host == remote:
            return True
        try:
            return ipaddress.ip_address(host) == ipaddress.ip_address(remote)
        except ValueError:
            pass
        try:
            return await self.hass.async_add_executor_job(self.get_ip, host) == remote
        except (OSError, ValueError):
            return False

    async def process_plate_event(self, xml, remote, image=None):
        """Capture ANPR alerts even when no binary sensor is enabled."""
        root = ET.fromstring(xml)
        fields = {n.tag.rsplit("}", 1)[-1]: (n.text or "").strip()
                  for n in root.iter() if len(n) == 0}
        if fields.get("eventType", "").lower() != "anpr":
            return False
        plate = fields.get("licensePlate") or fields.get("plateNo")
        channel = fields.get("channelID") or fields.get("dynChannelID")
        if not plate or not channel or not channel.isdigit():
            return True
        device = await self.get_isapi_device(remote, SimpleNamespace(mac=fields.get("macAddress", "")))
        if not await self.source_matches(device, remote):
            _LOGGER.warning("Ignoring ANPR event from an unexpected address")
            return True
        camera = device.get_camera_by_id(int(channel))
        if not camera:
            return True
        if fields.get("eventState", "active").lower() == "inactive":
            return True
        moment = event_timestamp(fields.get("dateTime"))
        message = {"entry_id": device.entry.entry_id, "channel_id": camera.id,
                   "camera_name": camera.name, "event_id": "anpr",
                   "plate": plate[:32], "time": (moment or datetime.now(UTC)).isoformat()}
        if not moment:
            message["time_source"] = "received"
        if image:
            explorer = self.hass.data.get(f"{DOMAIN}_explorer")
            if explorer:
                message["snapshot"] = explorer.snapshot(image, device.entry.entry_id, camera.id,
                                                        moment.isoformat() if moment else None)
        explorer = self.hass.data.get(f"{DOMAIN}_explorer")
        if explorer:
            explorer.record_plate(message)
        # Public events are visible outside the explorer's permission checks.
        self.hass.bus.async_fire(f"{DOMAIN}_plate_detected", {
            "entry_id": device.entry.entry_id, "channel_id": camera.id,
        })
        self.hass.bus.async_fire(HIKVISION_EVENT, {
            key: value for key, value in message.items() if key != "plate" and (key != "time" or moment)
        })
        return True

    async def get_isapi_device(self, device_ip, alert: AlertInfo) -> HikvisionDevice:
        """Get integration instance for device sending alert."""
        integration_entries = self.hass.config_entries.async_entries(DOMAIN)
        instance_identifiers = []
        entry = None
        if len(integration_entries) == 1:
            entry = integration_entries[0]
        else:
            # Search device by mac_address
            for item in integration_entries:
                if item.disabled_by:
                    continue

                item_mac_address = item.runtime_data.device_info.mac_address
                instance_identifiers.append(item_mac_address)

                if alert.mac and item_mac_address and item_mac_address.casefold() == alert.mac.casefold():
                    entry = item
                    break

            # Search device by ip_address
            if not entry:
                for item in integration_entries:
                    if item.disabled_by:
                        continue

                    url = item.runtime_data.host
                    instance_identifiers.append(url)

                    try:
                        address = await self.hass.async_add_executor_job(self.get_ip, urlparse(url).hostname)
                    except (OSError, ValueError):
                        continue
                    if address == device_ip:
                        entry = item
                        break

        if not entry:
            raise ValueError(f"Cannot find ISAPI instance for device {device_ip} in {instance_identifiers}")

        return entry.runtime_data

    def get_ip(self, ip_string: str) -> str:
        """Return an IP if either hostname or IP is provided."""

        try:
            ipaddress.ip_address(ip_string)
            return ip_string
        except ValueError:
            resolved_hostname = socket.gethostbyname(ip_string)
            _LOGGER.debug("Resolve host %s resolves to IP %s", ip_string, resolved_hostname)

            return resolved_hostname

    async def parse_event_request(self, request: web.Request, with_image=False):
        """Extract XML content from multipart request or from simple request."""

        data = await request.read()

        content_type_header = request.headers.get(CONTENT_TYPE).strip()

        xml = None
        image = None
        if content_type_header in CONTENT_TYPE_XML:
            xml = data.decode("utf-8")
        else:
            # "multipart/form-data; boundary=boundary"
            decoder = MultipartDecoder(data, content_type_header)
            for part in decoder.parts:
                headers = {}
                for key, value in part.headers.items():
                    assert isinstance(key, bytes)
                    headers[key.decode("ascii")] = value.decode("ascii")
                _LOGGER.debug("part headers: %s", headers)
                if headers.get(CONTENT_TYPE) in CONTENT_TYPE_XML:
                    xml = part.text
                if headers.get(CONTENT_TYPE) == CONTENT_TYPE_IMAGE:
                    if len(part.content) <= 8 * 1024 * 1024:
                        image = part.content
                    _LOGGER.debug("image found")
                    # Use camera.snapshot service instead
                    # from datetime import datetime
                    # import aiofiles
                    # now = datetime.now()
                    # filename = f"/media/{DOMAIN}/snapshots/{now.strftime('%Y-%m-%d_%H-%M-%S_%f')}.jpg"
                    # async with aiofiles.open(filename, "wb") as image_file:
                    #     await image_file.write(part.content)
                    #     await image_file.flush()

        if not xml:
            raise ValueError(f"Unexpected event Content-Type {content_type_header}")
        return (xml, image) if with_image else xml

    def update_alert_channel(self, device: HikvisionDevice, alert: AlertInfo) -> None:
        """Fix channel id for NVR/DVR alert."""

        if alert.channel_id > 32:
            # channel id above 32 is an IP camera
            # On DVRs that support analog cameras 33 may not be
            # camera 1 but camera 5 for example
            try:
                alert.channel_id = [
                    camera.id
                    for camera in device.cameras
                    if isinstance(camera, IPCamera) and camera.input_port == alert.channel_id - 32
                ][0]
            except IndexError:
                alert.channel_id = alert.channel_id - 32

    def trigger_sensor(self, device: HikvisionDevice, alert: AlertInfo, image=None, event_time=None) -> None:
        """Update an enabled sensor and forward the event independently."""


        serial_no = device.device_info.serial_no.lower()

        device_id_param = f"_{alert.channel_id}" if alert.channel_id != 0 and alert.event_id != EVENT_IO else ""
        io_port_id_param = f"_{alert.io_port_id}" if alert.io_port_id != 0 else ""
        unique_id = f"binary_sensor.{slugify(serial_no)}{device_id_param}{io_port_id_param}_{alert.event_id}"

        _LOGGER.debug("UNIQUE_ID: %s", unique_id)

        entity_registry = async_get(self.hass)
        entity_id = entity_registry.async_get_entity_id(Platform.BINARY_SENSOR, DOMAIN, unique_id)
        if entity_id:
            entity = self.hass.states.get(entity_id)
            if entity:
                self.hass.states.async_set(entity_id, STATE_ON, entity.attributes)
        if device.get_camera_by_id(alert.channel_id) or alert.io_port_id:
            self.fire_hass_event(device, alert, image, event_time)

    def fire_hass_event(self, device: HikvisionDevice, alert: AlertInfo, image=None, event_time=None):
        """Fire HASS event."""
        camera_name = ""
        if camera := device.get_camera_by_id(alert.channel_id):
            camera_name = camera.name

        message = {
            "entry_id": device.entry.entry_id,
            "channel_id": alert.channel_id,
            "io_port_id": alert.io_port_id,
            "camera_name": camera_name,
            "event_id": alert.event_id,
        }
        if event_time:
            message["time"] = event_time
        if image:
            explorer = self.hass.data.get(f"{DOMAIN}_explorer")
            if explorer:
                message["snapshot"] = explorer.snapshot(image, device.entry.entry_id, alert.channel_id, event_time)
        if alert.detection_target:
            message["detection_target"] = alert.detection_target
        if alert.region_id or alert.detection_target:
            message["region_id"] = alert.region_id

        self.hass.bus.fire(
            HIKVISION_EVENT,
            message,
        )
