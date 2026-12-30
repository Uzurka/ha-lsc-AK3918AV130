"""Explicit automatic / day / night mode."""
from homeassistant.components.select import SelectEntity

from .const import MODES
from .entity import LscEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([IrMode(entry.runtime_data)])


class IrMode(LscEntity, SelectEntity):
    _attr_translation_key = "ir_mode"
    _attr_options = list(MODES)
    _attr_icon = "mdi:theme-light-dark"

    def __init__(self, coordinator):
        super().__init__(coordinator, "ir_mode")

    @property
    def current_option(self):
        return self.coordinator.data.camera.night["mode"]

    async def async_select_option(self, option):
        await self.coordinator.async_set_mode(option)
