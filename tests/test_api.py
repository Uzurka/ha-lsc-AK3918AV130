"""Contract tests using a local fake camera. No Home Assistant or flash hardware."""
from __future__ import annotations

import hashlib
import importlib
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

# Import only the standalone client, without executing HA's __init__.py.
package = types.ModuleType("lsc_cfw_protocol_test")
package.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components/lsc_cfw")]
sys.modules[package.__name__] = package
api = importlib.import_module(package.__name__ + ".api")
const = importlib.import_module(package.__name__ + ".const")

TOKEN = "a" * 64
IMAGE = b"hsqs" + b"\xff" * (const.IMAGE_SIZE - 4)
VERSION = "1.4.1"
MANIFEST = bytes(64) + (
    "LSC-OTA-1\nmodel=LSC_AK3918AV130\nversion=1.4.1\nsize=5242880\nsha512="
    + hashlib.sha512(IMAGE).hexdigest() + "\n"
).encode()
RELEASE = api.Release(VERSION, "v1.4.1", "https://git.uzurka.fr/image",
                      "https://git.uzurka.fr/manifest", "https://git.uzurka.fr/release")


def release_item(tag, *, draft=False, prerelease=False, signed=True):
    name = f"ak_rtsp_firmware_{tag}.squashfs"
    assets = [{"name": name, "browser_download_url": "https://untrusted.invalid/image"}]
    if signed:
        assets.append({"name": name + ".manifest.signed"})
    return {"tag_name": tag, "draft": draft, "prerelease": prerelease, "assets": assets}


