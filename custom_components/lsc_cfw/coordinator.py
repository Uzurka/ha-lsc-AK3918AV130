"""Camera polling and serialized commands."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from datetime import timedelta
import logging
from time import monotonic

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import AuthError, CameraClient, CameraState, LscError, Release, ReleaseClient, install_release
from .const import CONF_DUPLEX_PREFERENCE, DOMAIN
from .duplex import DuplexClient

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class State:
    camera: CameraState
    releases: tuple[Release, ...]
    release_error: bool
    duplex: bool | None = None


class LscCoordinator(DataUpdateCoordinator[State]):
    """One local poll shared by all entities for this camera."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, camera: CameraClient,
                 releases: ReleaseClient) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN,
                         update_interval=timedelta(seconds=5), always_update=False)
        self.entry = entry
        self.camera = camera
        self.release_client = releases
        self.installing = False
        self._lock = asyncio.Lock()
        self._releases: tuple[Release, ...] = ()
        self._release_error = False
        self._next_release_poll = 0.0
        self._next_duplex_poll = 0.0
        self.duplex = DuplexClient(camera.host)

    def _update_device_version(self, version: str) -> None:
        registry = dr.async_get(self.hass)
        device = registry.async_get_device(identifiers={(DOMAIN, self.entry.entry_id)})
        if device and device.sw_version != version:
            registry.async_update_device(device.id, sw_version=version)

    async def _async_update_data(self) -> State:
        if self.installing and self.data is not None:
            return self.data
        async with self._lock:
            if self.installing and self.data is not None:
                return self.data
            try:
                camera = await self.camera.snapshot()
            except AuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from None
            except LscError as err:
                raise UpdateFailed(str(err)) from None
            if monotonic() >= self._next_release_poll:
                try:
                    self._releases = await self.release_client.releases()
                    self._release_error = False
                    self._next_release_poll = monotonic() + 3600
                except LscError:
                    # A public server failure must never make local IR controls unavailable.
                    self._release_error = True
                    self._next_release_poll = monotonic() + 300
            actual_duplex = self.data.duplex if self.data is not None else None
            if not self.last_update_success or monotonic() >= self._next_duplex_poll:
                self._next_duplex_poll = monotonic() + 60
                try:
                    preference = self.entry.options.get(CONF_DUPLEX_PREFERENCE)
                    actual_duplex = await self.duplex.sync(preference)
                except LscError:
                    # Optional legacy tuning socket; independent of authenticated REST.
                    actual_duplex = None
            self._update_device_version(camera.version)
            return State(camera, self._releases, self._release_error, actual_duplex)

    async def async_set_duplex(self, enabled: bool) -> None:
        if self.installing:
            raise HomeAssistantError("Firmware installation in progress")
        async with self._lock:
            if self.installing:
                raise HomeAssistantError("Firmware installation in progress")
            # Like the previous input_boolean, remember the requested setting even
            # while the camera is offline; hardware synchronization is best-effort.
            self.hass.config_entries.async_update_entry(
                self.entry, options={**self.entry.options, CONF_DUPLEX_PREFERENCE: enabled}
            )
            if not self.last_update_success:
                # Do not make other entities appear online just by changing a helper.
                self._next_duplex_poll = 0.0
                self.async_update_listeners()
                return
            try:
                actual = await self.duplex.sync(enabled)
            except LscError:
                actual = None
            self._next_duplex_poll = monotonic() + 60
            self.async_set_updated_data(replace(self.data, duplex=actual))

    async def async_set_mode(self, mode: str) -> None:
        if self.installing:
            raise HomeAssistantError("Firmware installation in progress")
        async with self._lock:
            if self.installing:
                raise HomeAssistantError("Firmware installation in progress")
            try:
                night = await self.camera.set_mode(mode)
            except LscError as err:
                raise HomeAssistantError(str(err)) from None
            # The mode is accepted immediately; hardware IR state is reported by the camera,
            # never inferred from the requested mode (release_on_light may change it).
            self.async_set_updated_data(replace(self.data, camera=replace(self.data.camera, night=night)))
            # The old YAML commands allowed a second for the filter/IR transition.
            # Re-read the hardware state instead of assuming the requested mode.
            if mode != "auto":
                await asyncio.sleep(1)
            try:
                night = await self.camera.night()
            except LscError:
                # POST already succeeded; the next 5-second poll will reconcile.
                return
            self.async_set_updated_data(replace(self.data, camera=replace(self.data.camera, night=night)))

    async def async_install_latest(self, version: str | None) -> None:
        if self.installing:
            raise HomeAssistantError("Firmware installation already in progress")
        if self.data.release_error or not self.data.releases:
            raise HomeAssistantError("No current signed release is available")
        requested_version = version or self.data.releases[0].version
        self.installing = True
        self.async_update_listeners()
        try:
            async with self._lock:
                # Fetch current release metadata again at install time, not an old URL.
                available = await self.release_client.releases()
                if not available:
                    raise LscError("No signed production firmware release is published")
                release = available[0]
                if requested_version != release.version:
                    raise LscError("The available release has changed; refresh the update entity")
                self._releases = available
                self._release_error = False
                after = await install_release(self.camera, self.release_client, release)
                self._update_device_version(after.version)
                self.async_set_updated_data(State(after, available, False))
        except LscError as err:
            raise HomeAssistantError(str(err)) from None
        finally:
            self.installing = False
            self.async_update_listeners()
            # Refresh promptly, including failure states, without resubmitting an install.
            self._next_release_poll = 0.0
            self._next_duplex_poll = 0.0
            self.hass.async_create_task(self.async_request_refresh())
