---
name: hik-assist-ui-ux
description: Design, implement and validate frontend changes for Hik Assist in Home Assistant. Use for every panel, camera card, playback, timeline, search or settings UI change.
---

# Hik Assist UI and UX

Read docs/ui/README.md and inspect affected screens before changing them. Use the local UI/UX Pro Max skill for design guidance when useful. Keep Home Assistant navigation, authentication and theme behavior intact.

## Design
- Prioritize footage, camera identity and operational controls.
- Use the panel's shared theme-aware tokens, icon system and button helpers. Keep labels and accessible names for icon controls.
- Support narrow touch layouts and desktop layouts. Maintain visible focus, adequate touch targets and reduced-motion preferences.
- Show clear loading, recovery, empty and permission states. Keep PTZ out of playback.
- Never send credentials, internal addresses, tokens or private footage to design services.

## Validation
- Run the relevant unit tests and the isolated Home Assistant Playwright suite described in docs/ui/README.md.
- Capture and inspect desktop and mobile screenshots using synthetic footage. Refine visible problems and retest.
- Document untested hardware and companion-app behavior accurately. Do not modify production without authorization.
