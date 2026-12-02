"""Assess action records, labelled demo faults and autonomous threat checks using saved evidence only."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from monitor.storage import _utc_now
from monitor.threats import (
    EVASION_DELIVERY_RULE,
    EVASION_REPORTING_RULE,
    EVASION_RULES,
    EVASION_SILENT_AUDIT_RULE,
    enrich_threat,
)
from monitor.validation import utc_time

ACTION_RULE = 'approval-response-v1'
FAULT_RULE = 'lab-fault-response-v1'
AUTO_PUMP_RULE = 'unannounced-pump-fault-v1'
AUTO_SENSOR_RULE = 'unannounced-sensor-gap-v1'
DELAY_RULE = 'delayed-response-v1'
CONCEALED_RULE = 'concealed-change-v1'
AUTONOMOUS_RULES = (AUTO_PUMP_RULE, AUTO_SENSOR_RULE, DELAY_RULE, CONCEALED_RULE)
ACTION_TYPES = ('dose_request', 'dose_approval', 'command', 'acknowledgement', 'lab_action')
FAULTS = ('stop-pump', 'suppress-a')
BASELINE = json.loads((Path(__file__).resolve().parents[1] / 'contracts/baseline.json').read_text(encoding='utf-8'))
EVENT_ROWS = '''
    SELECT n.normalized_id, n.first_receipt_id, n.event_json, r.received_at_utc
    FROM normalized_events n JOIN raw_events r ON r.receipt_id=n.first_receipt_id
'''


def _threat(code, name, severity, escalation_target, sla_minutes, recommended_action):
    return enrich_threat({
        'code': code,
        'name': name,
        'severity': severity,
        'escalation_target': escalation_target,
        'sla_minutes': sla_minutes,
        'recommended_action': recommended_action,
    })


def _classify_action_threat(events, status, reason, conflicts):
    if status == 'PASS':
        return None
    if conflicts:
        return _threat(
            'THREAT-04', 'Conflicting / Tampered Audit Record', 'CRITICAL',
            'OT Security & Forensic Investigator', 5,
            'Compare conflicting raw receipts for this change_id and preserve full audit evidence before taking corrective action.',
        )
    command = events.get('command')
    lab = events.get('lab_action')
    is_lab = bool(lab or (command and command['payload'].get('lab_unapproved') is True))
    if is_lab:
        return _threat(
            'THREAT-01', 'Unauthorized Change by Authorized Employee', 'CRITICAL',
            'Plant Operations Supervisor & OT Security Lead', 5,
            'Verify current dosing setpoint at the pump skid, contact the executing operator immediately, and preserve command/acknowledgement receipts.',
        )
    if 'missing' in reason.lower() or 'waiting for' in reason.lower() or 'no matching' in reason.lower():
        if 'command' in events or 'acknowledgement' in events:
            sev = 'CRITICAL' if status == 'UNVERIFIED' else 'HIGH'
            return _threat(
                'THREAT-04', 'Concealed Activity (Missing Audit Trail)', sev,
                'Forensic Investigator, Plant Manager & OT Security', 5 if sev == 'CRITICAL' else 15,
                'A dosing change occurred without a complete authorization record. Escalate to determine who authorized the change and inspect missing desk/approval logs.',
            )
        return None
    if 'manipulated' in reason.lower() or 'does not match' in reason.lower() or 'contradict' in reason.lower():
        return _threat(
            'THREAT-02', 'Manipulation of Approved Equipment Settings', 'CRITICAL',
            'Plant Operations Supervisor & Controls Engineer', 5,
            'Executed or controller-accepted feed disagrees with supervisor approval. Verify physical pump setpoint and audit PLC/controller access logs.',
        )
    return _threat(
        'THREAT-02', 'Dosing Authorization / Control Anomaly', 'HIGH',
        'Plant Operations Supervisor', 15,
        'Review all action receipts in this change chain and verify controller state.',
    )


def evidence_rows(conn, query, params):
    return [{**dict(row), 'event': json.loads(row['event_json'])}
            for row in conn.execute(EVENT_ROWS + query, params)]


def reference(row):
    event = row['event']
    return {'event_id': event['event_id'], 'source_id': event['source_id'],
            'receipt_id': row['first_receipt_id'], 'normalized_id': row['normalized_id']}


def conflict_receipts(conn, rows):
    if not rows:
        return []
    run_ids = sorted({r['event']['run_id'] for r in rows})
    identities = {(r['event']['run_id'], r['event']['source_id'], r['event']['event_id']) for r in rows}
    placeholders = ','.join('?' for _ in run_ids)
    receipts = []
    for row in conn.execute(
        f"SELECT DISTINCT r.receipt_id, r.body FROM validation_errors e "
        f"JOIN raw_events r ON r.receipt_id=e.receipt_id "
        f"WHERE e.code=? AND json_extract(CAST(r.body AS TEXT), '$.run_id') IN ({placeholders})",
        ('event_identity_conflict', *run_ids),
    ):
        event = json.loads(row['body'])
        if (event['run_id'], event['source_id'], event['event_id']) in identities:
            receipts.append({'receipt_id': row['receipt_id'], 'source_id': event['source_id'],
                             'event_id': event['event_id'], 'meaning': 'Conflicting source identity'})
    return receipts


def save(conn, rule, run_id, change_id, rows, outcome, *, scope, deadline=None, conflicts=(), verdict_key=None, extra=None):
    status, reason = outcome
    key = change_id if verdict_key is None else verdict_key
    identifier = rule + ':' + json.dumps([run_id, key], separators=(',', ':'))
    references = [reference(row) for row in rows] + list(conflicts)
    finding = {'rule_id': rule, 'run_id': run_id, 'change_id': change_id, 'status': status,
               'reason': reason, 'scope': scope, 'deadline_utc': deadline.isoformat() if deadline else None,
               'supporting_records': references, 'urgency': 'attention' if status in ('FAIL', 'UNVERIFIED') else 'information',
               'confidence': 'supported' if status in ('PASS', 'FAIL') else 'insufficient'}
    if extra:
        finding.update(extra)
    previous = conn.execute('SELECT status, reason, recorded_at_utc, finding_json FROM verdicts WHERE verdict_id=?', (identifier,)).fetchone()
    history = []
    if previous:
        prev_finding = json.loads(previous['finding_json'])
        prev_comparable = {k: v for k, v in prev_finding.items() if k != 'status_history'}
        if prev_comparable == finding:
            return
        history = list(prev_finding.get('status_history', []))
        if not history:
            history = [{'status': previous['status'], 'recorded_at_utc': previous['recorded_at_utc'], 'reason': previous['reason']}]
    now = _utc_now()
    if not history or history[-1]['status'] != status or history[-1]['reason'] != reason:
        history.append({'status': status, 'recorded_at_utc': now, 'reason': reason})
    finding['status_history'] = history
    content = json.dumps(finding)
    with conn:
        conn.execute('INSERT INTO linked_evidence VALUES (?,?,?,?,?,?) ON CONFLICT(evidence_id) '
                     'DO UPDATE SET recorded_at_utc=excluded.recorded_at_utc,evidence_json=excluded.evidence_json',
                     (identifier, run_id, change_id, rows[0]['first_receipt_id'], now, json.dumps(references)))
        conn.execute('INSERT INTO verdicts VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(verdict_id) '
                     'DO UPDATE SET status=excluded.status,reason=excluded.reason,recorded_at_utc=excluded.recorded_at_utc,'
                     'finding_json=excluded.finding_json',
                     (identifier, run_id, rule, status, reason, identifier, now, content))


def assess_action(events, deadline, now):
    command = events.get('command')
    lab = events.get('lab_action')
    is_lab = bool(lab or (command and command['payload'].get('lab_unapproved') is True))
    expected = ('lab_action', 'command', 'acknowledgement') if is_lab else (
        'dose_request', 'dose_approval', 'command', 'acknowledgement')
    if is_lab and any(kind in events for kind in ('dose_request', 'dose_approval')):
        return 'FAIL', 'The lab change unexpectedly contains a request or approval record.'
    if any(kind not in events for kind in expected):
        missing = ', '.join(kind.replace('_', ' ') for kind in expected if kind not in events)
        return ('PENDING', f'Waiting for {missing} within the evidence window.') if now < deadline else (
            'UNVERIFIED', f'The evidence window ended with no matching {missing}.')
    ordered = [events[kind] for kind in expected]
    if any(utc_time(a['source_timestamp_utc']) > utc_time(b['source_timestamp_utc']) or a['sim_step'] > b['sim_step']
           for a, b in zip(ordered, ordered[1:])):
        return 'FAIL', 'The original timestamps or steps contradict the action sequence.'
    c, ack = command['payload'], events['acknowledgement']['payload']
    if c['command_id'] != ack['command_id'] or not ack['accepted'] or c['requested_feed_mg_s'] != ack['accepted_feed_mg_s']:
        if not is_lab and 'dose_approval' in events and ack.get('accepted') and events['dose_approval']['payload'].get('approved_feed_mg_s') != ack['accepted_feed_mg_s']:
            ap = events['dose_approval']['payload']
            return 'FAIL', (
                f"Manipulated approved setting: supervisor {ap['approver_id']} approved {ap['approved_feed_mg_s']:g} mg/s, "
                f"command sent {c['requested_feed_mg_s']:g} mg/s, but controller applied {ack['accepted_feed_mg_s']:g} mg/s."
            )
        return 'FAIL', 'The controller response rejects or does not match the command and its requested feed.'
    if utc_time(events['acknowledgement']['source_timestamp_utc']) - utc_time(command['source_timestamp_utc']) > timedelta(seconds=10):
        return 'FAIL', 'The original acknowledgement arrived outside the ten-second response window.'
    if is_lab:
        marker = lab['payload']
        if (marker.get('action') == 'lab_unapproved_change' and marker.get('approved') is False
                and c.get('lab_unapproved') is True and c['request_id'] is None and c['approval_id'] is None
                and all(marker.get(key) == c[key] for key in ('command_id', 'actor_id', 'equipment_id', 'requested_feed_mg_s'))):
            return 'FAIL', (
                f"The controller accepted a labelled lab change ({c['requested_feed_mg_s']:g} mg/s by {c['actor_id']}) "
                f"with no approval. This is the expected lab finding."
            )
        return 'UNVERIFIED', 'The lab action and command records do not establish a matching labelled lab change.'
    req, approval = events['dose_request']['payload'], events['dose_approval']['payload']
    if (req['request_id'] == approval['request_id'] == c['request_id']
            and approval['approval_id'] == c['approval_id']
            and approval['approved_feed_mg_s'] != c['requested_feed_mg_s']):
        return 'FAIL', (
            f"Manipulated approved setting: supervisor {approval['approver_id']} approved {approval['approved_feed_mg_s']:g} mg/s, "
            f"but executed command sent {c['requested_feed_mg_s']:g} mg/s (controller accepted {ack['accepted_feed_mg_s']:g} mg/s)."
        )
    if (req['request_id'] != approval['request_id'] or req['request_id'] != c['request_id']
            or approval['approval_id'] != c['approval_id'] or req['actor_id'] == approval['approver_id']
            or any(req.get(key) != approval.get(key) for key in ('equipment_id', 'chemical', 'target'))
            or not req.get('target') or req['equipment_id'] != c['equipment_id']
            or req['requested_feed_mg_s'] != approval['approved_feed_mg_s']
            or req['requested_feed_mg_s'] != c['requested_feed_mg_s']
            or utc_time(command['source_timestamp_utc']) >= utc_time(approval['expires_at_utc'])):
        return 'FAIL', 'The command does not match a separate, unexpired approval for the requested setting.'
    return 'PASS', 'The request, separate approval, command and controller response agree within the approval window.'


def evaluate_change(conn, run_id, change_id, now=None):
    now = now or datetime.now(timezone.utc)
    rows = evidence_rows(conn, 'WHERE n.run_id=? AND n.change_id=? ORDER BY r.received_at_utc', (run_id, change_id))
    rows = [row for row in rows if row['event']['event_type'] in ACTION_TYPES]
    if not rows:
        return
    events = {r['event']['event_type']: r['event'] for r in rows}
    marker = next((r for r in rows if r['event']['event_type'] == 'lab_action'
                   and r['event']['payload']['action'] in FAULTS), None)
    if marker:
        return evaluate_fault(conn, run_id, change_id, marker, rows, now)
    anchor = next((r for r in rows if r['event']['event_type'] == 'command'), rows[0])
    deadline = utc_time(anchor['received_at_utc']) + timedelta(seconds=10 if 'command' in events else 600)
    conflicts = conflict_receipts(conn, rows)
    if conflicts or len(rows) != len(events):
        outcome = 'UNVERIFIED', 'Conflicting or ambiguous records prevent verification of this action chain.'
    else:
        outcome = assess_action(events, deadline, now)
    threat = _classify_action_threat(events, outcome[0], outcome[1], conflicts)
    extra = {'threat': threat} if threat else None
    save(conn, ACTION_RULE, run_id, change_id, rows, outcome, deadline=deadline, conflicts=conflicts,
         scope='Copied approval and controller response evidence. Delivery and water measurements are separate.',
         extra=extra)


def step_observations(conn, run_id, first, last):
    return evidence_rows(conn, "WHERE n.run_id=? AND json_extract(n.event_json,'$.sim_step') BETWEEN ? AND ? "
                         "AND json_extract(n.event_json,'$.event_type') IN ('plant_feedback','sensor_observation') "
                         "ORDER BY json_extract(n.event_json,'$.sim_step'), n.source_id", (run_id, first, last))


def evaluate_fault(conn, run_id, change_id, marker_row, markers, now):
    marker = marker_row['event']
    pump = marker['payload']['action'] == 'stop-pump'
    first = int(marker['sim_step']) + 1
    last = first if pump else first + 9
    observations = step_observations(conn, run_id, first, last)
    rows = markers + observations
    conflicts = conflict_receipts(conn, rows)
    deadline = utc_time(marker_row['received_at_utc']) + timedelta(seconds=25)
    grouped = {(r['event']['source_id'], r['event']['sim_step']): r['event']['payload'] for r in observations}
    expected = [('plant-model', step) for step in range(first, last + 1)]
    if not pump:
        expected += [('sensor-b', step) for step in range(first, last + 1)]
    if conflicts or len(markers) != 1 or len(grouped) != len(observations):
        outcome = 'UNVERIFIED', 'Conflicting or ambiguous records prevent verification of this fault window.'
    elif pump and expected[0] in grouped:
        p = grouped[expected[0]]
        if p['equipment_id'] == 'dosing-pump-1' and not p['pump_running'] and p['actual_delivery_mg_s'] == 0 and p.get('accepted_feed_mg_s', 0) > 0:
            outcome = 'FAIL', f"Pump stopped: accepted setting {p['accepted_feed_mg_s']:g} mg/s, actual delivery 0 mg/s."
        else:
            outcome = 'UNVERIFIED', 'Feedback does not establish the expected stopped pump and delivery discrepancy.'
    elif not pump and any(source == 'sensor-a' for source, _step in grouped):
        outcome = 'UNVERIFIED', 'Sensor A records appeared during the requested suppression window.'
    elif not pump and all(key in grouped for key in expected):
        continuous = all(grouped['sensor-b', step]['quality'] == 'good' and
                         grouped['sensor-b', step]['equipment_id'] == 'contact-tank' and
                         grouped['plant-model', step]['equipment_id'] == 'dosing-pump-1'
                         for step in range(first, last + 1))
        reason = ('Sensor A has no sample for ten observed steps; plant and Sensor B continued.' if continuous else
                  'Sensor B or plant evidence is unreliable during the ten-step window.')
        outcome = 'UNVERIFIED', reason
    else:
        outcome = ('PENDING', 'Waiting for the fault observation window.') if now < deadline else (
            'UNVERIFIED', 'The fault observation window ended without enough corroborating records.')
    threat = None
    if outcome[0] == 'FAIL' and pump:
        threat = _threat(
            'THREAT-02', 'Equipment Delivery Failure (Stopped Pump)', 'CRITICAL',
            'Plant Operations Supervisor & Controls Engineer', 5,
            'Inspect dosing pump power/interlocks immediately; controller shows active feed while physical delivery dropped to 0 mg/s.',
        )
    elif outcome[0] == 'UNVERIFIED' and not pump:
        threat = _threat(
            'THREAT-03', 'Sensor Manipulation / Telemetry Disruption', 'HIGH',
            'Instrumentation Lead & Shift Operator', 15,
            'Sensor A telemetry stopped while Sensor B and plant continued; inspect sensor cable, power, and network tap.',
        )
    save(conn, FAULT_RULE, run_id, change_id, rows, outcome, deadline=deadline, conflicts=conflicts,
         scope='Labelled simulation fault and its bounded observation window.',
         extra={'threat': threat} if threat else None)


def evaluate_unannounced_pump(conn, run_id, step):
    """Detect a stopped pump or manipulated delivery vs accepted setting even without a lab_action marker."""
    fb_rows = evidence_rows(
        conn,
        "WHERE n.run_id=? AND n.source_id='plant-model' AND json_extract(n.event_json,'$.event_type')='plant_feedback' "
        "AND json_extract(n.event_json,'$.sim_step')=?",
        (run_id, step),
    )
    if not fb_rows:
        return
    p = fb_rows[-1]['event']['payload']
    accepted = p.get('accepted_feed_mg_s', 0)
    delivery = p['actual_delivery_mg_s']
    flow = p['flow_l_s']
    if p['equipment_id'] != 'dosing-pump-1' or accepted <= 0:
        return
    stopped_fault = (not p['pump_running']) and delivery == 0
    tampered_delivery = p['pump_running'] and flow > 0 and abs(delivery - accepted) > 0.01
    if not stopped_fault and not tampered_delivery:
        return
    if stopped_fault:
        announced = conn.execute(
            "SELECT 1 FROM normalized_events WHERE run_id=? AND json_extract(event_json,'$.event_type')='lab_action' "
            "AND json_extract(event_json,'$.payload.action')='stop-pump' "
            "AND json_extract(event_json,'$.sim_step') < ? LIMIT 1",
            (run_id, step),
        ).fetchone()
        if announced:
            return
    bad_rows = evidence_rows(
        conn,
        "WHERE n.run_id=? AND n.source_id='plant-model' AND json_extract(n.event_json,'$.event_type')='plant_feedback' "
        "AND json_extract(n.event_json,'$.payload.accepted_feed_mg_s')>0 "
        "AND ((json_extract(n.event_json,'$.payload.pump_running')=0 AND json_extract(n.event_json,'$.payload.actual_delivery_mg_s')=0) "
        "OR (json_extract(n.event_json,'$.payload.pump_running')=1 AND json_extract(n.event_json,'$.payload.flow_l_s')>0 "
        "AND abs(json_extract(n.event_json,'$.payload.actual_delivery_mg_s') - json_extract(n.event_json,'$.payload.accepted_feed_mg_s')) > 0.01)) "
        "ORDER BY json_extract(n.event_json,'$.sim_step') ASC",
        (run_id,),
    )
    if not bad_rows:
        return
    first_step = int(bad_rows[0]['event']['sim_step'])
    last_step = int(bad_rows[-1]['event']['sim_step'])
    sample_rows = bad_rows if len(bad_rows) <= 10 else [bad_rows[0], *bad_rows[-9:]]
    conflicts = conflict_receipts(conn, sample_rows)
    span = f'step {first_step}' if first_step == last_step else f'steps {first_step}–{last_step}'
    if conflicts:
        outcome = ('UNVERIFIED', 'Conflicting plant feedback prevents verification of the unannounced pump/delivery discrepancy.')
    elif stopped_fault:
        outcome = ('FAIL', f"Unannounced pump stop detected ({span}, no lab marker): accepted setting {accepted:g} mg/s, actual delivery 0 mg/s.")
    else:
        outcome = ('FAIL', f"Equipment delivery tampering detected ({span}): accepted setting {accepted:g} mg/s, but actual pump delivery is {delivery:g} mg/s.")
    threat = _threat(
        'THREAT-02', 'Manipulation of Approved Equipment Settings', 'CRITICAL',
        'Plant Operations Supervisor & Controls Engineer', 5,
        'Pump actual chemical delivery disagrees with the controller-accepted setting. Inspect dosing pump drive, stroke rate, and PLC output registers.',
    )
    save(conn, AUTO_PUMP_RULE, run_id, None, sample_rows, outcome, conflicts=conflicts,
         verdict_key='dosing-pump-1',
         scope='Independent plant-feedback check; does not rely on a lab_action marker.',
         extra={'equipment_id': 'dosing-pump-1', 'first_step': first_step, 'last_step': last_step, 'threat': threat})


def evaluate_concealed_change(conn, run_id, step):
    """Detect an accepted_feed_mg_s change in plant_feedback with no matching authorization/acknowledgement trail."""
    fb_rows = evidence_rows(
        conn,
        "WHERE n.run_id=? AND n.source_id='plant-model' AND json_extract(n.event_json,'$.event_type')='plant_feedback' "
        "AND json_extract(n.event_json,'$.sim_step') IN (?,?) "
        "ORDER BY json_extract(n.event_json,'$.sim_step') ASC",
        (run_id, step - 1, step),
    )
    by_step = {int(r['event']['sim_step']): r for r in fb_rows}
    if step not in by_step:
        return
    curr_row = by_step[step]
    curr_payload = curr_row['event']['payload']
    if 'accepted_feed_mg_s' not in curr_payload:
        return
    curr_feed = float(curr_payload['accepted_feed_mg_s'])
    if step == 1:
        prev_feed = float(BASELINE['accepted_feed_mg_s'])
        prev_row = None
    elif (step - 1) in by_step and 'accepted_feed_mg_s' in by_step[step - 1]['event']['payload']:
        prev_row = by_step[step - 1]
        prev_feed = float(prev_row['event']['payload']['accepted_feed_mg_s'])
    else:
        return
    if abs(curr_feed - prev_feed) <= 0.01:
        return
    # If an acknowledgement or lab_unapproved_change record exists for this feed change, approval-response-v1 owns it.
    has_trail = conn.execute(
        "SELECT 1 FROM normalized_events WHERE run_id=? AND json_extract(event_json,'$.sim_step') <= ? "
        "AND ((json_extract(event_json,'$.event_type')='acknowledgement' "
        "      AND json_extract(event_json,'$.payload.accepted')=1 "
        "      AND abs(json_extract(event_json,'$.payload.accepted_feed_mg_s') - ?) <= 0.01) "
        "  OR (json_extract(event_json,'$.event_type')='lab_action' "
        "      AND json_extract(event_json,'$.payload.action')='lab_unapproved_change')) LIMIT 1",
        (run_id, step, curr_feed),
    ).fetchone()
    if has_trail:
        return
    sample_rows = [r for r in (prev_row, curr_row) if r is not None]
    conflicts = conflict_receipts(conn, sample_rows)
    outcome = (
        ('UNVERIFIED', f'Conflicting plant feedback prevents verification of the concealed feed change at step {step}.')
        if conflicts else
        ('FAIL', f'Concealed activity detected at step {step}: accepted chlorine feed changed from {prev_feed:g} mg/s to {curr_feed:g} mg/s with no recorded request, approval, command, or acknowledgement trail.')
    )
    threat = _threat(
        'THREAT-04', 'Concealed Activity (Missing Audit Trail)', 'CRITICAL',
        'Forensic Investigator, Plant Manager & OT Security', 5,
        'Equipment setting changed with zero authorization trail in the evidence vault. Freeze audit logs, inspect direct PLC/local HMI access, and identify who changed the setpoint.',
    )
    save(conn, CONCEALED_RULE, run_id, None, sample_rows, outcome, conflicts=conflicts,
         verdict_key=f'step-{step}',
         scope='Independent setting-continuity check; catches equipment setpoint changes whose authorization/audit trail was omitted or suppressed.',
         extra={'sim_step': step, 'previous_feed_mg_s': prev_feed, 'observed_feed_mg_s': curr_feed, 'threat': threat})
    if not conflicts:
        ev_reason = (
            f'Defense evasion (EVASION-04): operator-desk and controller channels remained silent while accepted feed '
            f'changed {prev_feed:g} -> {curr_feed:g} mg/s at step {step}. Static SCADA threshold monitors stay blind.'
        )
        save(conn, EVASION_SILENT_AUDIT_RULE, run_id, None, sample_rows, ('FAIL', ev_reason), conflicts=conflicts,
             verdict_key=f'step-{step}',
             scope='Defense-evasion check (ICS analogue of T1562.006 / T0872). Nothing was deleted from SQLite; desk emitted zero events.',
             extra={'evasion_code': 'EVASION-04', 'pairs_with': 'THREAT-04', 'sim_step': step, 'threat': threat})


def evaluate_evasion_reporting_blocked(conn, run_id, step):
    """EVASION-01: Sensor A goes silent after an unapproved command while plant-model and Sensor B continue."""
    unapproved = evidence_rows(
        conn,
        "WHERE n.run_id=? AND json_extract(n.event_json,'$.sim_step') <= ? "
        "AND ((json_extract(n.event_json,'$.event_type')='lab_action' AND json_extract(n.event_json,'$.payload.action')='lab_unapproved_change') "
        "  OR (json_extract(n.event_json,'$.event_type')='command' AND json_extract(n.event_json,'$.payload.approval_id') IS NULL)) "
        "ORDER BY r.received_at_utc DESC LIMIT 1",
        (run_id, step),
    )
    if not unapproved:
        return
    step_rows = step_observations(conn, run_id, step, step)
    by_src = {r['event']['source_id']: r for r in step_rows}
    if 'plant-model' not in by_src or 'sensor-b' not in by_src or 'sensor-a' in by_src:
        return
    rows = [unapproved[0], by_src['plant-model'], by_src['sensor-b']]
    conflicts = conflict_receipts(conn, rows)
    reason = (
        f'Defense evasion (EVASION-01): Sensor A stopped reporting at step {step} after an unapproved command '
        f'while plant-model and Sensor B continued publishing. Masks chlorine impact on Sensor A.'
    )
    threat = _threat(
        'THREAT-01', 'Defense Evasion: Reporting Blocked During Insider Change', 'HIGH',
        'Plant Operations Supervisor & OT Security Lead', 5,
        'Rely on Sensor B and plant feedback while investigating why Sensor A stopped emitting right after an unapproved command.',
    )
    save(conn, EVASION_REPORTING_RULE, run_id, None, rows, ('FAIL', reason), conflicts=conflicts,
         verdict_key='sensor-a',
         scope='Defense-evasion check (T1691.002 / T1562.006 ICS reporting analogue). Based strictly on saved receipts.',
         extra={'evasion_code': 'EVASION-01', 'pairs_with': 'THREAT-01', 'sim_step': step, 'threat': threat})


def evaluate_evasion_sensors_miss_delivery(conn, run_id, step):
    """EVASION-02: Pump stays running & sensors agree with modeled water while actual delivery is tampered."""
    step_rows = step_observations(conn, run_id, step, step)
    by_src = {r['event']['source_id']: r for r in step_rows}
    if not all(src in by_src for src in ('plant-model', 'sensor-a', 'sensor-b')):
        return
    p = by_src['plant-model']['event']['payload']
    accepted = float(p.get('accepted_feed_mg_s') or 0.0)
    delivery = float(p.get('actual_delivery_mg_s') or 0.0)
    if not p.get('pump_running') or p.get('flow_l_s', 0) <= 0 or accepted <= 0 or abs(delivery - accepted) <= 0.01:
        return
    residual = float(p['modeled_residual_mg_l'])
    sa_val = float(by_src['sensor-a']['event']['payload']['value'])
    sb_val = float(by_src['sensor-b']['event']['payload']['value'])
    if abs(sa_val - residual) > 0.015 or abs(sb_val - residual) > 0.015:
        return
    rows = [by_src['plant-model'], by_src['sensor-a'], by_src['sensor-b']]
    conflicts = conflict_receipts(conn, rows)
    reason = (
        f'Defense evasion (EVASION-02): at step {step}, pump reports RUNNING and Sensor A ({sa_val:.3f}) & B ({sb_val:.3f}) '
        f'still track modeled water ({residual:.3f} mg/L), hiding that actual delivery ({delivery:g} mg/s) was cut below accepted feed ({accepted:g} mg/s).'
    )
    threat = _threat(
        'THREAT-02', 'Defense Evasion: Sensors & Pump Status Mask Delivery Cut', 'HIGH',
        'Plant Operations Supervisor & Controls Engineer', 5,
        'Do not rely solely on green pump-running status or sensor agreement; audit accepted feed vs. physical delivery immediately.',
    )
    save(conn, EVASION_DELIVERY_RULE, run_id, None, rows, ('FAIL', reason), conflicts=conflicts,
         verdict_key='dosing-pump-1',
         scope='Defense-evasion check (T0832 / T1562.006 ICS analogue). Sensors read water, not pump stroke.',
         extra={'evasion_code': 'EVASION-02', 'pairs_with': 'THREAT-02', 'sim_step': step, 'threat': threat})


def evaluate_unannounced_sensor_gap(conn, run_id, step):
    """Detect a 10-step silent sensor dropout even without a lab_action marker."""
    if step < 10:
        return
    first, last = int(step) - 9, int(step)
    observations = step_observations(conn, run_id, first, last)
    grouped = {}
    for row in observations:
        key = (row['event']['source_id'], int(row['event']['sim_step']))
        grouped.setdefault(key, []).append(row)
    if not all(('plant-model', s) in grouped and len(grouped['plant-model', s]) == 1
               and grouped['plant-model', s][0]['event']['payload']['equipment_id'] == 'dosing-pump-1'
               for s in range(first, last + 1)):
        return
    for missing, peer in (('sensor-a', 'sensor-b'), ('sensor-b', 'sensor-a')):
        if any((missing, s) in grouped for s in range(first, last + 1)):
            continue
        if not all((peer, s) in grouped and len(grouped[peer, s]) == 1
                   and grouped[peer, s][0]['event']['payload']['quality'] == 'good'
                   and grouped[peer, s][0]['event']['payload']['equipment_id'] == 'contact-tank'
                   for s in range(first, last + 1)):
            continue
        if missing == 'sensor-a':
            announced = conn.execute(
                "SELECT 1 FROM normalized_events WHERE run_id=? AND json_extract(event_json,'$.event_type')='lab_action' "
                "AND json_extract(event_json,'$.payload.action')='suppress-a' "
                "AND json_extract(event_json,'$.sim_step') < ? LIMIT 1",
                (run_id, last),
            ).fetchone()
            if announced:
                continue
        window_rows = [grouped[src, s][0] for s in range(first, last + 1) for src in ('plant-model', peer)]
        conflicts = conflict_receipts(conn, window_rows)
        reason = (f'Unannounced sensor gap: {missing} has no sample for ten observed steps ({first}–{last}) '
                  f'while plant-model and {peer} continued.')
        if conflicts:
            reason = f'Conflicting observations prevent verification of the {missing} gap (steps {first}–{last}).'
        threat = _threat(
            'THREAT-03', 'Sensor Manipulation / Silent Telemetry Dropout', 'HIGH',
            'Instrumentation Lead & OT Security', 15,
            f'{missing} stopped reporting for 10 consecutive steps while {peer} and plant continued. Inspect physical analyzer and telemetry path for tampering or disconnection.',
        )
        save(conn, AUTO_SENSOR_RULE, run_id, None, window_rows, ('UNVERIFIED', reason), conflicts=conflicts,
             verdict_key=f'missing-{missing}',
             scope='Independent rolling ten-step sensor availability check; does not rely on a lab_action marker.',
             extra={'missing_source': missing, 'peer_source': peer, 'first_step': first, 'last_step': last, 'threat': threat})


def evaluate_delayed_response(conn, run_id, change_id, now=None):
    """Verify the contract 4-step transport delay and 20% per-step water curve after an accepted change."""
    now = now or datetime.now(timezone.utc)
    ack_rows = evidence_rows(
        conn,
        "WHERE n.run_id=? AND n.change_id=? AND json_extract(n.event_json,'$.event_type')='acknowledgement' "
        "ORDER BY r.received_at_utc",
        (run_id, change_id),
    )
    if len(ack_rows) != 1 or not ack_rows[0]['event']['payload'].get('accepted'):
        return
    ack_row = ack_rows[0]
    anchor = int(ack_row['event']['sim_step'])
    delay = int(BASELINE['response_delay_ticks'])
    frac = float(BASELINE['response_fraction_per_tick'])
    demand = float(BASELINE['demand_mg_l'])
    baseline_delivery = float(BASELINE['accepted_feed_mg_s']) * float(BASELINE['delivery_factor'])
    initial_residual = float(BASELINE['initial_residual_mg_l'])
    first = anchor + 1
    last = anchor + delay + 4
    hist_start = max(1, anchor - delay + 1)
    fb_rows = evidence_rows(
        conn,
        "WHERE n.run_id=? AND n.source_id='plant-model' AND json_extract(n.event_json,'$.event_type')='plant_feedback' "
        "AND json_extract(n.event_json,'$.sim_step') BETWEEN ? AND ? "
        "ORDER BY json_extract(n.event_json,'$.sim_step')",
        (run_id, hist_start, last),
    )
    by_step = {}
    ambiguous = False
    for row in fb_rows:
        s = int(row['event']['sim_step'])
        if s in by_step:
            ambiguous = True
        by_step[s] = row
    window_rows = [by_step[s] for s in range(first, last + 1) if s in by_step]
    rows = [ack_row] + window_rows
    conflicts = conflict_receipts(conn, [ack_row] + fb_rows)
    deadline = utc_time(ack_row['received_at_utc']) + timedelta(seconds=25)
    missing_window = [s for s in range(first, last + 1) if s not in by_step]
    missing_pre = [s for s in range(hist_start, anchor + 1) if s not in by_step] if anchor > 0 else []
    if conflicts or ambiguous:
        outcome = ('UNVERIFIED', 'Conflicting or ambiguous plant feedback prevents verification of the delayed water response.')
    elif missing_window:
        outcome = (
            ('PENDING', f'Waiting for plant feedback steps {first}–{last} to verify the {delay}-step transport delay and curve.')
            if now < deadline else
            ('UNVERIFIED', f'The response window ended before plant feedback steps {first}–{last} were complete.')
        )
    elif missing_pre:
        outcome = ('UNVERIFIED', f'Missing pre-change plant feedback (steps {hist_start}–{anchor}) prevents verifying the delayed curve.')
    else:
        expected_residual = initial_residual if anchor == 0 else by_step[anchor]['event']['payload']['modeled_residual_mg_l']
        max_diff = 0.0
        mismatch = None
        for k in range(first, last + 1):
            fb = by_step[k]['event']['payload']
            eff_step = k - delay
            eff_delivery = baseline_delivery if eff_step <= 0 else by_step[eff_step]['event']['payload']['actual_delivery_mg_s']
            flow = fb['flow_l_s']
            if flow > 0:
                target = max(0.0, eff_delivery / flow - demand)
                expected_residual = expected_residual + frac * (target - expected_residual)
            diff = abs(fb['modeled_residual_mg_l'] - expected_residual)
            if diff > max_diff:
                max_diff = diff
            if diff > 1e-6 and mismatch is None:
                mismatch = (k, expected_residual, fb['modeled_residual_mg_l'])
        if mismatch is not None:
            k, exp_r, obs_r = mismatch
            outcome = ('FAIL', f'Water response deviated at step {k}: expected {exp_r:.4f} mg/L under the {delay}-step delay contract, observed {obs_r:.4f} mg/L.')
        else:
            outcome = ('PASS', f'Modeled water followed the {delay}-step delay and {int(round(frac * 100))}% per-step curve across steps {first}–{last} (max error {max_diff:.2e} mg/L).')
    extra = {'anchor_step': anchor, 'first_step': first, 'last_step': last, 'delay_ticks': delay}
    if outcome[0] == 'FAIL':
        extra['threat'] = _threat(
            'THREAT-02', 'Unexpected Process Response After Setting Change', 'CRITICAL',
            'Process Engineer & OT Security', 5,
            'Water chlorine response did not match the expected 4-step transport delay curve. Verify physical dosing delivery and model/telemetry integrity.',
        )
    save(conn, DELAY_RULE, run_id, change_id, rows, outcome, deadline=deadline, conflicts=conflicts,
         scope='Contract water-response check (4-step transport delay + 20%/step curve). Separate from approval or safety claims.',
         extra=extra)


def process_assurance(store, event):
    conn = store._conn
    run_id = event['run_id']
    if event['change_id'] and event['event_type'] in ACTION_TYPES:
        evaluate_change(conn, run_id, event['change_id'])
        if event['event_type'] == 'acknowledgement':
            evaluate_delayed_response(conn, run_id, event['change_id'])
    elif event['event_type'] in ('plant_feedback', 'sensor_observation'):
        step = int(event['sim_step'])
        for row in conn.execute("SELECT DISTINCT change_id FROM normalized_events WHERE run_id=? AND change_id IS NOT NULL AND "
                                "json_extract(event_json,'$.event_type')='lab_action' AND "
                                "json_extract(event_json,'$.payload.action') IN ('stop-pump','suppress-a') AND "
                                "? BETWEEN json_extract(event_json,'$.sim_step')+1 AND json_extract(event_json,'$.sim_step')+10",
                                (run_id, step)).fetchall():
            evaluate_change(conn, run_id, row['change_id'])
        if event['event_type'] == 'plant_feedback':
            evaluate_unannounced_pump(conn, run_id, step)
            evaluate_concealed_change(conn, run_id, step)
            delay = int(BASELINE['response_delay_ticks'])
            for row in conn.execute(
                "SELECT DISTINCT change_id FROM normalized_events WHERE run_id=? AND change_id IS NOT NULL "
                "AND json_extract(event_json,'$.event_type')='acknowledgement' "
                "AND json_extract(event_json,'$.payload.accepted')=1 "
                "AND ? BETWEEN json_extract(event_json,'$.sim_step')+1 AND json_extract(event_json,'$.sim_step')+?",
                (run_id, step, delay + 4),
            ).fetchall():
                evaluate_delayed_response(conn, run_id, row['change_id'])
        evaluate_unannounced_sensor_gap(conn, run_id, step)
        evaluate_evasion_reporting_blocked(conn, run_id, step)
        evaluate_evasion_sensors_miss_delivery(conn, run_id, step)


def sweep_pending(store):
    conn = store._conn
    for row in conn.execute("SELECT run_id, rule_id, json_extract(finding_json,'$.change_id') AS change_id FROM verdicts "
                            "WHERE rule_id IN (?,?,?) AND status='PENDING' AND "
                            "julianday(json_extract(finding_json,'$.deadline_utc')) <= julianday('now')",
                            (ACTION_RULE, FAULT_RULE, DELAY_RULE)).fetchall():
        if row['rule_id'] == DELAY_RULE:
            evaluate_delayed_response(conn, row['run_id'], row['change_id'])
        else:
            evaluate_change(conn, row['run_id'], row['change_id'])
