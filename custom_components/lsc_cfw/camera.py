"""Optional native RTSP camera and snapshots through HA's stream component."""
from __future__ import annotations

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.const import CONF_HOST

from .const import CONF_RTSP_ENABLED
from .entity import device_info


async def async_setup_entry(hass, entry, async_add_entities):
    """Do not create a direct RTSP camera unless explicitly enabled."""
    if entry.data.get(CONF_RTSP_ENABLED, False):
        async_add_entities([LscRtspCamera(entry.runtime_data)])


class LscRtspCamera(Camera):
    """Use HA's stream integration instead of opening a separate JPEG connection."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_features = CameraEntityFeature.STREAM
    _attr_brand = "LSC Smart Connect"
    _attr_model = "AK3918AV130 (Custom Firmware)"

    def __init__(self, coordinator):
        # Camera initializes access tokens, stream state and WebRTC internals.
        super().__init__()
        self.coordinator = coordinator
        entry = coordinator.entry
        self._attr_unique_id = f"{entry.entry_id}_camera"
        self._attr_device_info = device_info(coordinator)
        self._url = f"rtsp://{entry.data[CONF_HOST]}:554/"
        # UDP is not reliable on the tested firmware.
        self.stream_options["rtsp_transport"] = "tcp"

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success and not self.coordinator.installing

    @property
    def use_stream_for_stills(self) -> bool:
        """Reuse the HA stream for the frontend and camera.snapshot."""
        return True

    async def stream_source(self) -> str:
        """The camera uses unauthenticated RTSP; never send the REST token here."""
        return self._url

    async def async_camera_image(self, width=None, height=None):
        """There is no still-image HTTP endpoint; HA obtains a frame via stream."""
        return None

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.async_add_listener(self.async_write_ha_state))
