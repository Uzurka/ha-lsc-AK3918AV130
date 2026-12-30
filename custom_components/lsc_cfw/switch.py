"""IR switch; reflects actual night/day state."""
from homeassistant.components.switch import SwitchEntity

from .entity import LscEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([IrSwitch(entry.runtime_data)])


class IrSwitch(LscEntity, SwitchEntity):
    _attr_translation_key = "ir"
    _attr_icon = "mdi:weather-night"

    def __init__(self, coordinator):
        super().__init__(coordinator, "ir")

    @property
    def is_on(self) -> bool:
        return self.coordinator.data.camera.night["state"] == "night"

    @property
    def extra_state_attributes(self):
        night = self.coordinator.data.camera.night
        return {key: night.get(key) for key in ("mode", "auto_state", "release_on_light")}

    async def async_turn_on(self, **kwargs):
        await self.coordinator.async_set_mode("night")

    async def async_turn_off(self, **kwargs):
        await self.coordinator.async_set_mode("day")
