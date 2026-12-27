"""Component providing support for Hikvision IP cameras."""

from __future__ import annotations

import asyncio
import logging
import httpx

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import slugify

from . import HikvisionConfigEntry
from .const import CONF_PANEL_ONLY
from .hikvision_device import HikvisionDevice
from .isapi import AnalogCamera, CameraStreamInfo, IPCamera
from .transcode import may_have_audio, needs_h264

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: HikvisionConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up a Hikvision IP Camera."""

    if entry.options.get(CONF_PANEL_ONLY, False):
        return

    device = entry.runtime_data

    entities = []
    for camera in device.cameras:
        for stream in camera.streams:
            entities.append(HikvisionCamera(device, camera, stream))

    from .discovery import listen_for_cameras
    listen_for_cameras(hass, entry, async_add_entities, lambda cameras: (
        HikvisionCamera(device, c, stream) for c in cameras for stream in c.streams
    ), profiles=True)
    async_add_entities(entities)


class HikvisionCamera(Camera):
    """An implementation of a Hikvision IP camera."""

    _attr_supported_features: CameraEntityFeature = CameraEntityFeature.STREAM

    @property
    def available(self) -> bool:
        """Keep working snapshots available when the separate video worker fails."""
        return self._attr_available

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
        self.entity_id = f"camera.hik_assistant_{self.unique_id}"
        self.device = device
        self.stream_info = stream_info
        self.channel_id = camera.id
        self._native_converter = None
        self._source_lock = asyncio.Lock()

    async def stream_source(self) -> str | None:
        """Provide Home Assistant's standard camera stream via the local relay."""
        async with self._source_lock:
            source = await self.device.async_stream_source(self.stream_info, self.channel_id)
            transcode = needs_h264(self.stream_info.codec)
            if not transcode and not may_have_audio(self.stream_info):
                return source
            if self._native_converter is None:
                from homeassistant.setup import async_setup_component
                from .transcode import TranscodeRelay

                if not await async_setup_component(self.hass, "ffmpeg", {}):
                    return None
                from homeassistant.components.ffmpeg import get_ffmpeg_manager

                converter = TranscodeRelay(
                    get_ffmpeg_manager(self.hass).binary,
                    source,
                    copy_video=not transcode,
                )
                url = await converter.start()
                self._native_converter = (converter, url)
            return self._native_converter[1]

    async def async_will_remove_from_hass(self):
        """Close the browser conversion relay when the entity is removed."""
        await super().async_will_remove_from_hass()
        if self._native_converter:
            await self._native_converter[0].close()
            self._native_converter = None

    async def async_camera_image(self, width: int | None = None, height: int | None = None) -> bytes | None:
        """Return a still image response from the camera."""
        try:
            image = await self.device.get_camera_image(self.stream_info, width, height)
            if image and image.startswith(b"\xff\xd8\xff"):
                return image
        except (OSError, TimeoutError, httpx.HTTPError):
            _LOGGER.debug("Snapshot request failed for %s", self.entity_id)

        # Some devices return an ISAPI error document instead of an image.
        # Try the alternate picture endpoint before falling back to a video frame.
        if not self.stream_info.use_alternate_picture_url:
            self.stream_info.use_alternate_picture_url = True
            try:
                image = await self.device.get_camera_image(self.stream_info, width, height)
                if image and image.startswith(b"\xff\xd8\xff"):
                    return image
            except (OSError, TimeoutError, httpx.HTTPError):
                _LOGGER.debug("Alternate snapshot request failed for %s", self.entity_id)
        return await self.device.live_frames.frame(self.stream_info, self.channel_id, width)
