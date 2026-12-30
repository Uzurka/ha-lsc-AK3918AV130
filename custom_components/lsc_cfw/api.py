"""Async clients for the camera's v1.4 REST API and the public release feed."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import ipaddress
import io
import json
import re
from typing import Any
from urllib.parse import urljoin, urlsplit

import aiohttp

from .const import IMAGE_SIZE, MODEL, MODES, PORT, RELEASES_API, REPOSITORY

_VERSION = r"(?:0|[1-9][0-9]{0,8})\.(?:0|[1-9][0-9]{0,8})\.(?:0|[1-9][0-9]{0,8})"
_VERSION_RE = re.compile(_VERSION)
_MANIFEST = re.compile(
    rb"LSC-OTA-1\nmodel=" + MODEL.encode("ascii") + rb"\nversion=("
    + _VERSION.encode("ascii") + rb")\nsize=5242880\nsha512=([0-9a-f]{128})\n"
)


class LscError(Exception):
    """Safe, user-facing API error (never includes request headers)."""


class AuthError(LscError):
    """Invalid camera token."""


class TransportError(LscError):
    """Communication failed; a submitted command may have reached the camera."""


def normalize_host(value: str) -> str:
    """Only literal unicast IPv4 addresses; no arbitrary URLs."""
    ip = ipaddress.IPv4Address(value.strip())
    if ip.is_unspecified or ip.is_multicast or ip == ipaddress.IPv4Address("255.255.255.255"):
        raise ValueError("Invalid camera IPv4 address")
    return str(ip)


def normalize_token(value: str) -> str:
    """Accept the raw 64-character token or a pasted Bearer header value."""
    token = value.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not re.fullmatch(r"[a-fA-F0-9]{64}", token):
        raise ValueError("Expected a 64-character hexadecimal token")
    return token


def version_key(version: str) -> tuple[int, int, int]:
    """The firmware's canonical numeric version format."""
    if not isinstance(version, str) or not _VERSION_RE.fullmatch(version):
        raise LscError("Unsupported firmware version format")
    major, minor, patch = (int(part) for part in version.split("."))
    return major, minor, patch


async def _read_limited(response: aiohttp.ClientResponse, limit: int) -> bytes:
    """Cap expanded response size even when Content-Length is absent."""
    result = bytearray()
    async for chunk in response.content.iter_chunked(65536):
        if len(result) + len(chunk) > limit:
            raise LscError("Response exceeds the allowed size")
        result.extend(chunk)
    return bytes(result)


