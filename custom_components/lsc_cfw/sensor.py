"""Native replacements for package REST state sensors."""
from homeassistant.components.sensor import SensorEntity

from .entity import LscEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([IrState(entry.runtime_data), FirmwareVersion(entry.runtime_data)])


class IrState(LscEntity, SensorEntity):
    _attr_translation_key = "ir_state"
    _attr_icon = "mdi:theme-light-dark"

    def __init__(self, coordinator):
        super().__init__(coordinator, "ir_state")

    @property
    def native_value(self):
        return self.coordinator.data.camera.night["state"]

    @property
    def extra_state_attributes(self):
        night = self.coordinator.data.camera.night
        return {key: value for key, value in night.items() if key != "state"}


class FirmwareVersion(LscEntity, SensorEntity):
    _attr_translation_key = "firmware_version"
    _attr_icon = "mdi:chip"

    def __init__(self, coordinator):
        super().__init__(coordinator, "firmware_version")

    @property
    def native_value(self):
        return self.coordinator.data.camera.version
