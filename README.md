# Hik Assistant

Home Assistant integration for Hikvision NVRs and IP cameras, based on [Hikvision Next](https://github.com/maciej-or/hikvision_next). The original integration domain `hikvision_next` is retained so existing installations can migrate without recreating entities. See [UPSTREAM.md](UPSTREAM.md) for the original documentation.

## Installation

Add this repository as a custom **Integration** repository in HACS, install Hik Assistant and restart Home Assistant. For manual installation copy `custom_components/hikvision_next` into your Home Assistant configuration directory. Remove any competing installation of Hikvision Next first. Existing config entries use the same domain.

Add the integration under Settings → Devices & services. The **Hik Assistant** sidebar opens the explorer. The NVR must have ISAPI enabled and the configured account must have the relevant search, playback and live-view permissions. Device capabilities and firmware vary.

## Explorer

* Select a recorder and channel, then a time range of up to 24 hours.
* AcuSeek submits a text task and polls its status. Results can supply an image UUID for the experimental AcuSearch adapter.
* ANPR reviews plate results supported by the channel's traffic interface. Review labels are saved in Home Assistant and broadcast as `hikvision_next_plate_mark`. They do not modify NVR allowlists or blocklists.
* Recordings search offers playback through Home Assistant's stream component. Live view also uses HLS.
* The activity screen records explorer searches, marks and viewing sessions. It refreshes every ten seconds and retains the most recent 1,000 records.

**Preview limitations** The supplied DS-7732NXI-I4/16P/VPro advertised search capabilities. The text-task submission timed out during inspection. AcuSearch picture submission, ANPR history and playback have not been validated end to end on that recorder. Firmware may require different request fields. Image previews depend on device-provided ISAPI image paths. Only the first result page is returned. Device errors appear in the panel.

## Access policy

The explorer defaults to administrators. An administrator can load and save a JSON policy in the panel. The panel displays the current user ID. Recorder IDs appear in the recorder selector values and can be obtained from the authenticated `devices` explorer response. Use the config entry ID and channel number together as the key.

```json
{
  "local_networks": ["192.168.1.0/24"],
  "users": {
    "HOME_ASSISTANT_USER_ID": {
      "CONFIG_ENTRY_ID:1": {
        "local": ["live", "playback", "anpr", "mark", "acusearch", "acuseek"],
        "remote": ["live"]
      }
    }
  }
}
```

Unlisted administrators retain access. Other unlisted users have no explorer access. A listed user receives only the permissions specified. Local access uses the HTTP peer address as interpreted by Home Assistant. Configure trusted proxies correctly and avoid treating a proxy address as a local client.

**Security scope** These rules govern the explorer API. Home Assistant camera entities, existing services, other dashboards, direct NVR access and previously issued HLS URLs are outside this policy. HLS links are bearer URLs and streams may remain available for up to five minutes. Use Home Assistant's own user permissions, network controls and NVR accounts for broader protection. Activity measures explorer requests and browser heartbeats. It cannot identify everyone who opens a shared stream URL or accesses the NVR directly. Protect the stored audit history, which includes search text and plate labels.

## Presence notifications

Open the integration's Configure dialog. Select presence entities and enter a mobile notification service such as `notify.mobile_app_phone`. Notifications are sent when every selected entity is away. Unknown or unavailable presence suppresses notifications. A selected binary sensor must be off to count as away. Enable Notify Surveillance Center on the NVR for relevant events.

The notification includes the camera snapshot and a Review event action opening the explorer around the event time. Mobile operating systems control long-press behavior. The explorer can play the recording or switch to live view. Notification delivery and image display depend on the mobile app and HA connectivity.

## Encrypted streams

In Configure, enter the NVR's stream verification code to enable a loopback H.264 RTSP decryption relay. Set the relevant stream to H.264. The code is stored in the Home Assistant config entry. Encrypted audio and H.265 decryption are unsupported. Clear streams can continue using the default direct source. The relay is based on the Apache-2.0 licensed implementation in [Hikvision Bridge](https://github.com/yannik2480/hikvision_bridge), with its license included in `LICENSE-relay.txt`. The bundled HLS player license is in `frontend/hls.js.LICENSE.txt`.

## Development

Install `requirements.test.txt` in a compatible Python environment and run `pytest`. The upstream integration and its tests remain in place. Report the NVR model, firmware and sanitized logs when reporting issues. Never post credentials, verification codes or private footage.
