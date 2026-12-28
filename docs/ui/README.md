# Hik Assist interface

## Recorder-wide Smart Search – 3.5.2

ANPR, AcuSeek and AcuSearch start with all permitted cameras on the selected
recorder, regardless of the last live view. **Filter cameras** narrows a
search. The separate live view and plate-list camera never defines the search.
AcuSeek and AcuSearch run sequential batches within recorder and API limits.
ANPR and indexed events run up to four channel requests at a time with
per-camera paging and retry. Check the [desktop](../../tests/ui/visual/desktop/search.png)
and [mobile](../../tests/ui/visual/mobile/search.png) fixture views. Recorder
capacity and model availability require real equipment to verify.

## Bottom navigation – 3.5.1

Home opens Home Assistant Overview in viewing mode for all users. The bar
also contains Cameras, Smart Search and, for administrators, Settings.
Open a camera and select Playback to review recordings.

## Settings – 3.5.0

Camera preferences stay at the top. Use **Jump to** to move keyboard focus to
diagnostics, AK Access Control links, access and activity, live activity or
activity history. Diagnostics and pairing share a row on wide screens. On
phones, sections stack and keep the same reading order.

**Load settings and activity** opens network exclusions, retention, camera
permissions and recorder restrictions. Onsite and remote grants are independent
for live video, playback, talk, PTZ, ANPR, review labels, plate lists, AcuSearch
and AcuSeek. The advanced JSON editor updates the form and blocks saving
malformed JSON. Home Assistant still governs standard camera entities.
Live activity refreshes while Settings is visible. History can be loaded,
filtered, paged and exported without opening the policy editor.

Compare the [desktop](../../tests/ui/visual/desktop/settings.png) and
[mobile](../../tests/ui/visual/mobile/settings.png) fixture views with the
same files at v3.4.9. Run the workspace and visual Playwright specs against
the isolated Home Assistant fixture. The permission test uses a synthetic
operator and intercepts saves. Physical companion app checks and camera
latency measurements are separate from these layout tests.

## Continuous live PTZ – 3.4.3

All panel video paths initialise PTZ for an authorised camera. Movement stops
on release, loss of focus, waiting for media or a stream change. The continuous
player now targets 80 ms fragments and skips a buffered backlog over 450 ms
to about 200 ms behind the newest buffered frame. These are local buffer
targets. They exclude capture, keyframe wait, network and decoding time.
Compatible SD viewers can also receive H.265 without re-encoding.

When continuous HD loses 800 ms or more over a 2.5 second sample, the panel
stops movement and requests SD if available. Paused and hidden intervals
are excluded. Test with the isolated fixture using the Playwright filter
`PTZ joystick|continuous live|stalled HD|SD panel`. Verify physical motor
response separately with permission. The prior installed build was 3.4.1.

## HD relay on the test branch – 3.4.2

In single-camera HD, the panel advertises browser support for H.265 in MP4.
When both the camera and browser support it, the authenticated continuous
relay copies the video at source resolution and retains AAC audio conversion.
The player checks the actual codec string before appending data. A failed
continuous stream uses the existing compatibility playlist. SD, grids and
recording playback keep their existing paths.

Run the Home Assistant fixture with CAPTURE_HD=1 and the Playwright filter
`stalled HD|continuous live|SD panel`. The HD test simulates browser capability
and uses synthetic H.264 for playback. The Python live pipe test separately
remuxes and decodes synthetic H.265. Neither verifies hardware decoding.
Compare video time against elapsed time for at least 30 seconds on real HD
cameras and check source resolution, bandwidth, fallback and physical iOS.
Version 3.4.1 remains available for rollback.

## SD and dashboard startup - 3.3.7

The panel and dashboard cards now request early fragments on fresh low-latency streams for both qualities. The live relay limits FFmpeg analysis to 500 ms and its MPEG-TS reader to 350 ms unless overridden. Direct RTSP reader settings remain unchanged. Interactive recording fragments target 200 ms. Check audio on cameras with slow track discovery and monitor request volume with multiple viewers.

Run the Home Assistant browser suite with CAPTURE_SD=1 for [desktop](screenshots/sd-desktop.png), [tablet](screenshots/sd-tablet.png) and [mobile](screenshots/sd-mobile.png) examples. The synthetic SD test checks both the panel and camera card using authenticated requests. Verify actual startup, lag and recorder load separately.

## HD startup recovery - 3.3.6

The viewer allows 2.5 seconds for an HD WebRTC picture, including signalling. Audio alone does not count. The authenticated relay can use fragmented MP4 immediately on fresh LL-HLS workers. Existing workers and incompatible browsers keep the playlist route. HD relay attempts share a nine-second startup budget before the viewer requests SD where available. These are recovery thresholds, not guaranteed camera response times.

Run the isolated Home Assistant suite with CAPTURE_HD=1 to reproduce [desktop](screenshots/hd-desktop.png), [tablet](screenshots/hd-tablet.png) and [mobile](screenshots/hd-mobile.png) captures. The test deliberately stalls WebRTC and serves synthetic fragments. Validate physical iOS, recorder keyframe intervals, sustained HD decoding, CPU usage and remote network delay separately.

## Interactive recording startup - 3.3.5

Timeline release and event selection start immediately. Repeated keyboard and skip actions still coalesce for 250 ms. Interactive recording requests start at the selected whole second and seek to the fractional offset. Browsers with compatible Media Source support append authenticated fragmented MP4 parts as they arrive. The player falls back to the existing HLS URL on missing codec information, part errors or timeouts. Playback speed and the recording clock stay independent of live catch-up.

