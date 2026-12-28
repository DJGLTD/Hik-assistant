# Project instructions

## Frontend

For all frontend changes, read and apply .agents/skills/hik-assist-ui-ux/SKILL.md and docs/ui/README.md. Use the bundled UI/UX Pro Max guidance when relevant.

Preserve Home Assistant authentication, themes and navigation. Validate affected workflows in the isolated Home Assistant fixture and inspect desktop and mobile screenshots. Keep private footage and credentials out of external services and committed artifacts.

## Delivery

The project maximum is 500 ms for SD live startup, HD live startup, playback
start and jumping to another recording time. Measure every action through
the first displayed frame of the requested stream or time. Include cold
starts, retries and out-of-buffer seeks. A still, a lower quality fallback
or a successful network response does not count. Report any single breach
as a failure. Check ongoing camera-to-screen latency independently using a
synchronised reference. Never substitute browser buffer length for latency.
Do not promote an unverified or failing build as meeting this limit.

Work on a separate branch. Production deployment and restarts require explicit authorization for the change. Report actual test results and outstanding hardware validation.
