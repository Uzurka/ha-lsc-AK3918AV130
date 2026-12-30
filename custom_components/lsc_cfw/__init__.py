"""Home Assistant integration for the LSC Action custom firmware."""
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import CameraClient, ReleaseClient
from .const import CONF_TOKEN
from .coordinator import LscCoordinator

# Forward camera even when disabled so reconfigure unloads the same platforms.
# camera.async_setup_entry only creates an entity when the user opted in.
PLATFORMS = (Platform.SWITCH, Platform.SENSOR, Platform.SELECT, Platform.BUTTON, Platform.UPDATE, Platform.CAMERA)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    session = async_get_clientsession(hass)
    coordinator = LscCoordinator(
        hass, entry, CameraClient(session, entry.data[CONF_HOST], entry.data[CONF_TOKEN]),
        ReleaseClient(session),
    )
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if entry.runtime_data.installing:
        return False
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