Supported LL-HLS live workers request ~133 ms parts. The shared target is 1.65 parts with a 300 ms floor and extra headroom after stalls. This increases HTTP requests per stream. Compare camera clocks on the actual network and check CPU load and stalls with the full grid open. No guaranteed maximum latency.

The isolated Home Assistant test checks authenticated part delivery, advancing playback and HLS fallback. Set `CAPTURE_EARLY=1` for [desktop](screenshots/early-desktop.png), [tablet](screenshots/early-tablet.png) and [mobile](screenshots/early-mobile.png) captures. Recorder search, RTSP negotiation, physical iOS and remote access need hardware validation.

In an isolated local run two Chromium viewers used synthetic 640x360 H.264/AAC feeds at 15 and 25 fps through Home Assistant stream workers. Sampling twice per second for 60 seconds after playback began gave 240 stream-edge readings ranging from 238 to 478 ms (median 359 ms) and no non-seeking waits. From event click or pointer release to the second presented recording frame, four measurements ranged from 590 to 710 ms using a 650 ms start offset. The test used synthetic search responses and MPEG-TS input. It excluded camera capture, recorder searches, RTSP and physical mobile networks. These are sample results, not latency guarantees.

## Pan after pinch - 3.3.4

After pinching, drag with one finger to reposition the video. Lift and drag again to continue. A mouse or pen drag also pans zoomed footage. Dragging stays inside the frame and does not send any physical PTZ commands. Pinch back to 1x for camera swipes, tap a zoomed card to reset, or use the viewer reset button.

The Playwright tests check the rendered video position in both axes, stream continuity, grid isolation and normal swipes after reset. Set `CAPTURE_PAN=1` for synthetic [desktop](screenshots/pan-desktop.png), [tablet](screenshots/pan-tablet.png) and [mobile](screenshots/pan-mobile.png) captures. Physical companion app validation remains outstanding.

## Live latency - 3.3.3

WebRTC remains the first choice. Local ICE candidates no longer block processing of the answer. The receiver checks for persistent stalls or excessive jitter buffer delay every two seconds.

The viewer, live grid and dashboard cards share one LL-HLS policy. Each stream aims for 1.5 parts with a 450 ms floor. Supported live workers request 200 ms parts, which increases playlist and part requests per camera. Check recorder and HA load with multiple feeds. On incoming media, buffered corrections are limited to one every three seconds and leave at least 300 ms available. A stall adds headroom that shrinks after ten stable seconds. Standard HLS retains a larger safety buffer. Recording playback is unchanged.

The HLS badge reports estimated stream edge distance, bounded below by the buffered video ahead. Compare the camera clock with a synchronised local clock for end-to-end timing. Validate each transport on LAN and mobile data with physical cameras.

## PTZ joystick · 3.3.2

Drag from the centre or hold an arrow key. Drag distance sets speed and both axes can move together. Release, cancellation, focus loss and leaving the viewer request a stop immediately. Ordered commands belong to one live session. The server expires movement after 400 ms without a renewal. A stop waits behind any in-flight recorder command (one second timeout) and retries once on failure. A disconnected recorder cannot be guaranteed to stop. The central dead zone prevents accidental taps. Optical zoom and presets remain separate.

The fixture intercepts PTZ actions. Physical motion and companion app validation remain outstanding.

Set `CAPTURE_PTZ=1` to regenerate the [desktop](screenshots/joystick-desktop.png), [tablet](screenshots/joystick-tablet.png) and [phone](screenshots/joystick-mobile.png) previews.

## Direct video zoom · 3.3.0

Spread two fingers over the detail you want to inspect. Drag to pan up to 8× digital magnification. Pinch back to 1× to resume camera swipes. In the viewer, the × button resets magnification. On dashboard and grid cards, tap the zoomed image to reset it. Each tile has its own zoom. This does not move the physical camera or reopen its stream.

Synthetic fixture examples show [desktop](screenshots/pinch-desktop.png), [tablet](screenshots/pinch-tablet.png) and [mobile](screenshots/pinch-mobile.png). The Chromium tests use touch input on the live viewer, immersive viewer, grid and dashboard. Native companion app gestures still require physical-device validation.

## Event review and live video · 3.2.8

Timeline marker requests carry the current viewing token during playback. Before a session starts, the timeline uses the authorised event search. Event rows start loading after 250 ms or as soon as video starts. Viewer thumbnails prefetch within 400 pixels of the viewport and pending viewer image requests are cancelled on camera changes.

The optional actor label appears only when supplied by the event source. Synthetic examples show [desktop](screenshots/actor-desktop.png), [tablet](screenshots/actor-tablet.png) and [mobile](screenshots/actor-mobile.png). The fixture supplies the display name. A DTMF event alone does not identify an operator.

Run the Playwright workspace tests with the isolated Home Assistant fixture. Set `CAPTURE_ACTOR=1` to refresh the examples. Run `python -m scripts.benchmark_playback` for time to master playlist. This excludes recorder search and browser decoding. Validate cold start, sustained delay and stalls against hardware separately.

## Personal camera groups and activity · 3.2.4

Personal groups filter existing tiles and reuse their previews. Live tiles are keyed by recorder and channel so identical channel numbers stay distinct. A two-way split stacks in portrait on small phones. The notifications chart bins loaded events by local hour and recalculates for the selected event type. The hour selector provides keyboard access to the chart values.

