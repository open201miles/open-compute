---
schema: open-compute.surface-map.v1
target: github.com
kind: web
trust: curated
last_verified: 2026-12-07
ttl_days: 30
stale: false
aliases:
  - "GitHub"
access_ladder:
  cowork_protocol:
    status: absent
    tools: []
    notes: "No native Cowork bridge; browser extension bridge optional."
  webmcp:
    status: absent
    tools: []
    notes: "No navigator.modelContext tools observed."
  api_cli:
    status: available
    shortcuts:
      - "Repos, PRs, Issues, Releases, Reviews: gh CLI or gh api (never click in browser)"
      - "Notifications read/mark-read: gh api /notifications"
      - "REST and OpenAPI surface discovery via ApiProber"
  url_shortcuts:
    - "https://github.com/settings/notifications"
    - "https://github.com/settings/security_analysis"
    - "https://github.com/notifications"
  ui_fallback_reason: "Notification email delivery toggles under /settings/notifications and interactive danger-zone confirmations have no full CLI toggle."
forbidden_zones:
  - "Dependabot alerts (never disable without explicit approval)"
  - "Secret scanning and security alerts (never disable)"
  - "Delete repository or Transfer ownership (explicit user approval required)"
---

## View: Notification Settings (`/settings/notifications`)
- **Entry:** Direct URL `https://github.com/settings/notifications` (skips settings menu chain)
- **Precondition:** Signed-in target account verified in top-right account menu
- **Elements:**
  - `Automatically watch repositories` (`checkbox`, section `Subscriptions`): toggles auto-watch on push access
  - `Automatically watch teams` (`checkbox`, section `Subscriptions`): toggles team auto-watch
  - `Notify me` (`button`, section `Participating, @mentions and custom routing`): opens delivery channels menu
  - `Email` (`checkbox`, section `Participating, @mentions and custom routing`): toggles email notifications
  - `Notify me` (`button`, section `Actions`): opens GitHub Actions alert routing menu
- **Verify:** Checkbox state persists across a full page reload.

## View: Repository Danger Zone (`/<owner>/<repo>/settings#danger-zone`)
- **Entry:** Direct URL `https://github.com/<owner>/<repo>/settings#danger-zone`
- **Precondition:** Admin permissions on repository and explicit human confirmation for any destructive action
- **Elements:**
  - `Change repository visibility` (`button`, section `Danger Zone`): opens visibility confirmation dialog
  - `Transfer` (`button`, section `Danger Zone`): opens ownership transfer modal (forbidden zone)
  - `Delete this repository` (`button`, section `Danger Zone`): opens typed-confirmation delete modal (forbidden zone)
- **Verify:** Repository status banner or updated visibility badge appears on repository header.
