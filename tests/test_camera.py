"""Small camera-platform contract tests (HA classes are stubbed)."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch


class CameraStub:
    def __init__(self):
        self.stream_options = {}
        self.initialized = True


class CameraTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        package = types.ModuleType("lsc_camera_test")
        package.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components/lsc_cfw")]
        camera_module = types.ModuleType("homeassistant.components.camera")
        camera_module.Camera = CameraStub
        camera_module.CameraEntityFeature = types.SimpleNamespace(STREAM=2)
        ha_const = types.ModuleType("homeassistant.const")
        ha_const.CONF_HOST = "host"
        entity_module = types.ModuleType("lsc_camera_test.entity")
        entity_module.device_info = lambda coordinator: {"identifiers": {("lsc_cfw", coordinator.entry.entry_id)}}
        replacements = {
            "lsc_camera_test": package,
            "lsc_camera_test.entity": entity_module,
            "homeassistant.components.camera": camera_module,
            "homeassistant.const": ha_const,
        }
        patcher = patch.dict(sys.modules, replacements)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.mod = __import__("lsc_camera_test.camera", fromlist=["LscRtspCamera"])
        self.entry = types.SimpleNamespace(entry_id="entry1",
            data={"host": "10.0.10.80", "token": "secret", "rtsp_enabled": False})
        self.coordinator = types.SimpleNamespace(entry=self.entry, last_update_success=True, installing=False)
        self.entry.runtime_data = self.coordinator
        self.entities = []

    async def test_old_entries_default_to_no_camera(self):
        del self.entry.data["rtsp_enabled"]
        await self.mod.async_setup_entry(None, self.entry, self.entities.extend)
        self.assertEqual(self.entities, [])

    async def test_enabled_camera_uses_native_stream_and_no_token(self):
        self.entry.data["rtsp_enabled"] = True
        await self.mod.async_setup_entry(None, self.entry, self.entities.extend)
        self.assertEqual(len(self.entities), 1)
        camera = self.entities[0]
        self.assertTrue(camera.initialized)
        self.assertTrue(camera.use_stream_for_stills)
        self.assertEqual(camera.stream_options["rtsp_transport"], "tcp")
        self.assertEqual(await camera.stream_source(), "rtsp://10.0.10.80:554/")
        self.assertEqual(camera._attr_unique_id, "entry1_camera")

    async def test_availability_during_ota(self):
        camera = self.mod.LscRtspCamera(self.coordinator)
        self.assertTrue(camera.available)
        self.coordinator.installing = True
        self.assertFalse(camera.available)
        self.coordinator.installing = False
        self.coordinator.last_update_success = False
        self.assertFalse(camera.available)