| Synthetic fixture | Desktop | Mobile |
|---|---|---|
| Group with large previews | [Desktop](screenshots/groups-desktop.png) | [Mobile](screenshots/groups-mobile.png) |
| Daily summary | [Desktop](screenshots/daily-desktop.png) | [Mobile](screenshots/daily-mobile.png) |

## Camera media tools in 3.2.3

The gallery icon belongs to the cameras header. Talk is a live-view action and range download belongs to the recording timeline. Each uses a native modal dialog with an explicit close action. The test fixture uses synthetic video, a silent microphone stream and intercepted speaker commands.

| Screen | Desktop | Mobile |
|---|---|---|
| Talk confirmation | [Desktop](screenshots/talk-desktop.png) | [Mobile](screenshots/talk-mobile.png) |
| Recording export | [Desktop](screenshots/export-desktop.png) | [Mobile](screenshots/export-mobile.png) |
| Local gallery | [Desktop](screenshots/gallery-desktop.png) | [Mobile](screenshots/gallery-mobile.png) |

## Camera workspace in 3.2.1

The camera page offers grid and list layouts and collapsible recorders. Swipe horizontally across live video to switch between permitted cameras on the same recorder. The gesture is disabled in immersive mode and when the timeline is open. Returning to live video resets the recording date and position. Short portrait screens use a compact navigation bar during review.

The bell opens Notifications. It requests the first page of the last hour for each camera with playback permission, two cameras at a time, and displays up to 100 recent events. Refresh repeats the search. Open an event to review its recording. The per-camera view retains the longer history. Read indicators are local to the displayed rows.

| Synthetic Home Assistant captures | Desktop | Mobile |
| --- | --- | --- |
| Cameras | [Overview](screenshots/connect-home-desktop.png) | [Overview](screenshots/connect-home-mobile.png) |
| Live | [Viewer](screenshots/connect-viewer-desktop.png) | [Viewer](screenshots/connect-viewer-mobile.png) |
| Timeline | [Review](screenshots/connect-review-desktop.png) | [Review](screenshots/connect-review-mobile.png) |
| Notifications | [Events](screenshots/connect-notifications-desktop.png) | [Events](screenshots/connect-notifications-mobile.png) |

Run the Playwright test matching `recorder layouts` to verify the new flows. Physical Companion app gestures, live recorder latency and delivery of native push messages require separate device testing.

When camera JPEG endpoints fail, previews can recover a still from the authenticated live stream. Concurrent requests share extraction, with two FFmpeg workers at most and a short retry cooldown. This requires a working stream and Home Assistant FFmpeg. Hardware latency remains dependent on the recorder.

The built-in WebRTC player starts signalling as soon as the authorized live session opens. The panel and camera cards skip the generic Home Assistant capability request for this player. The generic player still checks capabilities, and signalling failures retain the compatibility fallback. Actual startup time depends on the recorder and network.

The panel uses Home Assistant's sidebar, authentication and theme variables. The interface remains a native custom element with a shadow root and uses the existing explorer API. Camera cards share the existing live player and permission checks.

Simultaneous cards for the same camera share an in-flight camera resolution request within the same Home Assistant connection and user. Completed responses are discarded so subsequent requests recheck access.

## Design system

Recording segments load in pages as the timeline opens. The first page remains usable while later pages load. Failed pages can be retried, and seeking into an unloaded portion checks the recorder directly.

Playback continues into the next recording when it covers the boundary. A gap ends playback and leaves the timeline available for seeking.

Camera tile hover, keyboard focus and touch prepare the browser player when data saving is off. Opening a camera prioritizes the live session. Event history starts on the first video frame or after 1.2 seconds if the stream is still connecting. Closing the viewer cancels the pending start.

Visible camera previews refresh on a shared timer. When the recorder is refreshing a stale preview, the panel checks again after about one second. Hidden grids cancel preview requests and stop scheduling refreshes. Preview failures retain their backoff.

Synthetic camera overview renders are available for [desktop](screenshots/ha-preview-speed-desktop.png) and [mobile](screenshots/ha-preview-speed-mobile.png).

ANPR searches ending near the present receive new detections above the existing results. Updates preserve loaded pages and unsaved review labels. The panel retries briefly when recorder indexing lags and stops pending requests when leaving the search. Historical searches remain fixed to their selected range.

Live updates first request retained incoming alerts without waiting for the recorder index. Indexed results can add a missing preview to the existing card. Synthetic live alert renders are available for [desktop](screenshots/ha-live-anpr-desktop.png) and [mobile](screenshots/ha-live-anpr-mobile.png). Actual alert delivery depends on recorder notification settings.

Startup screenshots use synthetic footage [on desktop](screenshots/ha-startup-desktop.png) and [on mobile](screenshots/ha-startup-mobile.png). Real recorder startup latency depends on the camera, network and stream configuration.

The workspace uses a quiet surface hierarchy and keeps camera footage prominent. The panel defines `--hik-bg`, `--hik-surface`, `--hik-raised`, `--hik-text`, `--hik-muted`, `--hik-line`, `--hik-accent` and `--hik-soft` from Home Assistant theme colors. The teal brand mark and selected controls provide a consistent visual anchor.

The navigation stays at the bottom of the panel viewport, with space for the mobile safe area. Administrators can open their default Home Assistant dashboard using Edit. Storage-mode dashboards open in edit mode when supported by Home Assistant.

