"ISAPI client for Home Assistant integration."

import asyncio
import logging
import re
from typing import Any
from urllib.parse import urlsplit

import httpx

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME, CONF_VERIFY_SSL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.httpx_client import get_async_client
from homeassistant.util import slugify

from .const import (
    ALARM_SERVER_PATH,
    CONF_ALARM_SERVER_HOST,
    CONF_SET_ALARM_SERVER,
    DOMAIN,
    EVENTS,
    EVENTS_COORDINATOR,
    RTSP_PORT_FORCED,
    SECONDARY_COORDINATOR,
)
from .coordinator import EventsCoordinator, SecondaryCoordinator
from .isapi import (
    EventInfo,
    IPCamera,
    ISAPIClient,
    ISAPIForbiddenError,
    ISAPIUnauthorizedError,
)
from .isapi.const import EVENT_IO

_LOGGER = logging.getLogger(__name__)


def alarm_server_matches(server, base_url):
    """Check that the recorder still points at this integration's endpoint."""
    if not server or server.url != ALARM_SERVER_PATH:
        return False
    address = urlsplit(base_url)
    host = server.host_name or server.ip_address
    port = address.port or (443 if address.scheme == "https" else 80)
    return (bool(host and address.hostname) and host.casefold() == address.hostname.casefold()
            and server.port_no == port and str(server.protocol_type).lower() == address.scheme.lower())


def alarm_server_available(server, base_url):
    """Avoid replacing another integration's or application's alarm destination."""
    if not server:
        return False
    if alarm_server_matches(server, base_url):
        return True
    return (not server.host_name and server.ip_address in (None, "", "0.0.0.0", "::")
            and server.url in (None, "", "/"))


def verification_code_for_channel(options, channel):
    """Use the channel override when present, including an explicit clear stream."""
    overrides = options.get("camera_verification_codes", {})
    return overrides.get(str(channel), options.get("verification_code")) or None


def recording_channel(uri):
    """Identify the channel from a Hikvision recording track URI."""
    if not isinstance(uri, str):
        return None
    try:
        path = urlsplit(uri).path
    except (TypeError, ValueError):
        return None
    match = re.match(r"^/streaming/tracks/(\d+)(?:/|$)", path, re.IGNORECASE)
    return int(match.group(1)) // 100 if match else None


