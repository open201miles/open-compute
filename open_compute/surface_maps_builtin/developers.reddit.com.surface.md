---
schema: open-compute.surface-map.v1
target: developers.reddit.com
kind: web
trust: curated
last_verified: 2026-12-07
ttl_days: 30
stale: false
aliases:
  - "Reddit Developers"
  - "Devvit"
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
      - "Upload and install test build: npx devvit upload && npx devvit install <subreddit>"
      - "Stream runtime logs: npx devvit logs <subreddit>"
      - "Inspect playtest state via devvit CLI before opening portal"
  url_shortcuts:
    - "https://developers.reddit.com/my/apps"
  ui_fallback_reason: "Initial app registration, store metadata, and App Directory review settings require the developer portal."
forbidden_zones:
  - "devvit publish or public App Directory release (explicit user approval required)"
  - "Delete app or revoke production OAuth credentials"
---

## View: My Apps Dashboard (`/my/apps`)
- **Entry:** Direct URL `https://developers.reddit.com/my/apps`
- **Precondition:** Logged-in Reddit developer account
- **Elements:**
  - `Create an app` (`link`, section `Header`): opens new Devvit/Reddit app wizard
  - `App card` (`link`, section `Apps list`): opens selected app details and version history
  - `Version status` (`status`, section `Apps list`): shows draft, playtest, or published state
- **Verify:** Newly uploaded CLI version appears in the app version list after refresh.

## View: App Settings (`/apps/<slug>/settings`)
- **Entry:** Direct URL `https://developers.reddit.com/apps/<slug>/settings`
- **Precondition:** App owner permissions verified
- **Elements:**
  - `Description` (`textbox`, section `Listing`): editable app summary shown in directory
  - `Permissions` (`region`, section `Capabilities`): declared Reddit scopes and playtest subreddits
  - `Save` (`button`, section `Settings footer`): persists listing metadata
- **Verify:** Confirmation toast appears and saved fields persist after reload.
