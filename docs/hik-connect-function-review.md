# Hik-Connect function review · 3.2.3

The 3.2.3 test branch adds speaker controls, time-range export and a local gallery. See [usage and limits](../README.md#talk-export-and-local-gallery-323-preview). A read-only check on one recorder channel generated a five-second MP4 using the new export path and decoded video in memory. Speaker discovery found no matching output on that channel. No microphone content was sent to real equipment. The speaker adapter follows the TwoWayAudio channel interface in the [ISAPI guide](https://raw.githubusercontent.com/loozhengyuan/hikvision-sdk/master/resources/isapi.pdf#page=396).

Comparison against the [Hik-Connect mobile client manual, V7.0.400](https://enpinfo.hikvision.com/hkwsen/unzip/20261117155208_26438_doc/Hik-Connect%20Mobile%20Client_User%20Manual_V7.0.400_20261117.pdf). This is a feature inventory and validation record. A feature listed here may depend on the selected recorder, user permissions or browser.

| Manual area | Hik Assistant implementation | Difference or remaining check |
|---|---|---|
| 1–3 and 4.4 · Accounts and sharing | Home Assistant sign-in, per-user permissions, onsite policies and administrator access | No Hik-Connect visitor login, cloud account creation or invitation flow. HA manages MFA. Dashboard permissions have a different scope from native HA entities. |
| 4.1–4.3 · Devices | HA configuration, recorder groups, collapsible camera previews, grid and list | No arbitrary shared groups, cloud QR onboarding or matching card-size presets. |
| 5.1–5.2 · AI | Search and indexed events | No conversational video Q&A or AI daily summary. |
| 5.3 · Viewing | Start, pause, stop, swipe, selection, full screen, rotation, audio, SD/HD and recovery. Grid options 1/4/8/9/12/16. Digital zoom, pan, live talk and confirmed voice messages. | Four synthetic feeds exercised. No capacity guarantee for 16 real streams. Physical rotation, speaker output, echo and latency need device testing. |
| 5.3.2–5.3.5 · Camera controls | Direction, zoom, stop and presets for supported PTZ devices. Digital zoom is independent of PTZ. | No physical movement tested. No fisheye dewarping or door unlocking in the viewer. |
| 5.4 · Review | Date, centred timeline, seek on release, pinch, 10-second skips, speed, event markers, clip fallback and return to live | Recorder retention determines availability. Check long sessions and gaps on target hardware. |
| 5.4.2–5.4.4 · Capture | Stills, silent manual capture, timed MP4 downloads and opt-in local gallery | Manual capture stops at 60 seconds or around 32 MiB. Exports are transcoded, limited to two minutes in one segment. Browser copies leave HA access control. |
| 5.5 · Cloud | Local recorder archive | No cloud subscription, playback or cloud downloads. |
| 5.6 · Intelligent search | AcuSeek, AcuSearch, indexed events and ANPR in Smart Search. Plate review and list workflows. | Separate search workspace. No complete equivalent of playback-region search. A working recorder model and indexed targets are required. See [recorder findings](recorder-search-validation.md). |
| 5.7–5.11 · Device settings | Individual channels, supported detection switches, stream diagnostics and camera-specific configuration | No dual-lens composition, solar or floodlight management, batch arming, comprehensive remote configuration or recorder password recovery. |
| 6–9 · Other hardware | AK Access Control event pairing and review | No full alarm panel, intercom, access credential manager or network management suite. These involve separate devices and write operations. |
| 10 · Notifications | Presence-aware HA notifications, event images, clip links, camera history and filtered inbox | Last hour or local date, two simultaneous requests, first page per permitted camera and at most 100 combined rows. Event type filters those rows locally. No cloud service inbox or AI notification summaries. Physical push expansion unverified. |
| 11–13 · Services and help | Local diagnostics and documentation | No vendor service market, installer delegation, SIM management, billing or cloud support assistant. |

## Earlier 3.2.2 evidence and limits

* The isolated Home Assistant fixture runs the actual frontend against controlled API replies and synthetic media. Chromium desktop, tablet and mobile tests cover viewing, switching, grid sizing, recovery, timeline gestures, notification links, permissions, settings, search, plate review and error handling. The recording test opens the downloaded file and decodes a frame. A mobile touch test pinches the video independently of the timeline.
* Local run yielded 194 browser passes with three optional original-interface captures and one tablet visual baseline skipped. After refining event-type filtering and pinch coverage, all nine affected browser cases passed again. The JavaScript suite passed 37 tests and the Python suite passed 492.
* Read-only recorder checks used the integration relay and FFmpeg. The main and secondary live feeds and main playback each decoded 90 video frames and three seconds of clear audio in separate three-second samples. A recorded JPEG and an MP4 notification clip were generated in memory. This does not measure display delay, speaker output, delivery to a handset or encrypted stream behaviour.
* The recorder index responded on five channels. Sampled results on three channels included vehicles without plate numbers. The separate channel-specific vehicle history endpoint returned HTTP 400 on one channel. No real plate match, recorder list change or successful AI model search was verified in this pass.
* Remaining acceptance tests require iOS and Android companion apps, Safari, remote connectivity, encrypted sources, an enabled search engine and ANPR data. Test PTZ, door operations, policy changes and plate writes only on approved test equipment. No changes were deployed to production.

## Reproduction

Use the [UI fixture instructions](ui/README.md), run `node --test tests/*.cjs` and the Python test suite. Keep Playwright output on the browser's filesystem for download tests. For WSL use `--output=/tmp/hik-suite`. For authorized hardware, run the interactive scripts `probe_streams` with `--audio` and again with `--sub --mode live --audio`, `probe_event_media`, and `probe_anpr_history` with `--discover`. Supply the recorder origin and user locally, and use the password prompt. Never commit traces containing camera data.
