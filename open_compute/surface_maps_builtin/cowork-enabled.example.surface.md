---
schema: open-compute.surface-map.v1
target: cowork-enabled.example
kind: web
trust: curated
last_verified: 2026-12-07
ttl_days: 30
stale: false
aliases:
  - "FormBuilder Showcase"
access_ladder:
  cowork_protocol:
    status: native
    tools: [cowork_read_focus, cowork_request_context, cowork_offer_action, cowork_read_presence, cowork_execute_solo, cowork_read_changes, cowork_read_feedback, cowork_read_turn, cowork_reply_turn]
    surface_leases:
      - "Scoped field lease via cowork_execute_solo (bounded call budget and expiry)"
    notes: "Native in-page Cowork bridge (level 1b); extension steps aside; click right stays with human unless solo lease granted."
  webmcp:
    status: native
    tools: [cowork_read_focus, cowork_request_context, cowork_offer_action, cowork_read_presence, cowork_execute_solo, cowork_read_changes, cowork_read_feedback, cowork_read_turn, cowork_reply_turn]
    notes: "Tools registered via browser navigator.modelContext; skipped in favor of cowork_protocol authority."
  api_cli:
    status: absent
    shortcuts: []
  url_shortcuts:
    - "https://ellmos-ai.github.io/cowork-protocol/apps/formbuilder-showcase/"
  ui_fallback_reason: "Preferred channel cowork_protocol skips screenshots and raw UI clicking; UI fallback is only needed if protocol session disconnects."
forbidden_zones:
  - "Never authorize or click-accept an agent's own cowork_offer_action proposal (human click-authenticated only)"
  - "Never act outside an active, unexpired solo lease when human work mode is present/advising"
---

## View: Bounded Collaboration Surface (`#cowork-focus`)
- **Entry:** Connect via `cowork_read_presence` and `cowork_read_focus` (do NOT take full-page screenshots)
- **Precondition:** Check human/agent work mode via `cowork_read_presence` before proposing or acting
- **Elements:**
  - `Focused field` (`textbox`, section `Cowork attention lens`): read bounded 350-char focus packet via `cowork_read_focus`
  - `Related context` (`region`, section `Cowork attention lens`): request one bounded 1200-char expansion via `cowork_request_context`
  - `Offer queue` (`region`, section `Bridge panel`): propose exact visible value via `cowork_offer_action` (human executes)
- **Verify:** Causal latest-only receipt returned via `cowork_read_changes` and `cowork_read_feedback`.
