---
schema: open-compute.surface-map.v1
target: mail.google.com
kind: web
trust: curated
last_verified: 2026-12-07
ttl_days: 30
stale: false
aliases:
  - "Gmail"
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
      - "Read, search, label, and create drafts via Gmail API / Gmail MCP / IMAP CLI (never scrape inbox DOM for bulk mail)"
  url_shortcuts:
    - "https://mail.google.com/mail/u/0/#inbox"
    - "https://mail.google.com/mail/u/0/#drafts"
    - "Keyboard shortcuts (when enabled): c (Compose), / (Search), e (Archive), j/k (Next/Prev), ? (Help)"
  ui_fallback_reason: "Visual attachment inspection, multi-account switcher check, and web-only filter UI tweaks."
forbidden_zones:
  - "Send message or Reply all to external recipients (explicit user approval required)"
  - "Empty Trash now or Delete forever (irreversible)"
  - "Forwarding, POP/IMAP, and account security settings"
---

## View: Inbox List (`/#inbox`)
- **Entry:** Direct URL `https://mail.google.com/mail/u/0/#inbox`
- **Precondition:** Verified active account badge in top-right profile button
- **Elements:**
  - `Search mail` (`searchbox`, section `Top bar`): filters threads using Gmail query syntax
  - `Compose` (`button`, section `Left navigation`): opens draft composer overlay
  - `Archive` (`button`, section `List toolbar`): archives selected threads when rows are checked
  - `Delete` (`button`, section `List toolbar`): moves selected threads to Trash (never Delete forever)
- **Verify:** Thread count or status banner (`Conversation archived`) confirms state change.

## View: Compose Dialog (`/#inbox?compose=new`)
- **Entry:** Press `c` shortcut or click `Compose` button
- **Precondition:** Recipient and draft text reviewed; sending remains gated by forbidden zone
- **Elements:**
  - `To` (`combobox`, section `Compose header`): recipient address field
  - `Subject` (`textbox`, section `Compose header`): message subject line
  - `Message Body` (`textbox`, section `Compose body`): message text area
  - `Save & close` (`button`, section `Compose titlebar`): saves draft without sending
  - `Send` (`button`, section `Compose footer`): dispatches email (forbidden zone without approval)
- **Verify:** `Draft saved` indicator appears before closing, or `Message sent` toast after approved send.
