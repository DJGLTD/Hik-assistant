"""Component providing support for Hikvision IP cameras."""

from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.components.http.auth import async_sign_path
from homeassistant.components.http.const import KEY_HASS_USER
from homeassistant.components.websocket_api import current_connection
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.http import current_request
from homeassistant.util import slugify

from . import HikvisionConfigEntry
from .const import DOMAIN
from .hikvision_device import HikvisionDevice
from .isapi import AnalogCamera, CameraStreamInfo, IPCamera

_LOGGER = logging.getLogger(__name__)


def native_live_user(hass, device, channel):
    """Resolve an authenticated request with permission for this camera."""
    from .explorer import permitted

    request = current_request.get()
    user = request.get(KEY_HASS_USER) if request is not None else None
    explorer = hass.data.get(f"{DOMAIN}_explorer")
    entry = device.entry
    if (not user or not explorer or not entry or not permitted(
            explorer.data["policy"], user, channel, "live", request.remote, entry.entry_id)):
        return None
    return user


class NativeHlsStream:
    """Expose a user-bound HLS session to Home Assistant's camera player."""

    def __init__(self, hass, explorer, token, refresh_token_id):
        self.hass = hass
        self.explorer = explorer
        self.token = token
        self.refresh_token_id = refresh_token_id

    def add_provider(self, fmt):
        if fmt != "hls":
            raise ValueError("Only HLS is supported")

    async def start(self):
        """The explorer has already started the stream worker."""

    def endpoint_url(self, fmt):
        self.add_provider(fmt)
        return async_sign_path(
            self.hass, self.explorer.stream_url(self.token), timedelta(hours=12),
            refresh_token_id=self.refresh_token_id,
        )


async def async_setup_entry(
    hass: HomeAssistant, entry: HikvisionConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up a Hikvision IP Camera."""

    device = entry.runtime_data

    entities = []
    for camera in device.cameras:
        for stream in camera.streams:
            entities.append(HikvisionCamera(device, camera, stream))

    async_add_entities(entities)


class HikvisionCamera(Camera):
    """An implementation of a Hikvision IP camera."""

    _attr_supported_features: CameraEntityFeature = CameraEntityFeature.STREAM

    def __init__(
        self,
        device: HikvisionDevice,
        camera: AnalogCamera | IPCamera,
        stream_info: CameraStreamInfo,
    ) -> None:
        """Initialize Hikvision camera stream."""
        Camera.__init__(self)

        self._attr_device_info = device.hass_device_info(camera.id)
        self._attr_unique_id = slugify(f"{device.device_info.serial_no.lower()}_{stream_info.id}")
        if stream_info.type_id > 1:
            self._attr_has_entity_name = True
            self._attr_translation_key = f"stream{stream_info.type_id}"
            self._attr_entity_registry_enabled_default = False
        else:
            # for the main stream use just its name
            self._attr_name = camera.name
        self.entity_id = f"camera.{self.unique_id}"
        self.device = device
        self.stream_info = stream_info
        self.channel_id = camera.id

    async def stream_source(self) -> str | None:
        """Keep native stream tokens from bypassing per-user permissions."""
        return None

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(
            self.hass, f"{DOMAIN}_access_policy_changed", self.async_access_policy_changed))

    async def async_access_policy_changed(self):
        """Invalidate any legacy native stream URLs after a policy change."""
        if self.stream:
            stream = self.stream
            self.stream = None
            stream.access_token = None
            await stream.stop()

    async def async_create_stream(self):
        """Create a native player session with the requesting user's permissions."""
        from .explorer import permitted

        connection = current_connection.get()
        request = current_request.get()
        explorer = self.hass.data.get(f"{DOMAIN}_explorer")
        entry = self.device.entry
        _LOGGER.warning("Native camera stream context channel %s connection=%s request=%s",
                        self.channel_id, bool(connection), bool(request))
        if (not connection or not request or not explorer or not entry
                or not connection.user.is_active or not permitted(
                    explorer.data["policy"], connection.user, self.channel_id,
                    "live", request.remote, entry.entry_id)):
            return None
        _LOGGER.warning("Native camera stream requested for channel %s", self.channel_id)
        source = await self.device.async_stream_source(self.stream_info, self.channel_id)
        codec = str(self.stream_info.codec).lower()
        worker = await explorer.play(source, transcode=codec in (
            "h265", "h.265", "hevc", "h265+", "h.265+"))
        token = explorer.watch(connection.user, entry.entry_id, self.channel_id, "live",
                               worker, "Home Assistant camera player")
        explorer.active[token]["native"] = True
        _LOGGER.warning("Native camera stream session ready for channel %s", self.channel_id)
        return NativeHlsStream(self.hass, explorer, token, connection.refresh_token_id)

    async def async_camera_image(self, width: int | None = None, height: int | None = None) -> bytes | None:
        """Return a still image response from the camera."""
        user = native_live_user(self.hass, self.device, self.channel_id)
        if not user:
            return None
        image = await self.device.get_camera_image(self.stream_info, width, height)
        if image:
            self.hass.data[f"{DOMAIN}_explorer"].audit(
                user, "snapshot", self.device.entry.entry_id, self.channel_id, "Native camera preview")
        return image
