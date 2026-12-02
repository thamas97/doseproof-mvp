# DoseProof Live 4-Threat Defense Evasion Demo Runbook

One command launches the entire 3-surface demonstration on `127.0.0.1` and automatically loads the Modbus SCADA Target Profile + 5 native alarms into FUXA.

## Quick Start

### Option A — Full 3-Surface Demo (Fastest)
```powershell
# Windows PowerShell
.\.venv\Scripts\python.exe scripts\start_demo.py --fresh-db
```
```bash
# Linux / macOS
python3 scripts/start_demo.py --fresh-db
```

### Option B — Live Stage 1 (Vulnerable Baseline) → Stage 3 (Turn On DoseProof)
1. **Terminal 1 (Stage 1 — Vulnerable Plant + FUXA, NO DoseProof):**
   ```bash
   python3 scripts/start_demo.py --vulnerable-only
   ```
   Open **FUXA SCADA (`http://127.0.0.1:1881`)** and the **Live Threat Console (`http://127.0.0.1:5000/scenarios`)**.
2. **Terminal 2 (Stage 3 — Activate DoseProof Passive SOC Live):**
   ```bash
   python3 scripts/start_demo.py --monitor-only --fresh-db
   ```
   Open **DoseProof SOC (`http://127.0.0.1:5002`)** side-by-side with FUXA (`:1881`).

## Open These 3 Browser Windows

| Surface | URL | Role in Live Demo |
| --- | --- | --- |
| **1. Operator Desk & Threat Console** | `http://127.0.0.1:5000/scenarios` | 1-click execution & baseline reset for all 4 live threat scenarios (2-person approval desk at `/login`). |
| **2. FUXA SCADA Target Profile** | `http://127.0.0.1:1881` | Direct Modbus TCP (`127.0.0.1:1502`) process mimic + 5 SCADA threshold alarms — demonstrates defense evasion blind spots. |
| **3. DoseProof SOC / SIEM Console** | `http://127.0.0.1:5002` | Strictly passive (`GET`-only) detection, FUXA-vs-DoseProof contrast, MITRE ATT&CK ICS mapping, escalation & SHA-256 receipts. |

*(Optional CLI trigger against the live plant: `python3 scripts/run-demo-scenarios.py --live`)*

## Live 4-Scenario Script

1. **Baseline (Green):** Confirm FUXA (`:1881`) shows `10.00 L/s`, `15.00 mg/s` accepted & delivery, `1.00 mg/L` Sensor A & B, **0 FUXA alarms**; DoseProof (`:5002` Tab 01) shows `BASELINE CLEAR · 0 THREATS`.
2. **THREAT-01 · Insider Bypass + Sensor Silence** (`T0859`, `T1692.001 / T0855`, `T1691.002 / T0804`):
   - Click **Execute THREAT-01 Live**.
   - **FUXA:** Accepted jumps to `20.00 mg/s` (< `26 mg/s` high limit) with **ZERO unauthorized-change alarm**; Sensor A freezes until a late low-priority `SENSOR_A_STALE` warning at 10s.
   - **DoseProof:** Instantly fires `CRITICAL THREAT-01` (`approval_id=null`) + `EVASION-01` (reporting blocked).
3. **THREAT-02 · Manipulated Approved Setting (50% Delivery Cut)** (`T0836`, `T0831`, `T0835`):
   - Click **Execute THREAT-02 Live**.
   - **FUXA:** Supervisor approved `20.00 mg/s`; pump stays **GREEN (`RUNNING`)** and `PUMP_STOPPED` **never fires** while actual delivery is cut to `10.00 mg/s`.
   - **DoseProof:** Catches delivery mismatch (`10` vs `20 mg/s`) + `EVASION-02` on the first tick (`<1.5s`).
4. **THREAT-03 · Trusted-Flag Sensor Spoof + 409 Rewrite Conflict** (`T1692.002 / T0856`, `T0832`, `T1562.001`):
   - Click **Execute THREAT-03 Live**.
   - **FUXA:** Fires a **RED `HIGH-HIGH` Chlorine Overdose false panic alarm (`5.00 mg/L`)** because Sensor A still claims `quality=good (0)`.
   - **DoseProof:** Exposes Sensor A spoof against modeled water + peer Sensor B (`~1.00 mg/L`), flags `EVASION-03`, and shows the retained `409 event_identity_conflict` receipt in Tab 04.
5. **THREAT-04 · Concealed Activity (Silent PLC Write)** (`T0872`, `T0878`, `T1562.006`):
   - Click **Execute THREAT-04 Live**.
   - **FUXA:** Accepted & delivery jump to `24.00 mg/s` (< `26 mg/s` limit) — **0 FUXA alarms, completely blind**.
   - **DoseProof:** Instantly flags `CRITICAL THREAT-04` + `EVASION-04` (zero Operator Desk authorization trail).
6. **Triage & Forensic Report (Tab 02 + Tab 04):**
   - Click **Triage →** on Tab 01 → enter Investigator name → click **Escalate Now** → click **Report .MD** or **Report .JSON** for a SHA-256-indexed forensic brief → click **Reset to Green Baseline** on `:5000/scenarios`.
