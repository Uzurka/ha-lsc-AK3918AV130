"""Native firmware update entity."""
from homeassistant.components.update import UpdateDeviceClass, UpdateEntity, UpdateEntityFeature
from homeassistant.exceptions import HomeAssistantError

from .api import version_key
from .entity import LscEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([FirmwareUpdate(entry.runtime_data)])


class FirmwareUpdate(LscEntity, UpdateEntity):
    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_translation_key = "firmware"

    def __init__(self, coordinator):
        super().__init__(coordinator, "firmware")

    @property
    def available(self) -> bool:
        # Keep the update dialog visible during the reboot.
        return self.coordinator.installing or self.coordinator.last_update_success

    @property
    def installed_version(self):
        return self.coordinator.data.camera.version

    @property
    def latest_version(self):
        data = self.coordinator.data
        if data.release_error or not data.releases:
            return None
        candidate = data.releases[0].version
        return candidate if version_key(candidate) > version_key(self.installed_version) else self.installed_version

    @property
    def release_url(self):
        releases = self.coordinator.data.releases
        return releases[0].page_url if releases else None

    @property
    def supported_features(self):
        # The server must explicitly opt in to installation; never change its config from HA.
        if self.coordinator.data.camera.can_install:
            return UpdateEntityFeature.INSTALL
        return UpdateEntityFeature(0)

    @property
    def extra_state_attributes(self):
        data = self.coordinator.data
        return {
            "ota_staging_enabled": data.camera.ota["enabled"],
            "ota_install_enabled": data.camera.ota["install_supported"],
            "ota_state": data.camera.ota["state"],
            "release_server_available": not data.release_error,
        }

    async def async_install(self, version, backup, **kwargs):
        if backup:
            raise HomeAssistantError("The camera does not provide an OTA backup")
        await self.coordinator.async_install_latest(version)
