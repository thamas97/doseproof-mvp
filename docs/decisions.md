# Team decisions

Shared MVP contract revision 0.1: prepared, team agreement pending.
Teaching settings and thresholds: review pending.
All runtime acceptance: Not run.
Human review and actual command/source boundaries must be recorded here; no agreement has been invented.

Membership: Tranos GitHub account tranosmau is approved for invitation. Emmanuel GitHub invitation is explicitly deferred by Thabani.

## DPM-11 implementation proposal — 29 October 2026

Prepared for Emmanuel's review, not agreed: local `EvidenceStore` interface and
migration 001 described in [the storage handoff](dpm-11-storage.md). Proposed
logical identity is `(run_id, source_id, event_id)`; every attempt remains a
separate immutable raw receipt. Initially normalized envelopes preserve source
JSON unchanged; no unit conversion/source-time replacement is introduced.
Payload transformation requires a reviewed extension. Existing event/register
contracts and baseline settings are unchanged. Storage tests/fixture readback
have executed; genuine source capture, collector integration, Tranos confirmation
and Emmanuel acceptance remain pending.

## Integrated evidence-path proposal — 31 October 2026

The new integration branch assembles pending PRs #1–#3 and implements the local
collector and read-only evidence desk. See [the integration guide](integrated-evidence-path.md).
The unchanged source envelope is preserved. Additive GET endpoints for runs,
original receipts and validation errors expose traceability. Five-second future
clock tolerance and the narrow same-step sensor/model rule are proposed for team
review; no approval or production-safety conclusion is implied. Parent tasks and
full MVP scenario acceptance remain pending until actual evidence and human review.

## Layers 1–8 hardening & SDLC proposal — pending team review

Prepared for team review; none of the shared contract files
(`contracts/event-envelope.schema.json`, `contracts/baseline.json`, or the
six-table SQLite category contract) were altered silently:

- **Layer 1 & FUXA:** Atomic Operator Desk request persistence (`desk-state.json`
  alongside `desk-audit.jsonl`, cleared on run reset), replay-publisher exit when
  historical spools finish, `MVP_EVIDENCE_DIR` override support, unified FUXA
  default ports (`1881`/`1502`/`5000`/`5002`) with no personal paths, and
  `plant-model` `source_heartbeat` events (`paused` / `running`) on pause/resume.
- **Layers 2–3:** Persistent single-writer `EvidenceStore` reuse behind the
  collector's write lock (avoiding per-POST migration overhead) and explicit
  producer/payload validation for `source_heartbeat` (`status` in
  `ok`/`running`/`paused`/`degraded`, `change_id` must be `null`).
- **Layers 4–6:** SQLite Migration `003_indexes.sql` adding lookup/expression
  indexes and WAL mode after schema verification (exact six-table contract
  preserved); verdict `status_history` preserved inside `finding_json`;
  `run_id`-scoped conflict lookups; and three independent rules exposed under
  additive `GET /api/assurance`: `unannounced-pump-fault-v1`,
  `unannounced-sensor-gap-v1`, and `delayed-response-v1` (verifying the contract
  4-step transport delay and 20%/step curve).
- **Layers 7–8:** `/api/sources` anchored on `source_health` with
  `simulation_paused` detection, `event_type` filtering on `/api/events`,
  single-request atomic `GET /api/summary`, and the upgraded read-only evidence
  dashboard showing pause banners, change/fault assurance cards, and autonomous
  checks.
- **SDLC & tooling:** Ephemeral test ports (`tests/support.py`), lockfile guard
  (`scripts/setup-python.ps1 -UpdateLock`), cross-platform launcher
  (`scripts/start_mvp.py`), GitHub Actions CI (`.github/workflows/ci.yml`), and
  automated system-boundary + browser UI tests.

- **Live 4-Threat Defense Evasion Demo & SOC Upgrade:** Added direct-Modbus FUXA
  Target Profile (`fuxa/doseproof-target-profile.fuxap` with 5 native threshold
  alarms polling `127.0.0.1:1502`), live plant scenario executor (`plant/scenarios.py`
  + loopback `MVP_DEMO_MODE=1` presenter console on `:5000/scenarios`), four
  rule-backed defense-evasion checks (`evasion-reporting-blocked-v1`,
  `evasion-sensors-miss-delivery-v1`, `evasion-trusted-spoof-v1`,
  `evasion-audit-silent-v1`), read-only `GET /api/report?format=json|md` and
  `GET /intake/health`, single-command orchestrator (`scripts/start_demo.py`),
  and the 4-tab dark SOC/SIEM dashboard (`dashboard/`). Shared `contracts/` files
  and the 6-table SQLite schema remain unchanged.

Human peer review, Emmanuel's GitHub onboarding, contract ratification, and
`AC-00`–`AC-10` human acceptance remain **Pending / Not run**.
