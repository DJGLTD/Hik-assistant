# Event playback

## Linked access events in 3.2.6

The viewer, timeline, notifications and search pass the linked access event
time with a one-second lead. The recording worker uses a two-second segment
target for positive offsets up to one second, with parts capped at 500 ms.
This leaves the event inside the first segment. Playback still starts at the
requested time. It retains the existing authorization, buffering and timeline
controls. Access thumbnails can also open the event.

The synthetic benchmark measured 4.66 s for regular recording playback and
2.25 s for a short lead to the first master playlist on the same run. This
is not click-to-video time. Actual boundaries depend on recorder keyframes.
Verify alignment and audio on a paired recorder before stable promotion.
See the synthetic [desktop](screenshots/access-start-desktop.png) and
[mobile](screenshots/access-start-mobile.png) views.

## Shared playback in 3.2.5

Selecting an event sends its timestamp and a narrow time range directly to
the existing play action. The recorder search, pagination, bounds checks and
authorization stay on the server. The player starts loading before the panel
requests the day index. Recent notification links retry an HTTP 400 while the
recording is being indexed, with intervals of 1, 2, 4, 4 and 4 seconds.

When available, the camera event's decoded thumbnail is displayed with
“Opening recording” and the selected time until the player signals playback.
It is a still image. Closing the viewer clears it. A buffered event on the same
recorder and camera uses the authorized watch_seek action before moving the
playhead. Selecting another event invalidates the previous request and closes
any late stream it returns.

## Verification

Run `node --test tests/*.cjs` and the Playwright suite described in the
[UI guide](README.md). The event playback test holds the synthetic HLS
playlist, checks request ordering and the still, then releases the stream and
checks that selecting the same event reuses the session. See the
[desktop](screenshots/event-start-desktop.png) and
[mobile](screenshots/event-start-mobile.png) captures.

## Recording startup benchmark

Run `python -m scripts.benchmark_playback` in the test environment with
Home Assistant and imageio-ffmpeg. Three local runs with real-time synthetic
H.264, silent AAC and two-second keyframes each measured 6.75 s baseline and
4.65 s tuned to the first master playlist, rounded to hundredths. The script
verifies both codec declarations. It excludes the recorder, RTSP input,
browser decoding and network latency. The local optional TurboJPEG snapshot
library was unavailable. This benchmark uses no JPEG snapshots.

The playback worker targets three seconds instead of six for default HLS
segments, aligned to the next keyframe. It preserves shorter settings and
uses a guarded override of Home Assistant's internal worker settings. Recheck
this on Home Assistant upgrades. Both recording relay and demuxer limit
initial stream analysis to 700 ms of media. Check cameras with delayed
audio or long keyframe intervals. Live workers retain their original settings.

## Remaining measurement

Synthetic playlists cannot establish cold recorder startup time. Compare
several unbuffered events on the same recorder and network, measuring from
selection to the first advancing frame. Separately measure a seek inside the
existing buffer. Check recorded audio, timestamp alignment, rapid switching
and the companion app on physical devices. Keep private media and signed
request URLs out of test artifacts.
