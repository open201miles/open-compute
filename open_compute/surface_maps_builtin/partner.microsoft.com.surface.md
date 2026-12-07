---
schema: open-compute.surface-map.v1
target: partner.microsoft.com
kind: web
trust: curated
last_verified: 2026-12-07
ttl_days: 30
stale: false
aliases:
  - "Microsoft Partner Center"
  - "Partner Center"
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
      - "Build and validate MSIX locally first: makeappx, signtool, Windows App Certification Kit (WACK)"
      - "Automate Store package metadata and status polling via Microsoft Store Submission REST API"
  url_shortcuts:
    - "https://partner.microsoft.com/en-us/dashboard/windows/overview"
  ui_fallback_reason: "App name reservation, Store listing screenshots, age rating questionnaires, and final certification notes are often completed in the web portal."
forbidden_zones:
  - "Submit to the Store / Start Certification (explicit user approval required)"
  - "Pricing, payout, tax profile, and banking details"
  - "Delete or unpublish a live Store product"
---

## View: Windows Apps Overview (`/dashboard/windows/overview`)
- **Entry:** Direct URL `https://partner.microsoft.com/en-us/dashboard/windows/overview`
- **Precondition:** Authenticated Microsoft Partner Center developer account
- **Elements:**
  - `Search apps` (`searchbox`, section `Apps header`): filters products by app name
  - `Start your submission` (`button`, section `Submission overview`): creates or opens pending Store submission
  - `Update` (`button`, section `Latest submission`): opens new submission draft from live listing
- **Verify:** Pending submission status row appears with editable checklist sections.

## View: Submission Checklist (`/dashboard/windows/apps/submission`)
- **Entry:** Open active draft submission from Windows Apps Overview
- **Precondition:** MSIX package locally passed Windows App Certification Kit (WACK)
- **Elements:**
  - `Packages` (`link`, section `Submission checklist`): upload validated MSIX/APPX package
  - `Store listings` (`link`, section `Submission checklist`): descriptions, screenshots, privacy policy URL
  - `Age ratings` (`link`, section `Submission checklist`): IARC questionnaire section
  - `Submit to the Store` (`button`, section `Submission footer`): starts certification (forbidden zone without approval)
- **Verify:** All checklist items show green `Complete` status before requesting human approval to submit.