Roboto with system fallbacks, compact headings, rounded surfaces and a consistent outlined SVG icon set establish the hierarchy. Controls have accessible names, keyboard focus styles and responsive touch layouts. The camera overview groups previews by recorder. Single view places controls below footage, and the grid retains camera selection and paging.

The recording timeline keeps its red playhead fixed at the horizontal centre of the workspace. Drag right to move backwards in time or left to move forwards, then release to seek. Dragging can begin on an event marker. Seeks within the current playback buffer move the video immediately without opening another recorder session. Buffered seeks are recorded in the activity log after the server verifies the session owner, playback permission and time range. Pinch in any direction, use the zoom buttons, or use the mouse wheel to change the time scale. Drag updates are rendered once per animation frame. Arrow keys seek and plus/minus zoom. Recording and event types use distinct colors with a text legend. PTZ is available in supported live views and hidden while reviewing recordings.

Playback controls share one row with 10-second back and forward buttons, play/pause and playback speed. Timeline ticks adapt to the available width.

The dashboard builds administrator settings on first opening. During timeline dragging, a cached layer moves with the pointer and is rebuilt as the visible range changes. Dense event markers of the same type within 12 screen pixels are grouped, with the event count shown in the marker label. Zoom in to separate events.

Timeline event pages load progressively while the timeline remains open. The recording track remains usable during loading. Failed later pages can be retried without repeating the recording search. Timeline requests return marker metadata without generating image previews.

The camera event list retains existing rows and thumbnails when new events arrive. Unchanged refreshes skip DOM updates. Camera capability requests are shared for the same Home Assistant connection and entity state for up to one minute, reducing repeat requests when switching cameras. Access checks still run when opening each stream.

Camera discovery starts while the panel is being constructed. The recorder API resolves the connection scope once per discovery request and evaluates each camera's permissions once. Failed preview requests retry with bounded backoff when the camera is near the viewport. The grid refreshes immediately when the app becomes visible again.

A local synthetic benchmark of permission processing for 64 cameras and a non-admin user took approximately 4.0 ms per discovery pass before this change and 0.03 ms afterwards. This measures policy processing alone and excludes network and recorder time.

Activity history reads only the requested slice when unfiltered. Filtered searches run outside the Home Assistant event loop and retain only the requested page in memory. Switching pages or filters cancels the previous browser request and prevents stale results from replacing the current page.

Recent events are inserted at the top without sorting or reconciling the retained history when their timestamps permit it. Event polling pauses while the page is hidden and refreshes on return. Multi-camera state updates are coalesced per animation frame. Native live sessions and player loading start in parallel, with capability checks running as soon as the session opens.

Incoming camera alerts refresh the open camera's history after a short delay. Bursts share one refresh, with at least three seconds between alert-triggered requests. The periodic refresh remains available when alerts are missed or recorder indexing is delayed.

In one isolated desktop Chromium run with 1,000 synthetic history rows, inserting one new event took 0.2 ms of synchronous work. A subsequent full history reconciliation took 0.8 ms. These figures exclude painting, network and recorder time and are not device latency measurements.

AcuSeek status shows the requesting user's latest search outcome per camera. The outcome is kept in memory until the integration restarts or the bounded cache evicts it. Search descriptions are excluded from this status cache. An engine reporting that it is analyzing does not establish that its search model is available.

In a local desktop Chromium fixture with 10,000 synthetic events, 30 synchronous cached updates took about 0.3 ms versus 35.7 ms with forced layer rebuilds. This excludes browser painting, network and recorder latency.

Camera previews load near the viewport with up to four concurrent browser requests. Requested previews refresh after 60 seconds, with two concurrent recorder captures shared across viewers. Existing previews remain available during refresh and retain their capture timestamps. Cameras outside the viewport do not generate periodic captures. A cold preview waits for the recorder. Timeline recordings appear as soon as the recording search returns, with event layers loaded independently. A time index limits marker rendering to the visible range and cached formatters reduce work during scrubbing.

Dashboard camera cards coalesce simultaneous device discovery requests for the same Home Assistant connection and user. Discovery results are not retained after the request completes. Card initialization is scheduled once per microtask and offscreen cards defer work until visible. Changing the live grid layout retains overlapping players so their streams do not reconnect.

One local Chromium benchmark rendered 30 timeline frames with 10,000 synthetic events in 43 ms after the changes and 96 ms before. This measures synchronous rendering in the isolated fixture, excluding recorder and network latency. Results vary by device and event density.

Intelligent search renders results in batches of 50. The recorder adapter collects up to 5,000 matches and explains when the limit is reached or the recorder stops returning pages early.

Cancelling an intelligent search while the recorder is still accepting it keeps the submission alive long enough to recover and release a returned task ID. Cancelling searches count toward the concurrency limit until cleanup finishes, and recorder unload drains that cleanup.

AcuSeek loads the recorder's example descriptions when the mode or language changes. Failed requests offer a retry while free-text entry remains available.

Search by attributes loads the selected target's options from the recorder. Build description generates editable search text from the selected attributes. Options are validated against the recorder before generation. Custom text attributes such as license plates remain available through ANPR search.

AcuSeek offers the languages advertised by the selected recorder and reloads examples when the language changes. Attribute descriptions use the selected language. Search execution still depends on the recorder's AI model availability.

Person picture searches submit the selected image using the recorder web client's `searchByPic` format. Recorder analysis-engine errors can still prevent a search from starting.

## Screenshots

