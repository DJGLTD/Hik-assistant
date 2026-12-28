# Hik Assistant

Home Assistant integration for Hikvision NVRs and IP cameras, based on [Hikvision Next](https://github.com/maciej-or/hikvision_next). Hik Assistant uses the `hik_assistant` domain. [Hikvision Next](https://github.com/maciej-or/hikvision_next) uses `hikvision_next`. Both can be installed on the same Home Assistant instance, including for the same recorder.

## Installation

Add this repository as a custom **Integration** repository in HACS, install Hik Assistant and restart Home Assistant. For manual installation, copy `custom_components/hik_assistant/` into your Home Assistant configuration directory. Install Hikvision Next separately if desired. Add each integration under Settings, Devices & services.

Each integration has its own devices, entities, services, events and storage. Hik Assistant adds a **Hik Assistant** sidebar panel. Device names may be similar, so check the integration shown in Settings when selecting entities.

### Existing Hik Assistant installations using the old domain

Releases before 1.6.0 used `hikvision_next`, the same domain as upstream. Home Assistant cannot identify which legacy entries belong to which fork. Select only the entries you intend to move.

1. Make a full Home Assistant backup and stop Home Assistant Core.
2. Obtain `scripts/migrate_legacy.py` from this release and run it on the machine containing the Home Assistant configuration. Replace the example path and entry ID below.

```sh
python3 migrate_legacy.py --config-dir /config --list
python3 migrate_legacy.py --config-dir /config --entry-id ENTRY_ID
python3 migrate_legacy.py --config-dir /config --entry-id ENTRY_ID --apply --ha-stopped
```

The second command is a dry run. Repeat `--entry-id` for multiple entries. The script backs up changed files in a private `hik-assistant-migration-backup-*` directory and preserves entry and entity IDs. It refuses ambiguous shared devices or conflicting IDs. Keep the backup secure because configuration files contain credentials. The migration disables Hik Assistant's automatic alarm destination management.

Install the new `hik_assistant` directory, then install upstream in `custom_components/hikvision_next` if wanted. Restart Core. Review automations using old `hikvision_next` services or events and change those intended for Hik Assistant to `hik_assistant`. Existing entity IDs are retained by the migration.

To roll back, stop Core and restore the full Home Assistant backup. The migration backup also contains the original changed files. Remove newly created Hik Assistant storage files only when restoring the corresponding pre-migration state.

### Shared recorder settings

A recorder normally has one surveillance alarm destination. Hik Assistant leaves an existing destination untouched and only manages an unused destination when explicitly enabled. Upstream can overwrite or clear that destination if its own management is enabled. Configure **only one integration** to manage it for a given recorder. Only the integration receiving those pushes gets push notifications. Hik Assistant can also receive line crossing and intrusion events through its read-only alert stream. Searches, playback and live viewing can still be used by both, subject to recorder support and available stream capacity.

To transfer alarm delivery to Hik Assistant, first disable destination management in the other integration. Clear the old destination in the recorder's settings, then enable alarm destination management in Hik Assistant's configuration and reload the entry. A Home Assistant repair warning appears if Hik Assistant finds an occupied destination.

PTZ, detection switches, alarm outputs and recorder-wide plate lists change the physical recorder or camera. Changes made through either integration affect the same hardware. Avoid conflicting automations and account for simultaneous stream and API load.

See [UPSTREAM.md](UPSTREAM.md) for the original documentation.

## Versioning

Each component ranges from 0 to 9. Patch increments carry into the next component, so `1.2.9` becomes `1.3.0` and `1.9.9` becomes `2.0.0`. The sequence ends at `9.9.9` and never wraps. There are 1,000 combinations including `0.0.0`.

Use `python scripts/version.py bump` to increment the patch, or pass `minor` or `major` to increment that component and reset the lower ones. Run `python scripts/version.py check` to validate the manifest. Release tags must match the manifest exactly, for example `v1.1.2`. CI enforces both rules.

Add the integration under Settings → Devices & services. The **Hik Assistant** sidebar opens the explorer. The NVR must have ISAPI enabled and the configured account must have the relevant search, playback and live-view permissions. Device capabilities and firmware vary.

## Live viewing

Use **Live grid** on a recorder or the grid button in the viewer to open 1, 2, 4, 8, 9, 12 or 16 cameras per page. The grid requests the secondary stream where available. Each visible tile consumes a stream, so larger layouts can increase recorder and Home Assistant load.

Choose **New group** to save cameras from one or more recorders for your Home Assistant user in this browser. Select the group and press **Group live grid** to open the permitted feeds together. A pair stacks on portrait phones. **Large tiles** changes preview size. Groups never grant access.

Open **Notifications** and choose **Today** or a date for the hourly activity chart. Use **All hours** to narrow the list to an hour. **Load more events** fetches the next pages. Counts describe loaded events in browser local time and show a partial-results warning when pages are outstanding or cameras fail.

In the single viewer, select **Digital zoom** or double-click the picture. Drag to pan and pinch or use the zoom buttons to change magnification up to 8×. This only moves the picture on your screen. **Record video** saves a silent clip to your browser on supported devices. Stop capture manually or let it finish after 60 seconds or approximately 32 MiB. Treat downloaded media as private.

See the [Hik-Connect feature comparison and test results](docs/hik-connect-function-review.md).

### Talk, export and local gallery

- **Talk** requires both live and talk permissions. Administrators have both. In Settings, grant **Talk through speaker** separately for onsite and remote use. Use HTTPS and allow microphone access. **Start live talk** transmits immediately for up to a minute. Stop manually or close the dialog. Unmute the live viewer to hear the camera. Alternatively, **Record voice message** captures up to ten seconds and waits for confirmation. Closing before sending discards the message.
- Talkback requires a compatible 8 kHz G.711 A-law or μ-law output. A directly connected camera can use its matching audio channel. A recorder must explicitly map the output to the requested video input. Recorder-wide speakers are never selected by guessing a channel number. Live mode also needs streaming HTTP upload support. Device acceptance does not prove audible output.
- **Playback → Download recording** uses the playhead to prefill editable local start and end times. Select 1–120 seconds inside a single recorded segment. The authenticated export requires playback access, runs one at a time and produces a compatibility MP4 up to 960 pixels wide and 48 MiB. Clear audio is included when decodable. Keep the window open while it processes. A slow reverse proxy may time out.
- Open **Local gallery** from the cameras header to opt into saving future snapshots, manual captures and exports on this browser. Copies are stored in IndexedDB by HA user. The oldest are removed above 50 files or 128 MiB. This is local browser storage, with no separate encryption or sync. Copies survive logout and changes in permissions. Avoid shared browsers. Deleting a gallery item leaves downloads and recorder originals untouched.

HLS viewers attempt to catch up when playback falls substantially behind the playlist edge. The displayed delay measures distance from that edge, which may already lag the recorder. Compare the camera's on-screen clock with the recorder view to measure end-to-end delay. WebRTC is preferred when available.

## Explorer

### AK Access Control event links

When [AK Access Control](https://github.com/DJGLTD/AK_Access_ctrl) is configured in the same Home Assistant instance, open **Hik Assistant → Search, ANPR and settings → AK Access Control links**. Load access links, add a device and camera pair, and optionally restrict it by event category, type or outcome. Outcomes include granted or denied access and call direction when AK reports them. Events without a recognized outcome match **All outcomes**. **Test pairing** previews the latest matching event and its recorded image without saving the link. Save the links when satisfied. Add multiple pairs to associate a gate with several cameras.

Linked events appear in the camera's event history and as orange markers and a browsable list on its recording timeline. Select an event to review its recording. The integration attempts to save a recorded JPEG for new linked events after the NVR indexes them. Images appear in the list when available. Older events can be retrieved on demand while their recordings remain available. A missing recording, unsupported playback or unavailable FFmpeg can prevent image retrieval. The recorder may return a nearby keyframe.

Viewers with camera playback permission can see the operator when Akuvox supplies a display name on that event. Paired names follow the linked event retention period. The integration skips numeric identifiers and credential values. It never infers an operator from a nearby call or another event. Existing rows can gain names while the source history is still available.

New paired access events are checked every five seconds independently of background image backfill. AK call and non-key access signals also trigger an immediate history refresh, with short retries for events still being recorded. Other event types continue to use the periodic check. Slow recorder exports therefore do not delay forwarding new events to the presence notification workflow.

Hik Assistant retains up to 5,000 paired event summaries for 30 days, including across Home Assistant restarts. Removing a link immediately hides its events from that camera. Recorded images have a separate bounded cache.

The bridge reads AK's retained Home Assistant event history and requires an AK version that provides its `access_history` store. Event availability follows AK's retention settings. The dashboards remain independent and no access credentials or raw access logs are copied into Hik Assistant. Viewing camera event history, retained notification images and linked access events requires the camera's `playback` permission. Local and remote rules also apply to image requests. Searching a recorded image for similar targets also requires `acusearch`. Only administrators can change links.

Recorded JPEGs are stored locally in Home Assistant, bounded to 100 images and 32 MiB of encoded data. Background capture checks every five seconds after a 15-second indexing delay and limits concurrent recorder requests. The live viewer checks for linked events every ten seconds and refreshes recorder events each minute. Removing a link stops future capture and hides its events. Previously captured images remain in the bounded cache until evicted.

The sidebar opens a camera grid grouped by recorder. Tiles show authenticated JPEG previews refreshed hourly, with the capture time displayed. Select a tile for live video, rotation, fullscreen, snapshots, event review and the recording timeline. Cameras that report PTZ support expose directional, zoom and preset controls to users with the separate `ptz` permission. Pinch to zoom digitally, then drag the image with one finger or a mouse. To move the physical camera, drag the joystick or hold an arrow key. Drag farther for faster movement, including diagonals. Release requests a stop immediately. Home Assistant also requests a stop after 400 ms without renewals. An outstanding recorder request or connection fault can delay or prevent the physical stop. Live LL-HLS follows the stream edge whether or not PTZ is open. PTZ requires the recorder account to have control rights.

If live video fails to start, the viewer retries with browser-compatible H.264. If video remains unavailable, the viewer reports the failure. Use Live view or Stream format to retry.

Preview images are cached in Home Assistant memory and refreshed on startup and hourly. Live viewing and previews require `live` access. Event history requires `playback` access. Open **Notifications** to filter recent events by camera, local date and event type. For full history, open the individual camera. Use **Smart Search** for intelligent search and ANPR, and **Settings** for access.

For a regular Home Assistant dashboard, add a **Hik Assistant Camera** card in the card picker and select a permitted camera. The card plays live video while visible and opens the full Hik Assistant viewer when selected. It closes the stream when offscreen and rechecks access every minute. Select Hourly preview in the card editor to use the cached still image instead. YAML dashboards can also use:

```yaml
type: custom:hik-assistant-camera
entity: camera.your_hik_camera
show_title: false
show_status: false
```

Under **Appearance**, switch off **Show title** to remove the entire footer or enter a custom title. Clear the title field to use the camera name alone. Switch off **Show stream badge** for unobstructed video, or disable just **Show HLS delay estimate** (`show_delay: false`). These options default to on. With restricted cameras, select the recorder and camera in the visual editor instead of supplying an entity ID.

Spread two fingers on the live video to zoom up to 8× and drag to pan. Pinch back to 1× to resume camera swiping. Tap a zoomed dashboard or grid tile to reset it.

The HLS estimate measures the player's distance from the latest stream data. It excludes any delay before the recorder delivers video. The panel and cards target 1.65 low-latency HLS parts with a 300 ms minimum, requesting approximately 133 ms parts on supported Hik Assistant live workers. The full segment window stays unchanged for long keyframe intervals. Longer parts, full segments and buffering can increase this delay. The cards play independently.

Add `mode: preview` for an hourly still image. Live video is the default. Automatic quality prefers the enabled substream for smoother playback. HEVC sources are converted to H.264 for browser playback. Set `quality: main` to use the main stream. Each visible live card uses a stream.

The live card monitors playback time and decoded frame counts where the browser exposes them. If playback stalls, it closes the session and reconnects. Hourly preview mode remains a still image.

The custom card is loaded automatically with the integration. It prefers Home Assistant's WebRTC player when go2rtc and the camera support it, then falls back to low-latency HLS. Native Home Assistant camera cards, device previews and the more-info player also use the camera integration. Select the camera entity in a Picture Entity card and set its camera view to Live for continuous video. H.265 streams are converted to H.264 for browser playback using Home Assistant's FFmpeg integration. The native stream tolerates recoverable HEVC startup errors and stops if video conversion fails.

* Smart Search covers all authorised cameras on the selected recorder by default. Choose a time range of up to seven days and use **Filter cameras** to narrow the results. Use **AcuSeek status** or **AcuSearch status** to inspect the recorder's reported engines per camera. AcuSeek also reports its version, consent, advertised search limits and whether each selected camera appears in the recorder's text-search channel list when available. A reported version or channel listing does not establish that the search model is ready. An empty NVR engine list can indicate camera-side AI and does not establish whether search is supported.
* **Find event images** lists indexed events for each selected camera with playback access. Select a frame, choose a target type and drag a rectangle to search for similar targets. This requires both playback and AcuSearch permission on the source camera, and Home Assistant's FFmpeg integration.
* AcuSeek submits a text task and polls its status for up to five minutes. When a recorder limits the number of channels in one request, the panel searches in batches. **Search similar** uses the recorder's asynchronous face, person or vehicle search task. The panel shows elapsed time and offers cancellation while searches run. The integration releases recorder tasks on completion, cancellation or expiry. Frames extracted from recordings use multipart image uploads. Availability depends on the recorder's search engines. Each selected camera requires the corresponding permission, which is checked again when results are retrieved.
* Set the minimum similarity for AcuSeek and AcuSearch. **AcuSeek status** also loads the languages advertised by the recorder. Choose **Load recorder examples** to use its localized example terms. The panel sends the recorder's example key for translated searches. Search result cards offer event playback and live view when the timestamp and permissions are available.

Background searches retain a bounded set of completed results for polling. Completed searches no longer occupy running-search slots. Unloading a recorder cancels searches using it, including searches with a source image from that recorder, and waits for recorder task cleanup.
* Intelligent, event and ANPR searches support Today, 3 Days, 7 Days and custom ranges up to seven days. Recording searches retain a 24-hour limit. The recorder may impose its own limits.
* ANPR searches the recorder's event index, with a channel-history fallback and incoming alerts. Use **Load more detections** to continue through the recorder's results, including when a plate filter has no matches on the first page. Duplicate plate detections at the same timestamp are merged. Review cards can open the matching recording or live camera when the user has permission. Review labels are saved in Home Assistant and broadcast as `hik_assistant_plate_mark` in real time. Administrators can explicitly update the recorder-wide allowlist or blocklist. The update preserves the exported list, checks for concurrent changes and verifies the import. Recorder lists can affect connected access-control rules. Incoming history retains the most recent 5,000 alerts.
* Recordings search offers playback through Home Assistant's stream component. Custom live cards prefer WebRTC and fall back to authenticated, user-bound HLS. WebRTC uses the Home Assistant camera entity's access controls and reports viewing activity to Hik Assistant.
* The **Browser-compatible H.264** option converts HEVC live video and recordings through Home Assistant's FFmpeg. Recordings are converted regardless of the reported codec. Conversion uses CPU, limits width to 1280 pixels and omits audio. Turn it off when your browser supports the source codec.
* The activity screen records explorer searches, marks, viewing starts, pauses, resumes and ends. Successful camera thumbnail requests are recorded as preview requests, at most once per user and camera every five minutes. A thumbnail request does not establish that someone watched live video. Enter a purpose of access to include it in the audit history. Current viewers refresh every ten seconds. Administrators can filter, page through and export retained activity. Retention defaults to 10,000 records and can be set from 1,000 to 100,000 in access settings. Viewing duration excludes reported pauses and depends on browser playback reports. **Stop viewing** closes the stream session.

**Preview limitations** The supplied DS-7732NXI-I4/16P/VPro accepts video and ANPR event searches. A 24-hour ANPR query returned no matches. Its exported XLS template was tested in memory, and the write path was tested against a simulated recorder. A live list import has yet to be verified. An AcuSeek submission returned HTTP 500 `deviceError` with a model-data error, even with consent reported as authorized and the channel engines reported as analyzing. Those states do not confirm that the required search model is available. An AcuSearch request using the recorder web client's whole-image rectangle reached the analysis engine and returned a target-info timeout. Search task completion and encrypted video still need validation with matching events and the stream verification code. Clear HEVC live and recorded video decoded through the relay. Image previews depend on device-provided paths. Intelligent searches examine up to 5,000 results.

## Automation actions

Home Assistant exposes administrator-only actions for ANPR, AcuSeek, AcuSearch and plate review. Searches return response data for use in scripts and automations. The recorder account needs the same search permissions as the explorer.

* `hik_assistant.search_plates` accepts a config entry, channel, timezone-aware start and end, and an optional plate filter. Pass the returned `next_page` as `page` to continue with the same search parameters.
* `hik_assistant.search_acuseek` accepts channels, a text query, a time range, language and similarity.
* `hik_assistant.search_acusearch` accepts a source channel and event time, target channels, target type, a time range and an optional rectangle in 0–1000 coordinates.
* `hik_assistant.mark_plate` saves a review label. Setting `nvr_list` to `allow` or `block` updates the recorder-wide list by default. Set `nvr_scope` to `channel` to update the selected camera list on supported devices. List changes may affect connected access control. Omit `nvr_list` for a Home Assistant review label only.

For example, a script can collect a page of plate detections with `response_variable`.

```yaml
action: hik_assistant.search_plates
data:
  config_entry_id: YOUR_CONFIG_ENTRY_ID
  channel: 1
  start: "2026-01-01T12:00:00Z"
  end: "2026-01-01T13:00:00Z"
  plate: ABC
response_variable: plate_results
```

Automations without a user context are logged as Home Assistant automation activity. Search responses contain result metadata and omit recorder image URLs.

## Access policy

In ANPR review, administrators can select **Save mark and update NVR** to save a review label after the recorder verifies the selected allowlist or blocklist update. The confirmation identifies the plate and list. Other open review screens refresh their labels when a mark changes. If verification fails, check the recorder list before retrying.

Under **Smart Search → Recorder plate list**, administrators can review the recorder's current allowlist and blocklist. Enter a plate number to filter the review, or leave it empty to browse. Selecting a result fills the edit fields without updating the recorder.

The **Plate list scope** selector controls both review and updates. Choose the selected camera's plate list or the recorder-wide list. Channel updates require a supported, readable plate-list export on that channel. The integration preserves the exported rows, checks for concurrent edits and verifies the import. A failed channel update never falls back to the recorder-wide list.

The recorded-image search was also tested against the supplied recorder using an indexed target. It returned a permission error for the configured account. Check the recorder account's intelligent search and channel permissions before retrying. The pairing preview retrieved a recorded image for a real retained AK event during testing. The device-to-camera mapping remains yours to select and save.

Administrators receive full access automatically. Other users see no cameras until an administrator opens **Search, ANPR and settings → Access and activity**, loads settings, selects a Home Assistant user and camera, and grants individual onsite or remote permissions. Save the policy after making changes. Unlisted cameras remain unavailable. The JSON editor also accepts the config entry ID and channel number together as the key.

Saving a policy rechecks active Hik Assistant sessions and background searches against their original connection scope. Revoked searches are cancelled and integration-managed streams are stopped. Native Home Assistant players close on their next failed heartbeat, typically within ten seconds. Native camera access outside the panel remains subject to the Home Assistant camera access settings described below.

Stream startup rechecks permissions after recorder preparation. A denied heartbeat immediately closes the associated Hik Assistant session and records the revocation in activity history.

```json
{
  "local_networks": ["192.168.1.0/24"],
  "users": {
    "HOME_ASSISTANT_USER_ID": {
      "CONFIG_ENTRY_ID:1": {
        "local": ["live", "playback", "ptz", "anpr", "mark", "acusearch", "acuseek"],
        "remote": ["live"]
      }
    }
  }
}
```


When standard entities are enabled, native cameras are available in the Home Assistant entity picker. The integration restores camera visibility once for entities it previously hid and preserves user-hidden entities. Native previews and streams use Home Assistant's standard camera access and are outside the Hik Assistant access policy and activity log. Anyone with Home Assistant camera access may be able to view these feeds.

New installations restrict camera access to Hik Assistant by default. For existing installations, open **Hik Assistant → Settings → Access and activity → Load settings and activity**, then select **Restrict to Hik Assistant** for each recorder. The integration reloads after confirmation and stops loading its native camera and image entities. Use the Hik Assistant sidebar or **Hik Assistant camera** custom card to view feeds. Existing standard camera cards may become unavailable. Restore standard entities from the same screen or the recorder's integration options if needed. This setting does not restrict direct recorder access or entities provided by other integrations.

To enforce the per-user policy across Hik Assistant recorders, enable **Enforce Hik Assistant access on all recorders** and save. Confirm the listed integrations to remove their native camera and image entities. Enforcement also applies when a recorder is set up again. Disable and save enforcement before restoring standard entities. Restoring them gives Home Assistant camera access outside the Hik Assistant policy and audit log.

Local access in Hik Assistant uses the HTTP peer address. Home Assistant Cloud requests and requests carrying forwarding headers are treated as remote even when the proxy is on the local network. In Settings, enter reverse proxy addresses under **Proxy networks excluded from onsite access** to classify them as remote even if they strip forwarding headers. Configure trusted proxies correctly. Direct NVR access remains outside this policy. Activity records panel sessions and searches. Protect the stored audit history, which includes search text and plate labels.

## Presence notifications

Notification capture tasks are cancelled when their recorder integration unloads. A delayed image update preserves an already prepared video attachment. Presence and notification settings are checked again before each delivery.

Alerts for the same camera and timestamp share an in-progress video export. The export stops when no notifications are waiting for it.

Camera alerts are grouped on the phone, with an individual notification tag per event so each playback link remains available. The notification includes the event time and labels a fallback image as a current snapshot.

The Companion app and operating system determine the long-press interface. Expand the notification and choose **Play event** to open playback or **Live view** for the camera. **Prepare recorded event playback when available** defaults to enabled in Configure. Screenshot and clip preparation run together, updating the same notification as each becomes available. The screenshot remains the default attachment and the playback action opens the clip. Enable **Use video as the notification attachment (Android)** to display the clip as an attachment on supported devices; video replaces the image attachment. See the [Companion attachment guide](https://companion.home-assistant.io/docs/notifications/notification-attachments/). Clips are retained in Home Assistant storage for up to 48 hours, including across restarts, with a total limit of 32 MB and 64 clips. Older clips may be evicted sooner. Viewing a clip requires playback permission for that camera.

Clip export can delay an alert by up to 25 seconds. If export fails or the recording is not ready, the notification uses the usual image fallback. Clips are held in memory for up to one hour and are removed on restart or earlier when the 32 MiB cache fills. Clip requests require the same camera playback permission and network access as recorded footage. The Home Assistant URL must be reachable from the phone.

Open the integration's Configure dialog. Select presence entities and one or more notification services, such as `notify.mobile_app_phone`. Existing single-service settings are retained until you change them. Notifications are sent when every selected entity is away. Unknown or unavailable presence suppresses notifications. A selected binary sensor must be off to count as away. Enable Notify Surveillance Center on the NVR for relevant events.

Optionally select notification cameras and event types in Configure. An empty selection includes all cameras or event types respectively. The repeat alert cooldown defaults to 30 seconds per camera, event type and detection target. Set it to zero to receive every alert. Mobile notifications include an Android image and an iOS JPEG attachment when a snapshot is available.

Cooldown is tracked separately for each notification service. If one service fails, a subsequent alert can retry that recipient while successful recipients remain within their cooldown.

Paired AK Access Control events also use presence notifications. Select **Paired access events** in the event filter, or leave the filter empty to include them. Newly paired links and integration restarts do not replay historical alerts. Access notifications open the paired camera at the event time and use the same recorded-frame fallback as CCTV alerts.

Paired access notifications share the history worker's recorded-frame capture when
available, avoiding duplicate playback requests to the recorder.

Tapping the notification opens event playback. The notification also includes **Play event** and **Live view** actions. Event links use the recorder's timestamp, including when the panel is already open. Incoming alerts are forwarded even when the matching binary sensor is disabled. When the recorder includes a JPEG in the alert, the notification uses that event image. Otherwise it attempts to extract the frame at the event time from the matching recording, then falls back to a current camera snapshot if the recording is unavailable. Notification images are retained across restarts for up to 24 hours, with a limit of 512 images and 64 MiB of JPEG data. Older images are evicted first. Image access follows the explorer camera permissions. Alerts are checked against the configured recorder address. Mobile operating systems control long-press behavior and may expand the notification before showing actions. Notification delivery and image display depend on the mobile app and HA connectivity.

The open recorder plate-list review refreshes after Hik Assistant marks change. While the review is visible, it also checks the recorder every 60 seconds for changes made elsewhere. Unchanged lists retain their loaded pages. Changed lists return to the first page.

Recorder plate updates log the attempt and outcome, including the selected list scope. An unverified write triggers a list refresh so reviewers can check the recorder before retrying.

## Camera audio

For streams that report audio enabled, the compatibility player converts clear camera audio to AAC while copying the video when it already matches the selected format. This allows the Home Assistant stream worker to carry audio from cameras that use codecs such as G.711. Video conversion still runs when browser compatibility requires it. Audio availability depends on the selected stream and the recorder sending an audio track.

## Encrypted streams

Administrators can open **Stream diagnostics** in the Hik Assistant dashboard to check the NVR's reported encryption setting, whether a verification code is configured for the selected camera, and any recorded relay failure. The check never displays verification codes. The NVR setting may differ from a directly connected camera's setting.

Use **Test video** beside an enabled stream to check whether FFmpeg can decode three frames through an isolated relay. The test ends after 30 seconds and does not retain footage. A successful result confirms video decoding for that stream at the time of the test. Audio and browser playback require separate checks.

After opening a live stream, check its audio status in Stream diagnostics. The relay reports the advertised codec and whether it observed clear or encrypted audio packets. A clear packet confirms transport only, and does not establish that the browser decoded or played sound. Encrypted audio is currently dropped.

For local troubleshooting, `python -m scripts.probe_stream_audio` accepts a JSON connection configuration on standard input. Supply credentials securely through a local process, without placing them in shell history. The optional `decode` flag checks audio decoding with FFmpeg and reports volume levels without saving media.

In the integration’s Configure dialog, enter the recorder verification code as the default. To use a different code for a camera, select **Configure a camera verification code**, choose the camera, and select **set**. Select **clear** for an unencrypted camera or **inherit** to restore the recorder default. Repeat Configure for additional cameras. The selected code applies to live video, playback and event frame extraction.

The loopback RTSP relay handles recorder authentication for live and recorded streams. In Configure, enter the NVR's stream verification code to decrypt H.264 or H.265 video. The code is stored in the Home Assistant config entry. Encrypted audio is unsupported. The relay is based on the Apache-2.0 licensed implementation in [Hikvision Bridge](https://github.com/yannik2480/hikvision_bridge), with its license included in `LICENSE-relay.txt`. HEVC protocol findings come from [Sentinel Eye](https://github.com/dsameendra/sentinel-eye), whose MIT license is in `LICENSE-hevc-reference.txt`. The bundled HLS player license is in `frontend/hls.js.LICENSE.txt`.

### Recorder search diagnostics

When AcuSeek reports a model-data error, the panel also checks the recorder-wide engine assignments. If the open-search engine reports zero linked channels, the error points to the recorder's engine settings. An analyzing state alone does not establish that a search model is available. The integration leaves recorder engine assignments and consent unchanged.

## Activity records

Viewing records share a non-secret session ID across starts, pauses, seeks and ends. End records include the reason and observed viewing duration. A missing heartbeat ends the session at the last observation, which can include authenticated stream requests. Duration reflects reported playback and cannot prove that a person watched the screen.

Search records retain the requested time range, cameras, description or plate filter, and purpose in the JSON export. The activity screen supports searching these fields. Each camera receives a record with the same search ID for a multi-camera request. The active monitor and history cover Hik Assistant activity. Standard Home Assistant entities and direct recorder access remain outside this log.

## Development

Install `requirements.test.txt` in a compatible Python environment and run `pytest`. Run `node --test tests/*.cjs` for the frontend tests. The Python suite uses simulated recorder responses. Report the NVR model, firmware and sanitized logs when reporting issues. Never post credentials, verification codes or private footage.

For a browser-only panel preview, run `python -m http.server --bind 127.0.0.1 8765` from the repository root and open `http://127.0.0.1:8765/tests/panel_harness.html`. The harness uses synthetic data and does not connect to a recorder or Home Assistant.

See [notification access](docs/notification-access.md) for push permission rules.


### Line crossing and intrusion automations

In Settings > Devices & services > Hik Assistant, open a camera and look for
**Line crossing** and **Intrusion detection** in the event domain. These record
the last alert received, even with the corresponding binary sensor disabled.
The detection switches control recorder settings. Leave them alone when
choosing an automation trigger.

Select the event entity as a state trigger. For example, replace the example
entity ID with the one shown on the camera. Exclude unavailable and missing
states to avoid firing on startup or a reload.

```yaml
triggers:
  - trigger: state
    entity_id: event.driveway_line_crossing
    not_from: ["unavailable", null]
    not_to: ["unavailable", "unknown", null]
```

The event type is `line_crossing` or `intrusion_detection`. Attributes include
`channel_id` plus region and target when supplied. Each active notification
updates the timestamp. Repeated notifications can belong to one incident.
An entity may remain unknown until its first alert. The recorder must support
and enable the rule and deliver alerts. Check Notify Surveillance Center and
the recorder login permissions if alerts are missing. The recorder diagnostic
**Smart alert feed** shows whether the read-only alert stream has delivered XML
(including heartbeats). It reconnects after temporary network failures. Reload
the integration after correcting permissions. Alerts received via this stream
only update event entities. Existing alarm pushes still drive the original
event bus, snapshots and notifications. Matching feed and push occurrences
are paired by camera, rule type, region and timestamp. This feature does not
enable rules or move the alarm destination.


### Automatic camera discovery

Hik Assistant reads the NVR inventory on startup and checks again every 24
hours while loaded. It adds new channels with stream profiles and their
Home Assistant entities without restarting Core. It also retries channels
that initially lacked profiles. Reopen the panel to refresh a camera list
that was already open. Existing per-channel permissions and panel-only
settings apply. A missing channel in one scan never deletes a camera.
Replacing a camera in an occupied channel still requires an integration reload.

### Single-camera live video

When WebRTC is unavailable, supported browsers can read continuous fragmented
MP4 through Home Assistant. The authenticated route uses one viewing session,
checks the active user and camera permission during delivery and stops when
the session ends or its heartbeat expires. H.264 video is copied and H.265
is converted to H.264 at up to 1280 pixels wide. Audio, when present, is
converted to AAC. Grids and additional viewers retain shared HLS fallback.