class HikvisionDevice(ISAPIClient):
    """Hikvision device for Home Assistant integration."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        """Initialize device."""

        config = entry.data if entry else data
        self.entry = entry
        self.applied_options = dict(entry.options) if entry else {}
        self.hass = hass
        self.auth_token_expired = False
        self.control_alarm_server_host = config[CONF_SET_ALARM_SERVER]
        self.alarm_server_owned = False
        self.alarm_server_host = config[CONF_ALARM_SERVER_HOST]

        # init ISAPI client
        host = config[CONF_HOST]
        username = config[CONF_USERNAME]
        password = config[CONF_PASSWORD]
        verify_ssl = config.get(CONF_VERIFY_SSL, True)
        rtsp_port_forced = config.get(RTSP_PORT_FORCED, None)
        session = get_async_client(hass, verify_ssl)
        super().__init__(host, username, password, verify_ssl, rtsp_port_forced, session)

        self.events_info: list[EventInfo] = []
        self.live_relays = {}
        self.registry_device_id = None

    async def async_stream_source(self, stream, channel=None):
        """Use the standard RTSP source for clear streams and a relay for encrypted video."""
        code = verification_code_for_channel(self.entry.options if self.entry else {}, channel)
        if not code:
            from urllib.parse import urlsplit, urlunsplit

            source = self.get_stream_source(stream)
            if self.rtsp_port_forced:
                parsed = urlsplit(source)
                host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
                credentials = parsed.netloc.rsplit("@", 1)[0]
                source = urlunsplit(parsed._replace(netloc=f"{credentials}@{host}:{self.rtsp_port_forced}"))
            return source
        from .live_relay import LiveRelay

        if code and stream.codec.lower() not in (
            "h264", "h.264", "avc", "h264+", "h.264+", "h265", "h.265", "hevc", "h265+", "h.265+"
        ):
            raise ValueError("Encrypted streaming requires H.264 or H.265")
        relay = self.live_relays.get(stream.id)
        if relay is None:
            failed = ready = None
            if self.entry:
                issue_id = f"stream_{self.entry.entry_id}_{stream.id}"
                camera = self.get_camera_by_id(channel) if channel is not None else None
                name = camera.name if camera else str(stream.id)

                def failed():
                    ir.async_create_issue(
                        self.hass, DOMAIN, issue_id, is_fixable=False, severity=ir.IssueSeverity.WARNING,
                        translation_key="stream_configuration", translation_placeholders={"camera": name},
                    )

                def ready():
                    ir.async_delete_issue(self.hass, DOMAIN, issue_id)

                self.entry.async_on_unload(ready)
            relay = self.live_relays[stream.id] = LiveRelay(
                self.device_info.ip_address, self.rtsp_port_forced or self.protocols.rtsp_port,
                str(stream.id), self.username, self.password, code, on_failure=failed, on_ready=ready,
            )
        return await relay.start()

    async def async_playback_source(self, uri, channel=None):
        """Start a temporary relay for a single recording session."""
        from urllib.parse import urlsplit
        from .live_relay import LiveRelay

        parsed = urlsplit(uri)
        path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        if not parsed.path.lower().startswith("/streaming/tracks/"):
            raise ValueError("Unsupported recording path")
        if channel is not None and recording_channel(uri) != int(channel):
            raise ValueError("Recording channel mismatch")
        code = verification_code_for_channel(self.entry.options if self.entry else {}, channel)
        relay = LiveRelay(self.device_info.ip_address, self.rtsp_port_forced or self.protocols.rtsp_port,
                          "", self.username, self.password, code, resource_path=path)
        return await relay.start(), relay

    async def async_close_relays(self):
        """Close local stream listeners on unload."""
        await asyncio.gather(*(relay.close() for relay in self.live_relays.values()))
        self.live_relays.clear()

    async def init_coordinators(self):
        """Initialize coordinators."""

        # init events supported by integration
        self.events_info = self.get_device_event_capabilities()
        for camera in self.cameras:
            camera.events_info = self.get_device_event_capabilities(camera.id)

        # create coordinators
        self.coordinators = {}
        self.coordinators[EVENTS_COORDINATOR] = EventsCoordinator(self.hass, self)
        if (
            self.capabilities.support_holiday_mode
            or self.capabilities.support_alarm_server
            or self.capabilities.storage
        ):
            self.coordinators[SECONDARY_COORDINATOR] = SecondaryCoordinator(self.hass, self)

        if self.control_alarm_server_host and self.capabilities.support_alarm_server:
            current = await self.get_alarm_server()
            issue_id = f"alarm_server_conflict_{self.entry.entry_id}"
            if alarm_server_available(current, self.alarm_server_host):
                await self.set_alarm_server(self.alarm_server_host, ALARM_SERVER_PATH)
                self.alarm_server_owned = True
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            else:
                _LOGGER.warning("Alarm destination for %s is already in use; leaving it unchanged", self.host)
                ir.async_create_issue(
                    self.hass, DOMAIN, issue_id, is_fixable=False, severity=ir.IssueSeverity.WARNING,
                    translation_key="alarm_server_conflict",
                    translation_placeholders={"recorder": self.host},
                )
        elif self.entry:
            ir.async_delete_issue(self.hass, DOMAIN, f"alarm_server_conflict_{self.entry.entry_id}")

        # first data fetch
        for coordinator in self.coordinators.values():
            await coordinator.async_config_entry_first_refresh()

    def hass_device_info(self, camera_id: int = 0) -> DeviceInfo:
        """Return Home Assistant entity device information."""
        if camera_id == 0:
            return DeviceInfo(
                manufacturer=self.device_info.manufacturer,
                identifiers={(DOMAIN, self.device_info.serial_no)},
                model=self.device_info.model,
                name=self.device_info.name,
                sw_version=self.device_info.firmware,
            )
        else:
            camera_info = self.get_camera_by_id(camera_id)
            is_ip_camera = isinstance(camera_info, IPCamera)

            parent = {}
            if self.device_info.is_nvr:
                if "via_device_id" in getattr(DeviceInfo, "__annotations__", {}):
                    if self.registry_device_id:
                        parent["via_device_id"] = self.registry_device_id
                else:
                    parent["via_device"] = (DOMAIN, self.device_info.serial_no)
            return DeviceInfo(
                manufacturer=self.device_info.manufacturer,
                identifiers={(DOMAIN, camera_info.serial_no)},
                model=camera_info.model,
                name=camera_info.name,
                sw_version=camera_info.firmware if is_ip_camera else "Unknown",
                **parent,
            )

    def get_device_event_capabilities(
        self,
        camera_id: int | None = None,
    ) -> list[EventInfo]:
        """Get events info handled by integration (camera id:  NVR = None, camera > 0)."""
        events = []

        if camera_id is None:  # NVR
            integration_supported_events = [
                s for s in self.supported_events if (s.id in EVENTS and EVENTS[s.id].get("type") == EVENT_IO)
            ]
        else:  # Camera
            integration_supported_events = [
                s for s in self.supported_events if (s.channel_id == int(camera_id) and s.id in EVENTS)
            ]

        for event in integration_supported_events:
            # Build unique_id
            device_id_param = f"_{camera_id}" if camera_id else ""
            io_port_id_param = f"_{event.io_port_id}" if event.io_port_id != 0 else ""
            unique_id = f"{slugify(self.device_info.serial_no.lower())}{device_id_param}{io_port_id_param}_{event.id}"

            if EVENTS.get(event.id):
                event.unique_id = unique_id
                event.disabled = "center" not in event.notifications  # Disable if not set Notify Surveillance Center
                events.append(event)
        return events

    def handle_exception(self, ex: Exception, details: str = ""):
        """Handle common exceptions."""

        error = "Unexpected exception"

        if isinstance(ex, ISAPIUnauthorizedError):
            if not self.auth_token_expired:
                # after device reboot, authorization token may have expired
                self.auth_token_expired = True
                self._auth_method = None
                self._session = get_async_client(self.hass, self.verify_ssl)
                _LOGGER.warning("Unauthorized access to %s, started checking if token expired", self.host)
                return
            self.auth_token_expired = False
            self.entry.async_start_reauth(self.hass)
            error = "Unauthorized access"
        elif isinstance(ex, ISAPIForbiddenError):
            error = "Forbidden access"
        elif isinstance(ex, (httpx.TimeoutException, httpx.ConnectTimeout)):
            error = "Timeout"
        elif isinstance(ex, (httpx.ConnectError, httpx.NetworkError)):
            error = "Connection error"

        _LOGGER.warning("%s | %s | %s | %s", error, self.host, details, ex)