class MetadataTests(unittest.TestCase):
    def test_select_latest_signed_release_numerically(self):
        items = [release_item("v1.4.9"), release_item("v1.4.10"),
                 release_item("v2.0.0", draft=True),
                 release_item("v3.0.0", prerelease=True),
                 release_item("v4.0.0", signed=False),
                 release_item("v1.3.1"),
                 release_item("v1.4.1-test")]
        versions = api.parse_releases(items)
        self.assertEqual([x.version for x in versions], ["1.4.10", "1.4.9"])
        self.assertTrue(versions[0].image_url.startswith(const.REPOSITORY))
        self.assertTrue(versions[0].manifest_url.endswith(".manifest.signed"))

    def test_ipv4_and_bearer_validation(self):
        self.assertEqual(api.normalize_host("10.0.10.80"), "10.0.10.80")
        self.assertEqual(api.normalize_token("Bearer " + TOKEN + "\n"), TOKEN)
        for value in ("http://10.0.10.80", "10.0.10.80:8080", "224.0.0.1", "0.0.0.0"):
            with self.assertRaises(ValueError):
                api.normalize_host(value)
        for value in ("wrong", TOKEN + "\r\nAuthorization: bad"):
            with self.assertRaises(ValueError):
                api.normalize_token(value)


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events = []
        self.version = "1.4.0"
        self.stage = "idle"
        self.mode = "auto"
        self.state = "day"
        self.enabled = True
        self.install_supported = True
        self.reject_signature = False
        self.wrong_verified_version = False
        self.install_behavior = "success"
        self.session = aiohttp.ClientSession()
        self.addAsyncCleanup(self.session.close)
        app = web.Application(client_max_size=const.IMAGE_SIZE + 1)
        app.router.add_route("*", "/api/{tail:.*}", self.handle)
        self.server = TestServer(app)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        self.camera = api.CameraClient(self.session, "127.0.0.1", TOKEN)
        self.camera.base = str(self.server.make_url("/")).rstrip("/")
        self.releases = api.ReleaseClient(self.session)
        self.releases.get_bytes = AsyncMock(side_effect=lambda url, *args: MANIFEST if url == RELEASE.manifest_url else IMAGE)

    def ota_status(self):
        verified = self.stage == "staged_verified"
        return {"enabled": self.enabled, "state": self.stage,
                "bytes": 0 if self.stage == "idle" else const.IMAGE_SIZE,
                "expected_bytes": const.IMAGE_SIZE,
                "signature_verified": verified,
                "version": ("9.9.9" if self.wrong_verified_version else VERSION) if verified else None,
                "install_supported": self.install_supported}

    async def handle(self, request):
        path = request.path
        self.events.append((request.method, path))
        if path == "/api/version":
            if request.headers.get("Authorization"):
                return web.Response(status=400)
            return web.json_response({"version": self.version})
        if request.headers.get("Authorization") != "Bearer " + TOKEN:
            return web.Response(status=401)
        if path == "/api/night":
            if request.method == "POST":
                mode = (await request.json())["mode"]
                if mode not in const.MODES:
                    return web.Response(status=400)
                self.mode = mode
                if mode != "auto":
                    self.state = mode
            return web.json_response({"mode": self.mode, "state": self.state,
                                      "auto_state": "day", "release_on_light": True},
                                     status=202 if request.method == "POST" else 200)
        if path == "/api/update/status":
            return web.json_response(self.ota_status())
        if path == "/api/update/upload":
            if self.stage != "idle":
                return web.Response(status=409)
            if (request.content_length != const.IMAGE_SIZE
                    or request.headers.get("Expect") or request.headers.get("Transfer-Encoding")
                    or request.content_type != "application/octet-stream"
                    or await request.read() != IMAGE):
                return web.Response(status=400)
            self.stage = "staged_unverified"
            return web.json_response(self.ota_status(), status=201)
        if path == "/api/update/verify":
            if (self.stage != "staged_unverified" or self.reject_signature
                    or request.content_type != "application/octet-stream"
                    or await request.read() != MANIFEST):
                return web.Response(status=422)
            self.stage = "staged_verified"
            return web.json_response(self.ota_status())
        if path == "/api/update/install":
            if self.stage != "staged_verified" or await request.read() != b'{"confirm":"install"}':
                return web.Response(status=400)
            if self.install_behavior == "fail":
                self.stage = "installer_reserved"
                return web.json_response({"state": "install_accepted"}, status=202)
            self.version = VERSION
            self.stage = "idle"
            if self.install_behavior == "lost_response":
                request.transport.close()
                return web.Response()
            return web.json_response({"state": "install_accepted"}, status=202)
        return web.Response(status=404)

    async def install(self):
        return await api.install_release(self.camera, self.releases, RELEASE,
                                         reboot_timeout=0.25, poll_interval=0.01)

    def posts(self):
        return [path for method, path in self.events if method == "POST"]

    async def test_authenticated_snapshot_and_ir_modes(self):
        self.assertEqual((await self.camera.snapshot()).version, "1.4.0")
        for mode in ("night", "day", "auto"):
            self.assertEqual((await self.camera.set_mode(mode))["mode"], mode)

    async def test_auth_failure(self):
        camera = api.CameraClient(self.session, "127.0.0.1", "b" * 64)
        camera.base = self.camera.base
        with self.assertRaises(api.AuthError):
            await camera.snapshot()

    async def test_ota_success_and_exact_post_order(self):
        state = await self.install()
        self.assertEqual(state.version, VERSION)
        self.assertEqual(self.posts(), ["/api/update/upload", "/api/update/verify", "/api/update/install"])
        self.assertEqual(state.ota["state"], "idle")

    async def test_signature_refusal_stops_before_install(self):
        self.reject_signature = True
        with self.assertRaises(api.LscError):
            await self.install()
        self.assertEqual(self.posts(), ["/api/update/upload", "/api/update/verify"])

    async def test_wrong_version_refused(self):
        self.wrong_verified_version = True
        with self.assertRaises(api.LscError):
            await self.install()
        self.assertNotIn("/api/update/install", self.posts())

    async def test_disabled_gate_never_uploads(self):
        self.install_supported = False
        with self.assertRaises(api.LscError):
            await self.install()
        self.assertEqual(self.posts(), [])

    async def test_staged_image_not_overwritten(self):
        self.stage = "staged_verified"
        with self.assertRaises(api.LscError):
            await self.install()
        self.assertEqual(self.posts(), [])
        self.assertNotIn(("DELETE", "/api/update/upload"), self.events)

    async def test_bad_image_digest_never_uploads(self):
        self.releases.get_bytes = AsyncMock(side_effect=[MANIFEST, IMAGE[:-1] + b"\x00"])
        with self.assertRaisesRegex(api.LscError, "SHA-512"):
            await self.install()
        self.assertEqual(self.posts(), [])

    async def test_wrong_model_never_uploads_or_downloads_image(self):
        bad = MANIFEST.replace(b"LSC_AK3918AV130", b"LSC_AK3918AV131")
        self.releases.get_bytes = AsyncMock(return_value=bad)
        with self.assertRaises(api.LscError):
            await self.install()
        self.assertEqual(self.releases.get_bytes.await_count, 1)
        self.assertEqual(self.posts(), [])

    async def test_downgrade_no_upload(self):
        self.version = "1.5.0"
        with self.assertRaises(api.LscError):
            await self.install()
        self.assertEqual(self.posts(), [])

    async def test_lost_install_response_not_retried(self):
        self.install_behavior = "lost_response"
        state = await self.install()
        self.assertEqual(state.version, VERSION)
        self.assertEqual(self.posts().count("/api/update/install"), 1)

    async def test_no_new_version_timeout_no_retry(self):
        self.install_behavior = "fail"
        with self.assertRaisesRegex(api.LscError, "not confirmed"):
            await self.install()
        self.assertEqual(self.posts().count("/api/update/install"), 1)

    async def test_untrusted_https_host_is_blocked(self):
        public = api.ReleaseClient(self.session)
        with self.assertRaisesRegex(api.LscError, "Unexpected firmware download source"):
            await public.get_bytes("https://example.invalid/firmware", 1024)


if __name__ == "__main__":
    unittest.main()
