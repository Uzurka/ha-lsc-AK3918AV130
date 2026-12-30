"""Regression tests for the five original YAML packages; HA is stubbed."""
from __future__ import annotations

import importlib
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch

PKG = "lsc_parity_test"


class CoordinatorStub:
    def __init__(self, hass, logger, **kwargs):
        self.hass = hass
        self.interval = kwargs["update_interval"]
        self.data = None
        self.last_update_success = True
        self.notifications = 0

    @classmethod
    def __class_getitem__(cls, item):
        return cls

    def async_set_updated_data(self, data):
        self.data = data
        self.last_update_success = True
        self.notifications += 1

    def async_update_listeners(self):
        self.notifications += 1


class EntityStub:
    @classmethod
    def __class_getitem__(cls, item):
        return cls

    def __init__(self, coordinator):
        self.coordinator = coordinator

    @property
    def available(self):
        return self.coordinator.last_update_success


def module(name, **attrs):
    result = types.ModuleType(name)
    result.__dict__.update(attrs)
    return result


class PackageParityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        package = module(PKG)
        package.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components/lsc_cfw")]
        registry = Mock()
        registry.async_get_device.return_value = None
        dr = module("homeassistant.helpers.device_registry", async_get=lambda _: registry, DeviceInfo=dict)
        class UpdateFailed(Exception): pass
        class HomeAssistantError(Exception): pass
        class ConfigEntryAuthFailed(Exception): pass
        replacements = {
            PKG: package,
            "homeassistant": module("homeassistant"),
            "homeassistant.config_entries": module("homeassistant.config_entries", ConfigEntry=object),
            "homeassistant.core": module("homeassistant.core", HomeAssistant=object),
            "homeassistant.exceptions": module("homeassistant.exceptions", ConfigEntryAuthFailed=ConfigEntryAuthFailed, HomeAssistantError=HomeAssistantError),
            "homeassistant.helpers": module("homeassistant.helpers", device_registry=dr),
            "homeassistant.helpers.device_registry": dr,
            "homeassistant.helpers.update_coordinator": module("homeassistant.helpers.update_coordinator", DataUpdateCoordinator=CoordinatorStub, UpdateFailed=UpdateFailed, CoordinatorEntity=EntityStub),
            "homeassistant.components": module("homeassistant.components"),
            "homeassistant.components.switch": module("homeassistant.components.switch", SwitchEntity=type("SwitchEntity", (), {})),
            "homeassistant.components.sensor": module("homeassistant.components.sensor", SensorEntity=type("SensorEntity", (), {})),
        }
        patcher = patch.dict(sys.modules, replacements)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.mod = importlib.import_module(PKG + ".coordinator")
        self.api = importlib.import_module(PKG + ".api")
        self.switch = importlib.import_module(PKG + ".switch")
        self.sensor = importlib.import_module(PKG + ".sensor")
        self.entry = types.SimpleNamespace(entry_id="entry123", title="LSC salon", options={})
        self.hass = types.SimpleNamespace(config_entries=types.SimpleNamespace(
            async_update_entry=lambda entry, options: setattr(entry, "options", options)
        ))
        self.night = {
            "state": "day", "mode": "auto", "auto_state": "day", "release_on_light": True,
            "hw_exp": 10, "trigger_hw_exp": 20, "forced_night_hw_exp": 30,
            "day_hw_exp": 40, "confirm_samples": 3, "lock_ms": 1500,
        }
        self.camera_state = self.api.CameraState("1.4.0", self.night, {"enabled": False})
        self.camera = types.SimpleNamespace(host="127.0.0.1",
                                           snapshot=AsyncMock(return_value=self.camera_state),
                                           set_mode=AsyncMock(return_value=self.night),
                                           night=AsyncMock(return_value=self.night))
        self.releases = types.SimpleNamespace(releases=AsyncMock(return_value=()))
        self.co = self.mod.LscCoordinator(self.hass, self.entry, self.camera, self.releases)
        self.co.data = self.mod.State(self.camera_state, (), False, False)
        self.co.duplex = types.SimpleNamespace(sync=AsyncMock(return_value=True))

    async def test_exact_ir_attributes_and_five_second_interval(self):
        sensor = self.sensor.IrState(self.co)
        self.assertEqual(sensor.native_value, "day")
        self.assertEqual(sensor.extra_state_attributes, {k:v for k,v in self.night.items() if k != "state"})
        self.assertEqual(self.co.interval.total_seconds(), 5)

    async def test_ir_manual_waits_and_reads_actual_state(self):
        actual = {**self.night, "state": "night", "mode": "night"}
        self.camera.night.return_value = actual
        with patch.object(self.mod.asyncio, "sleep", new_callable=AsyncMock) as sleep:
            await self.co.async_set_mode("night")
            sleep.assert_awaited_once_with(1)
        self.camera.set_mode.assert_awaited_once_with("night")
        self.camera.night.assert_awaited_once()
        self.assertEqual(self.co.data.camera.night, actual)

    async def test_ir_auto_refreshes_immediately(self):
        with patch.object(self.mod.asyncio, "sleep", new_callable=AsyncMock) as sleep:
            await self.co.async_set_mode("auto")
            sleep.assert_not_awaited()
        self.camera.night.assert_awaited_once()

    async def test_offline_preference_persists_without_marking_ir_online(self):
        self.co.last_update_success = False
        await self.co.async_set_duplex(True)
        self.co.duplex.sync.assert_not_awaited()
        self.assertFalse(self.co.last_update_success)
        switch = self.switch.DuplexSwitch(self.co)
        self.assertTrue(switch.available)
        self.assertTrue(switch.is_on)
        self.assertIsNone(switch.extra_state_attributes["actual_duplex"])
        self.assertFalse(switch.extra_state_attributes["synchronized"])
        self.assertFalse(self.switch.IrSwitch(self.co).available)

    async def test_tcp_failure_preserves_desired_value_and_tries_again(self):
        self.co.duplex.sync.side_effect = self.api.LscError("offline")
        await self.co.async_set_duplex(True)
        switch = self.switch.DuplexSwitch(self.co)
        self.assertTrue(switch.is_on)
        self.assertFalse(switch.extra_state_attributes["synchronized"])
        self.co.duplex.sync.side_effect = None
        self.co._next_duplex_poll = 0.0
        self.co.async_set_updated_data(await self.co._async_update_data())
        self.co.duplex.sync.assert_awaited_with(True)
        self.assertTrue(switch.extra_state_attributes["synchronized"])
