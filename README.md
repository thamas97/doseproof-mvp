# DoseProof MVP

Private three-person educational workspace for Thabani, Tranos and Emmanuel. Target: 3 November 2026; professor review: 4 November. Four hours per person each day from 29 October through 3 November, including the weekend: 72 total team-hours.

## How DoseProof works in 60 seconds

Imagine a simulated toy water treatment plant that adds chlorine to clean water. DoseProof is a **read-only security camera and detective** watching that plant — it **never touches the controls** or commands the pump.

1. **Layer 1 — Simulated Plant (`plant/` + FUXA):** A local water model, dosing pump, two water sensors (A and B), a private controller, and a 2-person Operator Desk where one person asks for a dose change, a second person approves it, and the operator sends it.
2. **Layer 2 — Collector (`monitor/collector_app.py`):** Receives copied event receipts over local HTTP (`127.0.0.1:5001`) and saves the exact untouched wire bytes first so nothing is ever lost.
3. **Layer 3 — Validator (`monitor/validation.py`):** Checks every receipt against the shared contract (valid JSON, UTC time, units, allowed sender, no forged payloads). Bad receipts stay locked in storage with an error note.
4. **Layers 4 & 5 — Linking, Health & Rules (`monitor/processing.py`, `monitor/assurance.py`):** Connects related clues (request → approval → command → acknowledgement → water readings), tracks source freshness and pause heartbeats, and grades checks as `PASS`, `FAIL`, `PENDING`, or `UNVERIFIED` with clickable proof.
5. **Layer 6 — Evidence Vault (`monitor/storage.py`):** A 6-table SQLite vault with immutability triggers so original evidence can never be edited or deleted.
6. **Layers 7 & 8 — Read-Only API & Dashboard (`monitor/api_app.py`, `dashboard/`):** A strictly read-only web app (`127.0.0.1:5002`) showing live charts, alerts, approval/fault checks, and exact original receipts.

## Current status

This integration branch builds on the pending PR stack (PR #7, DPM-18, PR #8, PR #9) to connect the simulated plant, Operator Desk, FUXA process view, validating collector, SQLite storage, read-only evidence API, and upgraded operations dashboard. It adds autonomous pump/sensor fault checks, delayed water-response verification, pause heartbeats, single-request summary polling, and CI automation. All shared-contract extensions remain proposed for team review, and human peer review / `AC-00`–`AC-10` acceptance remain pending. See [the integrated evidence-path guide](docs/integrated-evidence-path.md) and [team decisions](docs/decisions.md) for boundaries and review status.

## Start here

- [Complete runbook](docs/runbook.md)
- [Word runbook](docs/DoseProof_Three_Person_MVP_Runbook.docx) and [matching PDF](docs/DoseProof_Three_Person_MVP_Runbook.pdf)
- [Confluence runbook and downloads](https://mail-team-bpbflevn.atlassian.net/wiki/spaces/D/pages/4161538)
- [Daily task index](docs/task-index.md)
- [AI prompt pack](docs/ai-prompts.md)
- [Shared contract brief](contracts/README.md)
- [Jira board](https://mail-team-bpbflevn.atlassian.net/jira/software/projects/DPM/boards/2) and [timeline](https://mail-team-bpbflevn.atlassian.net/jira/software/projects/DPM/boards/2/timeline)
- [Contribution workflow](CONTRIBUTING.md)

## Ownership

Tranos: layer 1 and FUXA. Emmanuel: layers 2 to 5. Thabani: layers 6 to 8 and integration. Human review rotates: Thabani reviews Tranos; Tranos reviews Emmanuel; Emmanuel reviews Thabani.

## Repository structure

plant/ holds operator/controller/model/sensor and publisher work; monitor/ holds collection, validation, linking, health, rules, SQLite and GET API; dashboard/ holds the evidence display; contracts/ holds shared interfaces; tests/ holds checks; fuxa/ holds saved exports; scripts/ holds local helpers; docs/ holds the runbook; evidence/ documents local captures ignored by Git.

## Boundaries

All equipment is simulated. DoseProof consumes copies and sends no dosing commands. FUXA is a read-only process view. Shared software sensors and one host are not independent physical measurements or production isolation. Teaching values are not real treatment operating limits.

The original [DoseProof repository](https://github.com/thamas97/doseproof) and DOS Jira project are unchanged. No license is selected for this private MVP repository.
