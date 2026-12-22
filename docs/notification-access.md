# Notification access

When panel-only access or a user policy is enabled, Hik Assistant resolves each
selected mobile app service to its registered Home Assistant user. Push delivery
uses that user's remote permissions for the event's recorder and camera.

- Live-only recipients receive a live link without recorded images or clips.
- Playback-only recipients receive recorded event links and available recorded
  media. Current snapshots require live permission.
- Local-only recipients receive no push for that camera.
- Custom services, groups and ambiguous mobile registrations are skipped when
  access restrictions apply because their recipients cannot be verified.

Select individual `notify.mobile_app_…` services registered to the intended users.
The Companion app controls notification expansion and media presentation.
Installations with no access policy and native entities enabled retain their
existing notification routing.
