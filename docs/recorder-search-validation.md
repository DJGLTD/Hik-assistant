# Recorder search validation

If a combined AcuSeek request reports a model error, the integration retries
individual cameras with at most two concurrent tasks and a five-minute limit.
The results identify failed cameras and retain results from successful cameras.
This recovery cannot repair an unavailable recorder model. The recorder's web
interface was observed using the same text-search endpoint and payload fields.

The integration can submit searches to a recorder and use indexed event pictures
as search targets. Recorder capabilities and firmware determine which searches
can complete. Search tasks are deleted after results are collected.

## Read-only diagnostic

Run the probe locally from the project root with the test dependencies installed.
It prompts for the recorder password and does not save pictures or credentials.
Use the recorder's origin and a channel you are authorized to search.

```bash
python -m scripts.probe_acuseek --host http://RECORDER --username USER --channel 1 --mode text
python -m scripts.probe_acuseek --host http://RECORDER --username USER --channel 1 --mode image-check
python -m scripts.probe_acuseek --host http://RECORDER --username USER --channel 1 --mode model-check
python -m scripts.probe_acuseek --host http://RECORDER --username USER --channel 1 --mode human-capabilities
python -m scripts.probe_acuseek --host http://RECORDER --username USER --channel 1 --mode human-check --minutes 1440
python -m scripts.probe_acuseek --host http://RECORDER --username USER --channel 1 --mode picture
```

Use `--minutes` to expand the search window up to 1,440 minutes. The model check
tries an uploaded picture and, if needed, a recorder URL. These checks submit
temporary search or modelling requests and leave device configuration unchanged.

## Hardware findings

On the authorized test recorder, an indexed JPEG could be retrieved with
authentication. Both the integration and the recorder's own AcuSeek interface
failed to return text-search results during the check. The recorder reported a
model-loading error to the integration. The selected channel's reported
analysis engines were still analysing.