Smart Search builds its controls on first opening. Camera navigation skips rebuilding recorder options when the recorder is unchanged. The fallback HLS player begins loading when a camera tile receives pointer or keyboard focus, or a touch begins, except on data-saving connections. Preview image decoding is asynchronous and navigation bounds are measured after initial construction.

In the four-camera synthetic fixture, the initial panel contained 183 elements after deferring Search, compared with 261 in the preceding revision. This measures DOM size and does not establish a stream startup or network latency improvement.

All footage below is synthetic and the Home Assistant instance is an isolated test fixture.

| Screen | Desktop | Mobile |
| --- | --- | --- |
| Previous camera overview | [Before](screenshots/ha-before-desktop.png) | [Before](screenshots/ha-before-mobile.png) |
| Camera overview | [Desktop](screenshots/ha-cameras-desktop.png) | [Mobile](screenshots/ha-cameras-mobile.png) |
| Bottom navigation | [Desktop](screenshots/ha-bottom-nav-desktop.png) | [Mobile](screenshots/ha-bottom-nav-mobile.png) |
| Dark theme | [Desktop](screenshots/ha-dark-cameras-desktop.png) | [Mobile](screenshots/ha-dark-cameras-mobile.png) |
| Live view | [Desktop](screenshots/ha-live-desktop.png) | [Mobile](screenshots/ha-live-mobile.png) |
| Multi-camera grid | [Desktop](screenshots/ha-grid-desktop.png) | [Mobile](screenshots/ha-grid-mobile.png) |
| Recording timeline | [Desktop](screenshots/ha-playback-desktop.png) | [Mobile](screenshots/ha-playback-mobile.png) |
| Centered playhead | [Desktop](screenshots/ha-centered-timeline-desktop.png) | [Mobile](screenshots/ha-centered-timeline-mobile.png) |
| Playback controls | [Desktop](screenshots/ha-playback-controls-desktop.png) | [Mobile](screenshots/ha-playback-controls-mobile.png) |
| Smart Search | [Desktop](screenshots/ha-search-desktop.png) | [Mobile](screenshots/ha-search-mobile.png) |
| Settings | [Desktop](screenshots/ha-settings-desktop.png) | [Mobile](screenshots/ha-settings-mobile.png) |
| Search result limit notice | [Desktop](screenshots/ha-search-limit-desktop.png) | [Mobile](screenshots/ha-search-limit-mobile.png) |
| Recorder plate list review | [Desktop](screenshots/ha-plate-list-desktop.png) | [Mobile](screenshots/ha-plate-list-mobile.png) |

The baseline serves the original panel from `origin/main` inside the same fixture. Set `HIK_UI_BASELINE_REF` to another Git ref when needed.

## Browser validation

Install Node.js, Chromium and Python 3.13 in a Linux or WSL environment. Install the test dependencies in a virtual environment.

```bash
npm ci
npx playwright install chromium
npm run ui:scene
python3.13 -m venv /tmp/hik-ui-venv
/tmp/hik-ui-venv/bin/pip install homeassistant==2025.12.2 home-assistant-frontend==20251203.2 imageio-ffmpeg pycares==4.11.0
HA_PYTHON=/tmp/hik-ui-venv/bin/python bash tests/ui/start-ha.sh
```

In a second terminal, run `npm run test:ui`. Set `CAPTURE_UI=1 CAPTURE_BASELINE=1` to regenerate the screenshots. The fixture creates a temporary configuration, binds to loopback port 8124, and uses synthetic HLS footage. The onboarding script checks the fixture identity before creating its test account. The browser blocks non-loopback requests and stubs the optional service-description response required by the minimal Home Assistant installation.

The suite exercises the actual Home Assistant shell and panel with synthetic API responses, desktop, tablet and mobile Chromium layouts, multiple HLS streams, camera switching, navigation, timeline dragging, keyboard controls and mobile pinch zoom. It checks that release triggers a playback request and PTZ stays hidden during review.

Linux Chromium also compares desktop and mobile screenshots for the camera overview, live view, playback, search and settings against `tests/ui/visual/`. The screenshot stylesheet masks footage and clock-dependent elements. Review visual differences before updating baselines with `npx playwright test visual.spec.cjs --update-snapshots` in the Linux fixture environment. Failed CI comparisons retain the Playwright test results as an artifact.

Run existing tests with `node --test tests/*.cjs` and `python -m pytest -q` in the project test environment.

The interface workflow runs the isolated browser suite on pushes and pull requests. The Windows browser run passed 21 tests with 6 platform or optional captures skipped. The Python suite passed 252 tests and the JavaScript suite passed 30 tests. Linux CI also runs the screenshot comparisons. The browser tests include synthetic stream failures and dark-theme and immersive controls.

## Scope and limitations

The fixture exercises the frontend with synthetic streams and responses. Real NVR playback, WebRTC negotiation, camera audio, encryption, permissions and device-specific PTZ still require authorized hardware validation. Native iOS and Android companion app behavior needs physical-device testing. Browser emulation covers touch gestures and viewport sizes.

The existing backend and API contracts remain unchanged. This branch can be reverted independently of the production installation.

### Dashboard responsiveness

Unchanged event refreshes preserve the rendered history without sorting or rebuilding its observers. Visible thumbnail downloads run with up to four concurrent requests. Native player initialization overlaps recorder session creation. Linked access history shares a two-second snapshot across viewers and skips history scanning for unpaired cameras. Permissions are still checked for each request.

