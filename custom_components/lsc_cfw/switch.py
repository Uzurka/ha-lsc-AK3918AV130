"""IR switch; reflects actual night/day state."""
from homeassistant.components.switch import SwitchEntity

from .const import CONF_DUPLEX_PREFERENCE
from .entity import LscEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([IrSwitch(entry.runtime_data), DuplexSwitch(entry.runtime_data)])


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

class DuplexSwitch(LscEntity, SwitchEntity):
    """Requested duplex setting, with independent confirmed hardware state."""
    _attr_translation_key = "full_duplex"
    _attr_icon = "mdi:phone-in-talk"

    def __init__(self, coordinator):
        super().__init__(coordinator, "full_duplex")

    @property
    def _preference(self):
        return self.coordinator.entry.options.get(CONF_DUPLEX_PREFERENCE)

    @property
    def _actual(self):
        if not self.coordinator.last_update_success or self.coordinator.installing:
            return None
        return self.coordinator.data.duplex

    @property
    def available(self):
        # The saved helper remains controllable when the camera is offline.
        return not self.coordinator.installing and (
            self._preference is not None or self._actual is not None
        )

    @property
    def is_on(self):
        return self._preference if self._preference is not None else self._actual

    @property
    def extra_state_attributes(self):
        actual = self._actual
        return {
            "actual_duplex": actual,
            "synchronized": actual is not None and actual == self.is_on,
            "preference_saved": self._preference is not None,
        }

    async def async_turn_on(self, **kwargs):
        await self.coordinator.async_set_duplex(True)

    async def async_turn_off(self, **kwargs):
        await self.coordinator.async_set_duplex(False)
