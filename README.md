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

`main` unifies the simulated water plant & Operator Desk (`plant/`), the direct-Modbus FUXA SCADA Target Profile (`fuxa/doseproof-target-profile.fuxap` with 5 native threshold alarms), the validating passive collector and immutable 6-table SQLite vault (`monitor/`), and the 4-tab dark SOC/SIEM console (`dashboard/`) with live FUXA-vs-DoseProof defense-evasion correlation, MITRE ATT&CK for ICS mapping, forensic report export, and CI automation. All shared-contract extensions remain documented for team review, and human peer review / `AC-00`–`AC-10` acceptance remain pending.

## Live 4-Threat Defense Evasion Demo (One Command)

Follow [DEMO_RUNBOOK.md](DEMO_RUNBOOK.md) or launch all 4 services (with automatic FUXA profile loading) using:

```bash
python3 scripts/start_demo.py --fresh-db
```

- **Operator Desk & Live Threat Console:** `http://127.0.0.1:5000/scenarios` (two-person approval desk at `/login`)
- **FUXA SCADA Target Profile:** `http://127.0.0.1:1881` (direct Modbus TCP `127.0.0.1:1502`)
- **DoseProof SOC / SIEM Console:** `http://127.0.0.1:5002` (strictly passive `GET`-only)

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