def _json(raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except (ValueError, UnicodeError):
        raise LscError("Invalid JSON response") from None


@dataclass(frozen=True)
class CameraState:
    version: str
    night: dict[str, Any]
    ota: dict[str, Any]

    @property
    def can_install(self) -> bool:
        return self.ota.get("enabled") is True and self.ota.get("install_supported") is True


class CameraClient:
    """Use a separate header per camera; never follow redirects."""

    def __init__(self, session: aiohttp.ClientSession, host: str, token: str) -> None:
        self.session = session
        self.host = normalize_host(host)
        self._token = normalize_token(token)
        self.base = f"http://{self.host}:{PORT}"

    async def request(
        self, method: str, path: str, *, data: bytes | None = None,
        content_type: str | None = None, expected: tuple[int, ...] = (200,),
        timeout: float = 8, authenticated: bool = True,
    ) -> dict[str, Any]:
        headers = {"Accept": "application/json", "Connection": "close"}
        if authenticated:
            headers["Authorization"] = f"Bearer {self._token}"
        if content_type:
            headers["Content-Type"] = content_type
        try:
            async with self.session.request(
                method, self.base + path, headers=headers,
                data=io.BytesIO(data) if data is not None and len(data) > 65536 else data,
                allow_redirects=False, expect100=False,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as response:
                if response.status == 401:
                    raise AuthError("Invalid camera Bearer token")
                if response.status not in expected:
                    raise LscError(f"Camera {path}: HTTP {response.status}")
                try:
                    result = _json(await _read_limited(response, 4096))
                except LscError:
                    if path == "/api/update/install":
                        raise TransportError("Install response unreadable; checking running version") from None
                    raise
        except (aiohttp.ClientError, TimeoutError):
            raise TransportError(f"Camera {path}: connection failed or timed out") from None
        if not isinstance(result, dict):
            if path == "/api/update/install":
                raise TransportError("Install response unreadable; checking running version")
            raise LscError(f"Camera {path}: invalid response")
        return result

    async def version(self) -> str:
        value = (await self.request("GET", "/api/version", authenticated=False)).get("version")
        version_key(value)
        return value

    async def night(self) -> dict[str, Any]:
        result = await self.request("GET", "/api/night", timeout=5)
        if result.get("mode") not in MODES or result.get("state") not in ("day", "night"):
            raise LscError("Invalid IR state")
        return result

    async def status(self) -> dict[str, Any]:
        result = await self.request("GET", "/api/update/status")
        if (result.get("expected_bytes") != IMAGE_SIZE
                or type(result.get("enabled")) is not bool
                or type(result.get("install_supported")) is not bool
                or not isinstance(result.get("state"), str)):
            raise LscError("Incompatible OTA API (firmware v1.4 required)")
        return result

    async def snapshot(self) -> CameraState:
        night = await self.night()  # Authenticate first, even though version is public.
        version = await self.version()
        ota = await self.status()
        return CameraState(version, night, ota)

    async def set_mode(self, mode: str) -> dict[str, Any]:
        if mode not in MODES:
            raise LscError("Invalid IR mode")
        result = await self.request(
            "POST", "/api/night", data=json.dumps({"mode": mode}, separators=(",", ":")).encode(),
            content_type="application/json", expected=(200, 202), timeout=5,
        )
        if result.get("mode") not in MODES or result.get("state") not in ("day", "night"):
            raise LscError("Invalid IR response")
        return result

    async def upload(self, image: bytes) -> None:
        if len(image) != IMAGE_SIZE or image[:4] != b"hsqs":
            raise LscError("Invalid firmware image")
        result = await self.request(
            "POST", "/api/update/upload", data=image, content_type="application/octet-stream",
            expected=(201,), timeout=150,
        )
        if result.get("state") != "staged_unverified" or result.get("bytes") != IMAGE_SIZE:
            raise LscError("Camera did not stage the complete image")

    async def verify(self, manifest: bytes, version: str) -> None:
        result = await self.request(
            "POST", "/api/update/verify", data=manifest, content_type="application/octet-stream",
            timeout=60,
        )
        if (result.get("state") != "staged_verified"
                or result.get("signature_verified") is not True
                or result.get("version") != version
                or result.get("bytes") != IMAGE_SIZE
                or result.get("install_supported") is not True):
            raise LscError("Camera has not verified this exact firmware version or installation is disabled")

    async def install(self) -> None:
        # The current C server accepts this exact compact JSON body only.
        result = await self.request(
            "POST", "/api/update/install", data=b'{"confirm":"install"}',
            content_type="application/json", expected=(202,), timeout=20,
        )
        if result.get("state") != "install_accepted":
            # 202 means the operation may already be underway.
            raise TransportError("Unexpected install response; checking the running version")


@dataclass(frozen=True)
class Release:
    version: str
    tag: str
    image_url: str
    manifest_url: str
    page_url: str


def parse_releases(payload: Any) -> tuple[Release, ...]:
    """Only published stable tags with both exact OTA assets."""
    if not isinstance(payload, list):
        raise LscError("Invalid public release list")
    result: dict[str, Release] = {}
    for item in payload:
        if not isinstance(item, dict) or item.get("draft") is not False or item.get("prerelease") is not False:
            continue
        tag = item.get("tag_name")
        if not isinstance(tag, str) or not tag.startswith("v"):
            continue
        version = tag[1:]
        if not _VERSION_RE.fullmatch(version) or version_key(version) < (1, 4, 0):
            continue
        name = f"ak_rtsp_firmware_{tag}.squashfs"
        manifest = name + ".manifest.signed"
        assets = item.get("assets")
        if not isinstance(assets, list):
            continue
        names = {asset.get("name") for asset in assets
                 if isinstance(asset, dict) and isinstance(asset.get("name"), str)}
        if not {name, manifest}.issubset(names):
            continue
        # Derive URLs from a fixed repository, never trust arbitrary URLs in metadata.
        base = f"{REPOSITORY}/releases/download/{tag}"
        result[version] = Release(version, tag, f"{base}/{name}", f"{base}/{manifest}",
                                  f"{REPOSITORY}/releases/tag/{tag}")
    return tuple(sorted(result.values(), key=lambda release: version_key(release.version), reverse=True))


class ReleaseClient:
    """Public HTTPS requests without camera authentication."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self.session = session

    async def get_bytes(self, url: str, limit: int, timeout: int = 30) -> bytes:
        try:
            async with asyncio.timeout(timeout):
                for _ in range(4):
                    parsed = urlsplit(url)
                    if parsed.scheme != "https" or parsed.netloc not in {
                        "api.github.com", "github.com", "release-assets.githubusercontent.com",
                        "objects.githubusercontent.com", "github-releases.githubusercontent.com",
                    }:
                        raise LscError("Unexpected firmware download source")
                    async with self.session.get(
                        url, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=timeout),
                        headers={"User-Agent": "LSC-HA-Integration"},
                    ) as response:
                        if response.status in (301, 302, 303, 307, 308):
                            location = response.headers.get("Location")
                            if not location:
                                raise LscError("Invalid public release redirect")
                            url = urljoin(url, location)
                            continue
                        if response.status != 200:
                            raise LscError(f"Public release server: HTTP {response.status}")
                        return await _read_limited(response, limit)
                raise LscError("Too many public release redirects")
        except (aiohttp.ClientError, TimeoutError):
            raise TransportError("Public release server unavailable") from None

    async def releases(self) -> tuple[Release, ...]:
        raw = await self.get_bytes(f"{RELEASES_API}?per_page=50&page=1", 2 * 1024 * 1024, 12)
        return parse_releases(_json(raw))

    async def download(self, release: Release) -> tuple[bytes, bytes]:
        manifest = await self.get_bytes(release.manifest_url, 512)
        match = _MANIFEST.fullmatch(manifest[64:])
        if not match or match[1].decode() != release.version:
            raise LscError("Manifest model, version or size does not match the release")
        image = await self.get_bytes(release.image_url, IMAGE_SIZE, 120)
        if len(image) != IMAGE_SIZE or image[:4] != b"hsqs":
            raise LscError("Invalid SquashFS image or partition size")
        if hashlib.sha512(image).hexdigest() != match[2].decode():
            raise LscError("SHA-512 mismatch between image and signed manifest")
        # Signature authenticity is enforced by the camera's embedded public key.
        return image, manifest


async def install_release(
    camera: CameraClient, releases: ReleaseClient, release: Release,
    *, reboot_timeout: float = 300, poll_interval: float = 5,
) -> CameraState:
    """Stage/verify/install once; only return after the new firmware answers."""
    before = await camera.snapshot()
    if not before.can_install:
        raise LscError("Enable ota_staging=1 and ota_install=1 on the camera first")
    if version_key(release.version) <= version_key(before.version):
        raise LscError("Only newer signed releases are offered by this integration")
    if before.ota.get("state") != "idle":
        raise LscError("Camera already has an OTA operation or staged image; inspect it before proceeding")
    image, manifest = await releases.download(release)
    await camera.upload(image)
    await camera.verify(manifest, release.version)
    try:
        await camera.install()
    except TransportError:
        # Never resend an ambiguous destructive POST. The detached worker may be running.
        pass
    deadline = asyncio.get_running_loop().time() + reboot_timeout
    while asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(poll_interval)
        try:
            after = await camera.snapshot()
        except LscError:
            continue
        if after.version == release.version and after.ota.get("state") in ("idle", "disabled"):
            return after
    raise LscError(
        "New firmware not confirmed after reboot. Do not retry or power-cycle blindly; "
        "inspect /etc/config/ota.result and /tmp/lsc-ota/install.log on the camera."
    )
