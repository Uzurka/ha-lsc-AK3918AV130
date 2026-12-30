"""Shared device information and availability."""
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import LscCoordinator


def device_info(coordinator: LscCoordinator) -> DeviceInfo:
    entry = coordinator.entry
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        manufacturer="LSC Smart Connect",
        model="AK3918AV130 (Custom Firmware)",
        sw_version=coordinator.data.camera.version,
    )


class LscEntity(CoordinatorEntity[LscCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: LscCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = device_info(coordinator)

    @property
    def available(self) -> bool:
        return super().available and not self.coordinator.installing
