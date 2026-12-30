# LSC Custom Firmware for Home Assistant

A small custom integration for the LSC Smart Connect indoor camera with
the Anyka AK3918AV130 custom firmware maintained by Uzurka.

**Requires firmware v1.4.0 or later with the REST and OTA APIs, and
Home Assistant 2026.10 or later (HACS or the built-in Marketplace).**

## Installation

1. In Home Assistant 2026.11+, open **Settings → Marketplace → Add from link**.
   On 2026.10, use HACS → Custom repositories, category Integration.
2. Add `https://github.com/Uzurka/ha-lsc-AK3918AV130`.
3. Install **LSC Custom Firmware** and restart HA if requested.
4. Open **Settings → Devices & services → Add integration** and search for
   **LSC Custom Firmware**.
5. Enter the camera's IPv4 address and Bearer token (raw token or
   `Bearer <token>`). The HTTP API uses port 8080.
6. Optionally select **Add native RTSP camera (without Frigate)**.
   Leave it disabled when Frigate/go2rtc or another RTSP client already
   owns the direct camera stream.
7. Repeat for each camera. Rename each device in Home Assistant if desired.

Alternatively, copy `custom_components/lsc_cfw` to the Home Assistant
configuration directory's `custom_components/` and restart HA.

Read the token from `/etc/config/http.token` on your own camera. Do not
post the token, store it in a public repo, or expose port 8080 to the Internet.
Home Assistant stores credentials in its config entries; protect your HA
configuration and backups. The camera API uses plain HTTP, so only use it on
a trusted LAN or isolated camera network.

## Entities

| Type | Entity | Function |
| --- | --- | --- |
| Switch | IR | Actual night state; on requests night, off requests day |
| Sensor | IR state | Actual day/night state, mode, auto state and exposure attributes |
| Switch | Full-duplex audio | Bidirectional audio preference, re-applied after camera reboot |
| Sensor | Firmware version | Running firmware version |
| Select | IR mode | Automatic, day, night (requested mode) |
| Button | IR automatic | One-click return to automatic |
| Update | Firmware | Installed version, signed production release, manual OTA installation |
| Camera (optional) | Native RTSP stream | Live video and still images via HA stream |

IR reflects the reported hardware state, not just the requested mode, and
respects the firmware's release-on-light behavior. The local coordinator
polls the camera every 5 seconds (matching the old REST sensors). After
an accepted day/night command it waits one second and re-reads hardware state;
automatic mode is re-read immediately. The public release list is checked
hourly (retry in five minutes on error). An unavailable release feed does
not disable local IR control.

## Optional native video

Enable native RTSP in the setup or Reconfigure form if you do not use
Frigate or another direct stream consumer. The integration creates a
standard `camera` entity in the same HA device, with
`rtsp://<camera-ip>:554/` using TCP via Home Assistant's stream integration.
No RTSP credentials are sent (the Bearer token is only for the REST API).
HA generates photos/thumbnails from its own stream, without a separate
snapshot endpoint. Live picture cards and `camera.snapshot` use the native
camera entity. Codec/player compatibility, audio, and any WebRTC provider
are dependent on HA's streaming stack; two-way audio is not enabled or
validated by this integration.

Existing installations default to RTSP disabled; use Reconfigure to
enable it. To change only the streaming setting, leave the token field
empty. Disabling the optional camera unloads its platform entity; the
previous disabled/unavailable entity registry entry can be removed in HA
if you no longer want it. IR and OTA stay available independently.
Do not enable multiple direct RTSP viewers against the same camera.
Frigate/go2rtc remain the recommended solution for continuous recordings
and multiple video consumers.

No YAML, REST commands, shell commands or scripts are needed in HA.
Existing template entities are not automatically removed: migrate dashboard
references before deleting old packages. The full-duplex switch replaces the input_boolean helpers and their
startup/minute synchronization automations. It reads the camera's current
setting via TCP 8091. After an explicit switch action, the preference is
saved in the HA config entry even if the camera is offline, and re-applied
when needed every 60 seconds, including after camera reboot. The requested
value is shown by the switch; its `actual_duplex` and `synchronized`
attributes distinguish the confirmed device setting from a pending value.
Until a preference is explicitly chosen, HA only reads the actual setting.
The tuning interface is unauthenticated, single-client, and must remain
on a trusted LAN; do not expose port 8091 to the Internet. With a saved
preference, the switch remains usable if the control port is unavailable.
Do not leave a legacy synchronization automation enabled for the same camera.

