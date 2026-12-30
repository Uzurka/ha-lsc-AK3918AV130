"""Set up a camera using its IP address and Bearer token."""
from __future__ import annotations

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_HOST
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import AuthError, CameraClient, LscError, TransportError, normalize_host, normalize_token
from .const import CONF_RTSP_ENABLED, CONF_TOKEN, DOMAIN


class LscConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def _validate(self, user_input):
        try:
            host = normalize_host(user_input[CONF_HOST])
        except ValueError:
            return None, {"base": "invalid_host"}
        try:
            token = normalize_token(user_input[CONF_TOKEN])
        except ValueError:
            return None, {"base": "invalid_token"}
        try:
            await CameraClient(async_get_clientsession(self.hass), host, token).snapshot()
        except AuthError:
            return None, {"base": "invalid_auth"}
        except TransportError:
            return None, {"base": "cannot_connect"}
        except LscError:
            return None, {"base": "unsupported_firmware"}
        data = {CONF_HOST: host, CONF_TOKEN: token}
        # Reauthentication updates credentials only; never reset the stream option.
        if CONF_RTSP_ENABLED in user_input:
            data[CONF_RTSP_ENABLED] = user_input[CONF_RTSP_ENABLED]
        return data, {}

    def _schema(self, host=None, rtsp_enabled=False, reconfigure=False):
        host_field = vol.Required(CONF_HOST, default=host) if host else vol.Required(CONF_HOST)
        token_field = vol.Optional(CONF_TOKEN) if reconfigure else vol.Required(CONF_TOKEN)
        return vol.Schema({
            host_field: selector.TextSelector(selector.TextSelectorConfig()),
            token_field: selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
            ),
            vol.Optional(CONF_RTSP_ENABLED, default=rtsp_enabled): selector.BooleanSelector(),
        })

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            data, errors = await self._validate(user_input)
            if data is not None:
                await self.async_set_unique_id(data[CONF_HOST])
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=f"LSC {data[CONF_HOST]}", data=data)
        return self.async_show_form(step_id="user", data_schema=self._schema(), errors=errors)

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        entry = self._get_reauth_entry()
        errors = {}
        if user_input is not None:
            data, errors = await self._validate({**user_input, CONF_HOST: entry.data[CONF_HOST]})
            if data is not None:
                return self.async_update_reload_and_abort(entry, data_updates=data, reason="reauth_successful")
        schema = vol.Schema({
            vol.Required(CONF_TOKEN): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
            ),
        })
        return self.async_show_form(step_id="reauth_confirm", data_schema=schema, errors=errors)

    async def async_step_reconfigure(self, user_input=None):
        entry = self._get_reconfigure_entry()
        errors = {}
        if user_input is not None:
            data, errors = await self._validate({
                **user_input,
                CONF_TOKEN: user_input.get(CONF_TOKEN) or entry.data[CONF_TOKEN],
            })
            if data is not None:
                if any(other.entry_id != entry.entry_id and other.data.get(CONF_HOST) == data[CONF_HOST]
                       for other in self._async_current_entries()):
                    return self.async_abort(reason="already_configured")
                return self.async_update_reload_and_abort(
                    entry, data_updates=data, unique_id=data[CONF_HOST], reason="reconfigure_successful"
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self._schema(
                entry.data[CONF_HOST], entry.data.get(CONF_RTSP_ENABLED, False), reconfigure=True
            ),
            errors=errors,
        )