These changes reduce dashboard work and request contention. Stream startup still depends on recorder negotiation and network conditions. The isolated browser tests use synthetic footage and do not establish physical recorder latency.

## Changed areas

- `frontend/panel.js` provides the responsive workspace, controls and timeline interactions.
- `frontend/camera-card.js` corrects the HLS latency configuration used by the card.
- `tests/ui/`, `playwright.config.cjs` and npm files provide the isolated browser fixture and test suite.
- `tests/test_camera_card.cjs` checks the corrected HLS settings.
- The manifest version is 2.0.3. Project guidance lives in `AGENTS.md` and `.agents/skills/hik-assist-ui-ux/`.

Access settings expose restricted camera mode per recorder. New installations use restricted mode by default. Existing installations retain their current setting until an administrator confirms a change. The change reloads the integration and can affect standard camera cards.

The per-camera Mark permission allows review labels. The separate Update camera plate list permission allows camera-scoped NVR list changes where supported. Existing Mark grants do not grant recorder writes. Recorder-wide plate list access remains restricted to administrators. A camera-scoped request never falls back to the recorder-wide list.

For legacy entries with native camera entities enabled, Home Assistant Repairs offers a confirmation flow to restrict access. Standard camera and image entities become unavailable after confirmation. Hik Assistant cards can continue resolving the existing camera identity and use the policy-controlled stream fallback.

The activity view shows the last playback position reported by the panel. Playback starts and buffered seeks record the selected time in the audit history. Position reports are approximate and update with the viewing heartbeat.

Playback and dragging reuse the timeline layer while the selected time remains within its padded range. The layer is rebuilt when the range, data or viewport changes. Preview refreshes use existing visibility observations where available. Live relay and playback requests load the shared HLS library concurrently with recorder startup. Native player initialization is shared across camera switches.

Notification playback opens an available prepared clip directly after checking access. Expired or unavailable clips fall back to recorder playback. Native notification expansion and attachment behavior depend on the Companion platform and require physical-device validation.

Playing a prepared clip in Hik Assistant creates a viewing session with play, pause, duration and close records in the administrator activity monitor. Playback inside the operating system's notification preview cannot report viewing activity to the integration. Clip downloads remain separately recorded.

Camera navigation cancels pending preview requests when the grid is hidden or a tile leaves the viewport. Returning to the grid reuses loaded previews and resumes visible requests. Stream sessions are released in the background so recorder cleanup does not delay navigation or the next player. Live HLS viewers of the same camera and stream configuration share a producer until the last viewer leaves. Each viewer retains a separate authorization token and activity record. Native camera players receive a state update only when their entity state changes.

Concurrent camera-history requests share the recorder's first event page for up to three seconds. Each response still receives its own permission-scoped image references. Camera navigation cancels obsolete history requests and offscreen event rows defer layout and painting. The panel and camera cards share one HLS library load when several players start together.

ANPR can search up to 32 permitted cameras on one recorder. Results appear independently by camera with separate pagination, retry and review actions. Recorder requests are limited to four concurrent searches. Plate-list writes retain the selected camera and explicit confirmation.

These changes reduce dashboard work and navigation waits. Recorder startup, stream negotiation and network latency still determine time to first video.

Event thumbnails use the recorder's picture when available. When it is missing or cannot be retrieved, the integration attempts to decode a frame from the recording at the event time. This requires playback permission and a retained recording. Concurrent extraction is limited and recent results are cached.

Incoming camera events without a supplied picture also queue a background recording-frame capture. Recent events retry while the recorder indexes footage. Successful images are retained with their camera and timestamp and can appear immediately in event history. Captures are bounded and cancelled when the recorder unloads. Images remain subject to playback permissions. If the recording is missing or capture capacity is exhausted, history can still try on demand.