### Migrating legacy packages

The IR switch, automatic button and IR state sensor replace the REST
sensor, REST command and template/script entities. IR mode is also available
as a native select. Full-duplex replaces the helper, shell command and
periodic automation. Rename the new entities or update old entity IDs in
dashboards and automations; disable conflicting legacy automations only
after the new entities have been tested. For the salon, office and entrance
packages, note the previous `input_boolean` values before disabling both
legacy duplex automations; explicitly set each new native switch to the
same value, then verify `synchronized: true`. The select's day/night/auto
options replace the YAML REST commands and `script.lsc_entree_set_ir_mode`;
use `select.select_option` in external automations. The state sensor exposes
all diagnostic fields returned by the firmware, including mode, auto_state,
release_on_light, hw_exp, trigger_hw_exp, forced_night_hw_exp, day_hw_exp,
confirm_samples and lock_ms when available. Legacy timer-based temporary
IR forcing is not in the current packages and is not introduced: the camera
already handles automatic release when light changes. Frigate entities
(detection, object counts, recordings, etc.) remain provided by Frigate,
not this integration.

## Firmware updates

The integration reads up to 50 releases from the [firmware GitHub project](https://github.com/Uzurka/LSC_AK3918AV130_cam_custom_firmware).
Only non-draft, non-prerelease numeric tags (v1.4.0 and newer) with both
exactly named release assets are offered. For example, for v1.4.0:

- `ak_rtsp_firmware_v1.4.0.squashfs` (5,242,880 bytes)
- `ak_rtsp_firmware_v1.4.0.squashfs.manifest.signed`

The integration itself is versioned independently from the firmware.
The installer downloads over HTTPS from GitHub and its explicitly allowed release asset hosts, verifies image size, magic, model, version and SHA-512,
then uploads the image and signed manifest. The camera independently
checks the Ed25519 signature with its embedded release key. Installation
is requested only after the camera confirms the staged version and
signature. It waits up to five minutes for the requested new running
version plus authenticated API responses after reboot. The OTA worker
verifies the flash before rebooting; this API does not expose its
persistent result or the raw partition digest to HA.

**Installation is manual and opt-in on each camera.** Set these keys in
the camera's existing `/etc/config/http.conf` (preserve other keys) and
restart ak_rtsp using the documented firmware procedure:

```ini
enabled=1
port=8080
ota_staging=1
ota_install=1
```

If installation stays disabled, HA still shows the release version, but
does not offer an install action. Without a signed release, the latest
version is unknown until a valid release is published. Do not attach test
firmwares under a production release's expected filenames.

The integration does not overwrite or delete an already-staged image. If
an upload/verification fails, inspect the camera's status and logs; clear
the stage manually only when no installer is running. It never retries an
ambiguous install POST. If a timeout occurs, do not immediately power-cycle
or flash again: inspect `/etc/config/ota.result` and
`/tmp/lsc-ota/install.log` on the camera. One manager per camera is recommended.

**There is no A/B partition or automatic rollback.** Maintain a stock
backup and a tested recovery method. Use stable power. Install only on
compatible hardware. Signed downgrades remain possible via the firmware
API; this initial integration offers newer production releases only.
No backups, automatic firmware updates, or install-percentage estimates
are provided.

## IP or token changes

Use Reconfigure on the integration's menu to update the IP/token without
recreating its entities. The API does not expose a hardware identifier
yet: registration prevents duplicate IP addresses, and device/entity IDs
use the config entry ID. Make sure a changed IP points to the same camera.
Authentication failures trigger Home Assistant's reauthentication flow.

## Development

The protocol tests run without Home Assistant:
```bash
python3 -m pip install aiohttp
python3 -m unittest discover -s tests -v
```

The test camera simulates the v1.4 REST contract, including rejected
authorization, binary upload, compact JSON install confirmation, and
signature refusal. The integration itself must also be tested on a real
Home Assistant installation before production use.

This project is independent of Action, LSC Smart Connect and Home Assistant.