The [Hikvision SDK guide](https://www.scribd.com/document/656238222/PDF) describes
target modelling before submitting asynchronous human picture searches. The
integration follows this sequence and falls back to the direct-picture format
when the model endpoint explicitly rejects the content or is unavailable.
On the tested recorder, the model endpoint returned `invalidContent` and the
direct-picture search returned `analysisEnginesAbnormaError`. Successful human
picture matching on that firmware remains unverified. The human-check probe
reports each stage without printing pictures or model data.

When the recorder advertises synchronous person search, the integration uses
the synchronous endpoint after modelling. Otherwise it uses the asynchronous
task workflow. The tested recorder advertised both modes. Matching still needs
a successful model response before either mode can be verified on hardware.

The automated tests cover the modelling sequence, authenticated image retrieval,
redirect rejection, result paging and cleanup. They use synthetic responses.
No recorder settings or plate lists were changed during these checks.

## Face-picture search

Face search submits the picture directly through the recorder web client's
`searchByPic` workflow. Local tests cover URL and multipart requests. The test
recorder returned HTTP 403 for the earlier face-analysis capability check and
had no indexed face image in the checked interval. Successful hardware matching
remains unverified. Run `--mode face-check` to search an indexed face image.
The diagnostic reports status without printing images or model data.

# Recorder plate-list validation

`python -m scripts.probe_plate_list --host <origin> --username <user>` checks the
export and performs an add and group-change round trip in memory. It prompts for
the password or reads `HIK_PROBE_PASSWORD`. It never uploads the test workbook or
prints plate numbers.

The authorized recorder returned HTTP 200 and a supported three-column workbook
with no entries. Both local round trips passed. A real import and subsequent
readback still require an explicitly chosen plate and group. The integration
checks the entire returned list after an import and does not retry uncertain writes.
Hikvision documents the recorder-wide GET and PUT workflow in its
[ANPR integration guide](https://www.hikvisioneurope.com/eu/portal/portal/Technology%20Partner%20Program/02-Solutioins%20of%20Hikvision%20product%20integration/ANPR%20Camera%20Integration%20Solution%20for%207%20series.pdf).

## ANPR history validation

Run `python -m scripts.probe_anpr_history --host <origin> --username <user> --channel <number>`
to check the same paged history used by the panel. Add `--discover` to check
advertised channels or `--schema` for field names and counts. `--channel-history`
checks the separate channel endpoint. The probe prompts for a password or reads
`HIK_PROBE_PASSWORD` and does not print plates or images.

The authorized recorder returned 47 vehicle records for one channel in the
last day. All had empty plate numbers. The channel-history endpoint rejected
the request on that channel. This verifies the index response shape, while a
successful plate detection and image retrieval still require an ANPR-enabled
source with captured plate data. The panel now explains when vehicle records
contain no plate numbers and can try channel history when the initial index
request fails.

# Incoming event timestamps

Alerts with an explicit UTC offset retain their device time. Offset-free timestamps
are interpreted in the Home Assistant timezone. Configure the recorder and Home
Assistant to the same timezone when the recorder omits its offset. Ambiguous or
nonexistent daylight-saving times cannot be matched safely to a recording.
Invalid or missing times do not trigger recorded-frame or clip extraction. ANPR
history retains the receipt time with `time_source: received` in this case.

## Audio metadata validation

On the authorized test recorder, two streams advertised PCMU over RTSP and
decoded successfully with nonzero audio levels. Their ISAPI channel responses
contained audio codec information but omitted `Audio.enabled`. The integration
now treats that flag as unknown and enables optional audio conversion for the
compatibility player. Browser and Companion playback still require device testing.

## Stream decoding check

Run `python scripts/probe_streams.py --host <origin> --username <user> --channel <number> --audio` with FFmpeg installed. The password is prompted for or read from `HIK_PROBE_PASSWORD`. The probe discovers advertised channels, decodes live and indexed recording streams through the integration relay, and discards the output. Use `--mode live` or `--mode recorded` to limit the check. `--sub` selects the live substream. Recording checks use the main recording track and default to two hours ago. Use `--minutes-ago` to select another interval. `--encrypted` prompts for the stream verification code.

On the authorized test recorder, one clear channel decoded 90 live and 90 recorded video frames and three seconds of audio in each mode. All four FFmpeg checks exited successfully. Encrypted hardware, browser playback and Companion playback remain unverified by this check.

## Event media decoding check

Run `python -m scripts.probe_event_media --host <origin> --username <user> --channel <number>` with the integration dependencies and FFmpeg installed. The probe prompts for the password or reads `HIK_PROBE_PASSWORD`. It selects an indexed recording and exercises the integration's frame and notification clip extraction. It reports byte counts without retaining footage. Use `--encrypted` to prompt for a stream verification code.

On the authorized recorder, a clear channel produced a 97,692-byte JPEG and a 2,167,319-byte bitrate-limited MP4. The probe used a recording timestamp selected from the index, not an actual alarm. Push delivery and encrypted event media remain unverified on hardware.

## Recorder search engine assignments

The authorized recorder reported an analyzing open-search engine with zero linked
channels and a separate motion/person/vehicle engine with one linked channel.
The recorder's Event Center showed AcuSeek unchecked and AcuSearch unavailable.
The panel displays the reported engine assignments alongside the selected
camera's search status. These reports alone cannot establish feature availability.

The recorder's Engine Settings page showed AcuSeek unchecked and the AcuSearch
enable control disabled. Its engine document still reported `openSearch` as
`analyzing` with zero linked channels. Treat these as separate observations.
The status panel shares the recorder-wide engine document across camera checks
for ten seconds to reduce repeated requests when many cameras are selected.

An administrator can review Event Center → Engine Settings on the recorder.
Changing engine assignments can interrupt an existing analysis task or consume
limited resources. No recorder settings were changed during this check.

Notification event clips now use a short-lived Home Assistant signed URL when
available. The video element can request byte ranges and begin playback before
downloading the entire clip. Every range request still checks playback access
and the current network policy. Clients without a refresh-token context retain
the authenticated download fallback. A failed clip falls back to the recording
timeline. Native notification expansion remains platform dependent.