Presence notifications send the initial alert immediately with any image supplied by the camera. When an image is missing, the alert is updated under the same tag after a recorded frame or current snapshot becomes available. Presence and routing are checked again before each update. When recorded video attachments are enabled, recent events wait for post-event footage and retry the recorder search while indexing catches up. The notification is updated under the same tag when a clip becomes available. Playback and live-view actions open the corresponding Hik Assistant view. Attachment display and expansion depend on the Companion app and platform, as described in the [Companion attachment documentation](https://companion.home-assistant.io/docs/notifications/notification-attachments/). Native notification behavior still needs device testing.

Retained clips support authenticated byte-range requests for seeking. Clip downloads record the event timestamp in the audit history when available. Repeated requests during the same download are grouped. A download alone does not establish that the recipient watched the clip.

Notification video exports are limited to the recording interval containing the event. Motion-only recordings may produce shorter clips when the requested lead-in or post-roll is unavailable.

Notification clips retain the first available audio track as AAC. If audio conversion fails, export retries with video alone. Encrypted audio packets remain unsupported by the relay.

Encrypted stream tests generate H.264 and HEVC footage, reassemble encrypted RTP fragments and compare decoded frames. An encrypted HEVC VPS can also detect an incorrect verification code using its reserved field. Real recorder encryption variants still require hardware validation.

## Tooling

UI/UX Pro Max is bundled locally under `.agents/skills/ui-ux-pro-max/` from [Next Level Builder](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill), under its included MIT license. Design searches run locally. [Microsoft Playwright MCP](https://github.com/microsoft/playwright-mcp) was configured in Codex using `codex mcp add playwright -- npx -y @playwright/mcp@latest`. A new Codex session may be needed to expose it. The automated suite uses the Playwright test runner directly.

Mobbin and MagicPath were omitted because the local design guidance and existing application supplied sufficient references without sharing private material.

### Recorder media check

A read-only check against the authorized recorder decoded 30 frames each from an H.264 and an H.265 stream through the integration's loopback relay. Both FFmpeg processes exited successfully and the relay reported no failure. Decoder warnings about missing parameter sets occurred during startup before frames were available.

This check did not exercise encrypted streams, browser WebRTC, audio, playback seeking or PTZ on the physical recorder. Those remain separate hardware checks. No recorder settings were changed.

The same read-only check returned 29 recording search matches for a 24-hour interval and decoded 30 frames from one selected recording through the playback relay. This verifies the recorder search and relay path for that sample. It does not verify browser seek latency or encrypted playback.

Three separate playback-relay starts at offsets of 5, 20 and 45 seconds into one recording each decoded a first frame. Measured process startup took approximately 5.6–5.9 seconds per request, including FFmpeg startup and RTSP negotiation. These measurements do not establish frame-accurate positioning or browser seek latency. The UI debounces seek requests until the gesture is released.

Settings automatically refreshes current viewers and searches every ten seconds while visible. The monitor covers Hik Assistant sessions and searches. Standard Home Assistant camera entities remain outside this audit when enabled.

Search activity includes the target type and similarity threshold. Image searches also retain the source camera, capture time when supplied, and target rectangle. Audit records exclude image bytes and temporary image tokens. Older entries may lack these fields.

## Indexed event browsing

Smart Search offers indexed event browsing in AcuSeek mode when description search is unavailable. The event-type filter matches recorder event labels, such as motion or vehicle, across the selected cameras and date range. Browsing requires playback permission and supports subsequent result pages. Description search continues to use the recorder's AcuSeek model.

Synthetic interface renders are available for [desktop](screenshots/indexed-events-desktop.png) and [mobile](screenshots/indexed-events-mobile.png).

The recorder search status displays engine states and linked channel counts.
Synthetic status renders are available for [desktop](screenshots/acuseek-engine-status-desktop.png) and [mobile](screenshots/acuseek-engine-status-mobile.png).

Plate-review updates are grouped by camera for 500 ms to reduce repeated requests during bursts. Pending label reads are serialized per camera. Synthetic stream diagnostic renders are available for [desktop](screenshots/stream-test-desktop.png) and [mobile](screenshots/stream-test-mobile.png).

When a background event screenshot becomes available, the camera viewer refreshes its history. A retained image revision replaces a previously failed thumbnail row without rebuilding unchanged rows.

When the recorder cannot load its AcuSeek model, the search result area offers indexed event browsing across selected cameras with playback access. Synthetic failure-state renders are available for [desktop](screenshots/acuseek-failure-desktop.png) and [mobile](screenshots/acuseek-failure-mobile.png).

Camera viewers without linked access-control events skip the ten-second access revision check. They refresh recorder history once per minute and still respond to incoming event alerts and returning to the app. Linked cameras retain the ten-second check. This reduces routine viewer requests from six revision checks and one history refresh per minute to one history refresh per minute on unlinked cameras, excluding incoming alerts.

Stream settings can also test audio by decoding up to three seconds through the private relay. The result reports average and peak levels without retaining audio or exposing decoder logs. Near-silent audio and unsupported encrypted audio are identified separately. Browser audio output and physical recorder behavior still require hardware validation.

### Viewer tools and event filters · 3.2.2

Digital zoom uses a video transform and local pointer handling. While zoom is enabled, dragging pans the image and camera swipe is suspended. Close zoom to resume switching. A red REC badge indicates local capture. In narrow playback layouts the two review actions retain their accessible names and use icons to keep the timeline in place.

Synthetic captures show [desktop zoom](screenshots/video-zoom-desktop.png), [mobile zoom](screenshots/video-zoom-mobile.png), [desktop filters](screenshots/connect-notifications-desktop.png) and [mobile filters](screenshots/connect-notifications-mobile.png). See the [function review](../hik-connect-function-review.md) for coverage and hardware limits.


### 3.3.8 live startup

Allow 1.3 seconds for initial WebRTC negotiation before the authenticated relay.
Let cold live streams wait up to 7.5 seconds for the first fragment before
falling back to a playlist. The HD relay deadline remains nine seconds.
Defer history until the first frame or 3.5 seconds and limit viewer thumbnail
requests to two at a time. The HD browser regression holds init for 2.7 seconds.
The HD and SD screenshots use synthetic video. Measure elapsed time to moving
video separately from steady-state camera latency.


### 3.4.0 live relay

For shared live workers, join at the newest independent part within the
last three seconds. Send up to eight additional ready parts within 1 MiB
per response. Do not wait to fill a batch. Recordings retain their original
start point and one-part responses. Both live MPEG-TS tracks use a common
200 ms timestamp offset to keep initial AAC packets above zero. This is a
clock adjustment and adds no sleep or buffering.


### 3.4.1 continuous video

The single-camera panel requests a continuous live stream when supported.
The browser reads fragments from one same-origin authenticated response.
On a disconnect it opens a separate HLS session for the same camera and quality.
The browser test injects a synthetic readable stream in the Home Assistant
fixture and checks playback, disconnect and fallback. CAPTURE_PIPE=1 captures
the desktop, tablet and mobile stage. See screenshots/pipe-desktop.png and
screenshots/pipe-mobile.png. Hardware startup and companion app latency must
be measured separately.

## 3.4.4 event previews and latency checks

While the camera grid is visible, two workers prepare up to 12 recent previews
per eligible nearby camera (eight per batch, last hour). Data Saver skips
background work. Opening a camera stops the workers and loads fresh event
metadata without waiting for live video. Matching images can display immediately
after that permission check. Access events use already extracted frames only
during preloading. Missing or older images still load on demand.

The panel holds at most 96 images or 12 MiB in memory. Entries are keyed by user,
recorder, channel, event and image revision and expire for reuse after two minutes.
Hiding the page, switching account or disconnecting clears the cache.

Run the isolated Home Assistant fixture and Playwright tests matching
"recent event previews|frame checks". Set CAPTURE_WARM=1 to regenerate
[desktop](screenshots/warm-desktop.png), [tablet](screenshots/warm-tablet.png)
and [mobile](screenshots/warm-mobile.png) synthetic captures.

The 500 ms maximum applies to each action individually. The panel keeps the
latest 100 frame checks in memory on browsers with video frame callbacks.
An incomplete or superseded sample is unverified. Tests require the requested
quality, including a distinct 1080p playlist, and a new playback request on a
two-minute jump. Local synthetic maxima were 125 ms SD, 76 ms HD, 61 ms event
start, 92 ms for a ten-second skip and 59 ms for the longer jump. These tests
measure the player with local media and simulated recorder responses. Verify
cold recorder startup, requested footage timestamps, repeated seeks, actual
camera-to-display delay and companion app behaviour separately on hardware.

## 3.4.5 direct recordings

Panel-only recorders skip the unavailable native camera route. Interactive playback
can use a single authenticated fragmented MP4 response. Playback permission is
rechecked during delivery. HLS remains available on the same session and starts
only on demand. The recording timeline provides a 60-second server-side index
for repeated seeks on the same channel. No camera credentials are sent to the UI.

Test the restricted camera, continuous live, recording fallback, recent event
previews and frame checks in the isolated fixture. Validate cold starts and jumps
against hardware separately. Revert via the previous v3.4.4 prerelease and a Core
restart if needed.

## 3.4.6 shared live video

The visible grid requests up to three nearby SD feeds and HD for its highest
priority tile. PTZ names and linked access cameras take priority. Hover, focus
and touch signal camera selection. During continuous live viewing the panel also
prepares the other quality. Background leases renew every 16 seconds, expire
after 25 seconds without renewal and skip speculative software encoding.
There are at most four idle feeds and eight total producers across recorders.
Existing viewers keep separate authorisation and audit sessions.

The server retains up to 8 MiB or 100 fragments per feed since the last sync
sample. A joining viewer receives the complete startup group before the player
seeks to its live edge. PTZ feeds use shorter fragments. A stale or incomplete
group waits for a keyframe. The authenticated playlist remains the fallback.
Recent events also trigger an index lookup for the last hour. Media for an
arbitrary historic seek still requires a recorder connection.

Use tests/test_live_pipe.py for H.264 and HEVC late joins and shutdown tests.
Use the visible camera grid and continuous live tests for lease requests and
player fallback. [Desktop](screenshots/pipe-desktop.png) and
[mobile](screenshots/pipe-mobile.png) use synthetic video. Verify cold and
warm startup, ongoing delay and resource use on hardware separately. Restore
v3.4.5 and restart Core to roll back.

## NVR live startup - 3.4.8

The visible grid prepares up to seven SD profiles, ordered by PTZ and linked
events. Starts are staggered by 240 ms. Smaller grids can use a spare slot for
the first HD profile. Opening a continuous stream prioritises the alternate
quality while the selected player connects. The pool permits seven idle feeds
and eight total. Preparation skips software video conversion. Idle leases expire
after 25 seconds without renewal. A five-second reservation protects an issued
ticket until the browser attaches.

The live muxer requests 40 ms fragments. The continuous viewer seeks to 120 ms
behind the local media edge and corrects a backlog above 340 ms. These settings
do not measure sensor latency. Keep first presented frame, buffered duration
and end-to-end delay separate. Check for stalls and quality fallback during
sustained viewing. The last 16 fragments before a keyframe can be retained
for existing readers within the shared 8 MiB cap.

Run tests/test_live_pipe.py and the Home Assistant Playwright filters
`visible camera grid|continuous live|stalled HD|SD panel`. Check the actual
NVR under load, companion apps and remote networks separately. Restore
3.4.7 and restart Core to roll back.

## Fast HD - 3.4.9

Settings > Camera > Fast HD on this device is off by default. Its preference
is scoped to the signed-in Home Assistant user and the current browser.
On a continuous SD view, the panel can open one additional authenticated,
muted HD viewer for that channel after SD plays. This uses extra bandwidth,
decoder resources and battery. Data Saver and forced compatibility skip it.

HD selection reuses that player only for the same session and channel with a
recently presented frame and limited local buffering. Otherwise the ordinary
quality switch takes over. Closing, pausing or hiding the viewer releases the
standby stream. Heartbeats maintain its own permission-checked session.
The panel does not retain video after closing the player.

Check the Playwright filters `Fast HD|continuous live|workspace visual layout`.
[Desktop settings](../../tests/ui/visual/desktop/settings.png) and
[mobile settings](../../tests/ui/visual/mobile/settings.png) use synthetic data.
Measure cold open and prepared switches separately. A recent browser frame
does not prove capture-to-display latency. Test native companion apps and
metered networks separately. Disable Fast HD to return to normal switching.
