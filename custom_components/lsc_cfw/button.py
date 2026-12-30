"""One-click return to automatic IR mode."""
from homeassistant.components.button import ButtonEntity

from .entity import LscEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([IrAuto(entry.runtime_data)])


class IrAuto(LscEntity, ButtonEntity):
    _attr_translation_key = "ir_auto"
    _attr_icon = "mdi:brightness-auto"

    def __init__(self, coordinator):
        super().__init__(coordinator, "ir_auto")

    async def async_press(self):
        await self.coordinator.async_set_mode("auto")
