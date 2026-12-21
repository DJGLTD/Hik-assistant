"""Component providing support for Hikvision IP cameras."""

from __future__ import annotations

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.components.http.const import KEY_HASS_USER
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.http import current_request
from homeassistant.util import slugify

from . import HikvisionConfigEntry
from .const import DOMAIN
from .hikvision_device import HikvisionDevice
from .isapi import AnalogCamera, CameraStreamInfo, IPCamera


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
    _attr_entity_registry_visible_default = False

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
        return None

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
