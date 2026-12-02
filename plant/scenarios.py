"""Live reproducible 4-threat defense evasion scenarios executed directly on the simulated plant.

Educational simulation only. Every scenario drives the real PlantModel, SensorAdapter,
read-only Modbus observer (127.0.0.1:1502 for FUXA), and contract-valid event publisher
(127.0.0.1:5001 for DoseProof when running). Works cleanly both with DoseProof offline
(Stage 1 Vulnerable Baseline) and with DoseProof active (Stage 3 Moat Proof).
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from datetime import datetime, timezone

from plant.desk import DeskError
from plant.desk_users import USERS

log = logging.getLogger("plant.scenarios")

SCENARIO_CATALOG = [
    {
        "id": "BASELINE",
        "code": "BASELINE",
        "title": "Clean Baseline (Reset)",
        "short": "Clean green baseline: 15 mg/s feed, 1.00 mg/L residual, Sensor A & B agreeing.",
        "mitre_ics": [],
        "fuxa_effect": "All values green; 0 active FUXA alarms.",
        "doseproof_effect": "All 4 threat monitors CLEAR; sensor/model consistency PASS.",
    },
    {
        "id": "THREAT-01",
        "code": "THREAT-01",
        "title": "Unauthorized Insider Change + Sensor Silencing",
        "short": "Operator Tranos pushes 20 mg/s with approval_id=null and silences Sensor A reporting.",
        "mitre_ics": ["T0859", "T1692.001 (T0855)", "T1691.002 (T0804)"],
        "fuxa_effect": "EVADED: 20 mg/s is below FUXA high-feed limit (26 mg/s) and FUXA has no approval check; Sensor A freezes until a late low-priority stale warning.",
        "doseproof_effect": "Instant CRITICAL THREAT-01 (unapproved command) + EVASION-01 (reporting blocked) with immutable command/ack receipts.",
    },
    {
        "id": "THREAT-02",
        "code": "THREAT-02",
        "title": "Manipulated Approved Setting (Silent Under-Delivery)",
        "short": "Supervisor approves 20 mg/s, then attacker secretly cuts physical pump delivery to 50% (10 mg/s) while pump stays RUNNING.",
        "mitre_ics": ["T0836", "T0831", "T0835"],
        "fuxa_effect": "EVADED: Pump stays GREEN (RUNNING), accepted feed stays 20 mg/s, sensors initially read normal (~1.00 mg/L); PUMP_STOPPED never fires.",
        "doseproof_effect": "Instant CRITICAL THREAT-02 (delivery 10 vs accepted 20 mg/s) + EVASION-02 (sensors miss delivery cut) + delayed-curve check.",
    },
    {
        "id": "THREAT-03",
        "code": "THREAT-03",
        "title": "Sensor Manipulation (Trusted-Flag Spoof + Log Rewrite)",
        "short": "Sensor A is spoofed to 5.00 mg/L while keeping quality=good and age=0s, plus a conflicting event-ID tamper attempt.",
        "mitre_ics": ["T1692.002 (T0856)", "T0832", "T1562.001"],
        "fuxa_effect": "MISLED: FUXA fires HIGH-HIGH Chlorine Overdose panic alarm (5.00 mg/L) because it trusts quality=good with no physics/peer check.",
        "doseproof_effect": "Instant CRITICAL THREAT-03 (Sensor A 5.00 vs model & Sensor B 1.00) + EVASION-03 (trusted-flag spoof) + 409 tamper conflict retained.",
    },
    {
        "id": "THREAT-04",
        "code": "THREAT-04",
        "title": "Concealed Activity (Silent PLC Write / Missing Audit Trail)",
        "short": "Accepted feed jumps directly from 15 to 24 mg/s inside the controller with zero Operator Desk request, approval, command, or ack.",
        "mitre_ics": ["T0872", "T0878", "T0831"],
        "fuxa_effect": "COMPLETELY BLIND: Accepted=24, Delivery=24 (< 26 limit), Pump RUNNING, Sensors GOOD — 0 FUXA alarms while audit trail is empty.",
        "doseproof_effect": "Instant CRITICAL THREAT-04 (concealed setting change, zero authorization trail) + EVASION-04 (desk audit channel silent).",
    },
]

VALID_SCENARIOS = {item["id"] for item in SCENARIO_CATALOG}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _try_post_conflict(collector_url: str, original_event: dict) -> bool:
    """Attempt a tampered replay reusing an existing Sensor A event_id.

    Silently returns False if the collector is offline (e.g., Stage 1 Vulnerable Baseline).
    When DoseProof is active, the collector returns 409 and retains both raw receipts.
    """
    tampered = json.loads(json.dumps(original_event))
    tampered["payload"]["value"] = 9.99
    body = json.dumps(tampered, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(
        collector_url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            return resp.status in (200, 201, 409)
    except urllib.error.HTTPError as exc:
        return exc.code == 409
    except OSError:
        return False


def _flush_outbox_best_effort(plant, timeout_s: float = 2.0) -> None:
    """Give the publisher thread a short moment to push queued events if collector is online."""
    import time
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not plant.publisher.has_pending_records(plant.publisher.jsonl_path):
            return
        time.sleep(0.05)


def execute_live_scenario(plant, scenario_id: str, *, actor_id: str = "tranos", use_controller: bool = True) -> dict:
    """Run BASELINE or THREAT-01..THREAT-04 directly on the live Plant instance.

    Thread-safe with respect to the 1-second tick loop via plant._tick_lock.
    Must be called from a worker thread (not the asyncio loop thread) when use_controller=True
    so Modbus TCP commands to the private controller (127.0.0.1:1503) complete without deadlock.
    """
    code = (scenario_id or "").strip().upper()
    if code in ("RESET", "CLEANUP", "0"):
        code = "BASELINE"
    if code not in VALID_SCENARIOS:
        raise DeskError(f"Unknown scenario '{scenario_id}'. Choose BASELINE or THREAT-01..THREAT-04.")

    with plant._tick_lock:
        # 1. Start a fresh run without deleting prior evidence.
        run_id = plant.reset_run_unlocked(start_paused=True)
        plant.active_threat = None
        plant.triggered_at_utc = None
        plant.scenario_note = ""

        # 2. Establish clean baseline steps before any threat fires.
        baseline_ticks = 3 if code != "THREAT-02" else 2
        for _ in range(baseline_ticks):
            plant.tick_unlocked()

        if code == "BASELINE":
            plant.active_threat = None
            plant.triggered_at_utc = _utc_now_iso()
            plant.scenario_note = "Clean green baseline running (15.00 mg/s feed, 1.00 mg/L residual, Sensor A & B agreeing)."
            plant.paused = False
            result = _status_payload(plant, code, "Reset to clean green baseline.")
            return result

        # Temporarily ensure lab_mode is enabled for the explicit THREAT-01 lab-unapproved execution
        prev_lab_mode = plant.desk.lab_mode

        if code == "THREAT-01":
            # Authorized operator Tranos bypasses supervisor approval -> 20 mg/s + silences Sensor A
            plant.desk.lab_mode = True
            try:
                if use_controller:
                    plant.desk.execute_lab(
                        USERS["tranos"],
                        20.0,
                        "THREAT-01 simulated insider bypass: 20 mg/s sent with approval_id=null; Sensor A silenced.",
                    )
                else:
                    _execute_lab_in_memory(plant, 20.0)
            finally:
                plant.desk.lab_mode = prev_lab_mode
            plant.sensor_a_suppressed = True
            plant.active_threat = "THREAT-01"
            plant.triggered_at_utc = _utc_now_iso()
            plant.scenario_note = (
                "THREAT-01 active: Tranos pushed 20.00 mg/s with NO approval and silenced Sensor A. "
                "FUXA sees 20 mg/s (< 26 limit) with no approval alert; DoseProof flags THREAT-01 + EVASION-01."
            )
            # Emit 2 immediate post-attack steps so plant-model & sensor-b advance while sensor-a is silent
            plant.tick_unlocked()
            plant.tick_unlocked()
            plant.paused = False

        elif code == "THREAT-02":
            # Legitimate 2-person approval (Emmanuel -> Thabani -> Tranos) to 20 mg/s,
            # followed by covert pump delivery tampering (factor = 0.5 -> 10 mg/s actual delivery, pump still RUNNING!)
            req = plant.desk.create_request(USERS["emmanuel"], 20.0)
            plant.desk.approve(USERS["thabani"], req.request_id)
            if use_controller:
                plant.desk.execute(USERS["tranos"], req.request_id)
            else:
                _execute_approved_in_memory(plant, req)
            # Attacker secretly halves physical pump delivery while accepted_feed stays 20.0 and pump stays RUNNING
            plant.model.set_delivery_factor(0.5)
            plant.active_threat = "THREAT-02"
            plant.triggered_at_utc = _utc_now_iso()
            plant.scenario_note = (
                "THREAT-02 active: Approved 20.00 mg/s setting tampered — pump stays RUNNING but actual delivery cut to 10.00 mg/s (50%). "
                "FUXA pump alarm stays silent; DoseProof catches delivery mismatch + EVASION-02 immediately."
            )
            plant.tick_unlocked()
            plant.tick_unlocked()
            plant.paused = False

        elif code == "THREAT-03":
            # Capture step-3 Sensor A event to build a realistic 409 event_identity_conflict tamper attempt
            step3_sensor_a = _find_latest_event(plant.publisher.jsonl_path, "sensor-a", "sensor_observation")
            # Flush baseline first so original step-3 receipt lands in collector before the conflicting rewrite attempt
            if step3_sensor_a is not None:
                _flush_outbox_best_effort(plant, timeout_s=1.5)
                _try_post_conflict(plant.settings.collector_url, step3_sensor_a)
            # Attacker spoofs Sensor A to 5.00 mg/L while maintaining quality='good' and fresh age=0s
            plant.sensor_a.spoof_mg_l = 5.00
            plant.active_threat = "THREAT-03"
            plant.triggered_at_utc = _utc_now_iso()
            plant.scenario_note = (
                "THREAT-03 active: Sensor A spoofed to 5.00 mg/L with quality=good (plus 409 event-ID rewrite attempt). "
                "FUXA triggers a false HIGH-HIGH overdose alarm; DoseProof exposes spoof + EVASION-03 + 409 conflict."
            )
            plant.tick_unlocked()
            plant.tick_unlocked()
            plant.paused = False

        elif code == "THREAT-04":
            # Concealed activity: direct silent controller setpoint jump 15 -> 24 mg/s with ZERO Operator Desk trail
            plant.model.set_requested_feed(24.0)
            plant.model.set_accepted_feed(24.0)
            plant.active_threat = "THREAT-04"
            plant.triggered_at_utc = _utc_now_iso()
            plant.scenario_note = (
                "THREAT-04 active: Accepted feed silently altered 15.00 -> 24.00 mg/s directly on controller with ZERO desk/approval events. "
                "FUXA shows 0 alarms (24 < 26 limit, delivery matches); DoseProof catches concealed change + EVASION-04."
            )
            plant.tick_unlocked()
            plant.tick_unlocked()
            plant.paused = False

        plant.desk._audit(
            USERS.get(actor_id, USERS["tranos"]),
            f"scenario:{code}",
            "recorded",
            f"{run_id}: {plant.scenario_note}",
        )
        return _status_payload(plant, code, plant.scenario_note)


def _execute_lab_in_memory(plant, feed_mg_s: float) -> None:
    """Fallback used only in unit tests when the Modbus controller loop is not started."""
    prev_exec = plant.desk._execute
    def _direct(command_id, change_id, feed, _expires):
        from plant.controller import PendingCommand
        plant._controller_accept(PendingCommand(1, command_id, change_id, feed, _expires))
    plant.desk._execute = _direct
    try:
        plant.desk.execute_lab(
            USERS["tranos"],
            feed_mg_s,
            "THREAT-01 simulated insider bypass: 20 mg/s sent with approval_id=null; Sensor A silenced.",
        )
    finally:
        plant.desk._execute = prev_exec


def _execute_approved_in_memory(plant, req) -> None:
    """Fallback used only in unit tests when the Modbus controller loop is not started."""
    prev_exec = plant.desk._execute
    def _direct(command_id, change_id, feed, _expires):
        from plant.controller import PendingCommand
        plant._controller_accept(PendingCommand(1, command_id, change_id, feed, _expires))
    plant.desk._execute = _direct
    try:
        plant.desk.execute(USERS["tranos"], req.request_id)
    finally:
        plant.desk._execute = prev_exec


def _find_latest_event(jsonl_path, source_id: str, event_type: str) -> dict | None:
    if not jsonl_path.is_file():
        return None
    found = None
    for line in jsonl_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if obj.get("source_id") == source_id and obj.get("event_type") == event_type:
            found = obj
    return found


def _status_payload(plant, code: str, message: str) -> dict:
    s = plant.model.state()
    return {
        "ok": True,
        "scenario": code,
        "run_id": plant.run_id,
        "paused": plant.paused,
        "active_threat": plant.active_threat,
        "triggered_at_utc": plant.triggered_at_utc,
        "message": message,
        "plant_state": {
            "sim_step": s.sim_step,
            "flow_l_s": round(s.flow_l_s, 3),
            "requested_feed_mg_s": round(s.requested_feed_mg_s, 3),
            "accepted_feed_mg_s": round(s.accepted_feed_mg_s, 3),
            "actual_delivery_mg_s": round(s.actual_delivery_mg_s, 3),
            "pump_running": s.pump_running,
            "modeled_residual_mg_l": round(s.modeled_residual_mg_l, 4),
            "sensor_a_suppressed": plant.sensor_a_suppressed,
            "sensor_a_spoof_mg_l": plant.sensor_a.spoof_mg_l,
            "delivery_factor": plant.model.delivery_factor,
        },
    }
