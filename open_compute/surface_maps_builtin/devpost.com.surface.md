---
schema: open-compute.surface-map.v1
target: devpost.com
kind: web
trust: curated
last_verified: 2026-12-07
ttl_days: 30
stale: false
aliases:
  - "Devpost"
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
    status: partial
    shortcuts:
      - "Public hackathon and project lookups via ApiProber / read-only MCP HTTP tools (respect robots.txt)"
  url_shortcuts:
    - "https://devpost.com/software"
    - "https://devpost.com/hackathons"
  ui_fallback_reason: "Project editing, team invites, media links, and hackathon entry submission require authenticated web forms."
forbidden_zones:
  - "Cloudflare anti-bot or CAPTCHA challenge gates (stop and hand over to human)"
  - "Authentication, password, and 2FA login forms (human only)"
  - "Final hackathon Submit project action (explicit user approval required)"
---

## View: Manage Project (`/software/<slug>/edit`)
- **Entry:** Direct URL `https://devpost.com/software/<slug>/edit`
- **Precondition:** Authenticated Devpost session with project team edit permission
- **Elements:**
  - `Project name` (`textbox`, section `Project details`): updates public submission title
  - `Elevator pitch` (`textbox`, section `Project details`): short tagline under title
  - `About the project` (`textbox`, section `Project story`): markdown narrative field
  - `Built with` (`combobox`, section `Tags`): adds technology stack tags
  - `Save & Continue` (`button`, section `Form footer`): persists draft edits and advances step
- **Verify:** Draft saved notice or updated preview page reflects edited title and story.

## View: Hackathon Submission (`/submissions`)
- **Entry:** Direct URL from hackathon dashboard `Enter a submission` / `Manage submission`
- **Precondition:** Active hackathon registration and completed project draft
- **Elements:**
  - `Choose a project` (`combobox`, section `Submission`): selects existing project draft
  - `Eligibility` (`checkbox`, section `Terms`): confirms competition rules acceptance
  - `Submit project` (`button`, section `Submission footer`): finalizes entry (forbidden zone without approval)
- **Verify:** Submission confirmation banner and timestamped entry card appear on hackathon page.
