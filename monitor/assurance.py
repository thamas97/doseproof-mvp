"""Assess action records, labelled demo faults and autonomous checks using saved evidence only."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from monitor.storage import _utc_now
from monitor.validation import utc_time

ACTION_RULE = 'approval-response-v1'
FAULT_RULE = 'lab-fault-response-v1'
AUTO_PUMP_RULE = 'unannounced-pump-fault-v1'
AUTO_SENSOR_RULE = 'unannounced-sensor-gap-v1'
DELAY_RULE = 'delayed-response-v1'
AUTONOMOUS_RULES = (AUTO_PUMP_RULE, AUTO_SENSOR_RULE, DELAY_RULE)
ACTION_TYPES = ('dose_request', 'dose_approval', 'command', 'acknowledgement', 'lab_action')
FAULTS = ('stop-pump', 'suppress-a')
BASELINE = json.loads((Path(__file__).resolve().parents[1] / 'contracts/baseline.json').read_text(encoding='utf-8'))
EVENT_ROWS = '''
    SELECT n.normalized_id, n.first_receipt_id, n.event_json, r.received_at_utc
    FROM normalized_events n JOIN raw_events r ON r.receipt_id=n.first_receipt_id
'''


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
        return 'FAIL', 'The controller response rejects or does not match the command and its requested feed.'
    if utc_time(events['acknowledgement']['source_timestamp_utc']) - utc_time(command['source_timestamp_utc']) > timedelta(seconds=10):
        return 'FAIL', 'The original acknowledgement arrived outside the ten-second response window.'
    if is_lab:
        marker = lab['payload']
        if (marker.get('action') == 'lab_unapproved_change' and marker.get('approved') is False
                and c.get('lab_unapproved') is True and c['request_id'] is None and c['approval_id'] is None
                and all(marker.get(key) == c[key] for key in ('command_id', 'actor_id', 'equipment_id', 'requested_feed_mg_s'))):
            return 'FAIL', 'The controller accepted a labelled lab change with no approval. This is the expected lab finding.'
        return 'UNVERIFIED', 'The lab action and command records do not establish a matching labelled lab change.'
    req, approval = events['dose_request']['payload'], events['dose_approval']['payload']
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
    save(conn, ACTION_RULE, run_id, change_id, rows, outcome, deadline=deadline, conflicts=conflicts,
         scope='Copied approval and controller response evidence. Delivery and water measurements are separate.')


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
    save(conn, FAULT_RULE, run_id, change_id, rows, outcome, deadline=deadline, conflicts=conflicts,
         scope='Labelled simulation fault and its bounded observation window.')


def evaluate_unannounced_pump(conn, run_id, step):
    """Detect a stopped pump with nonzero accepted feed even without a lab_action marker."""
    fb_rows = evidence_rows(
        conn,
        "WHERE n.run_id=? AND n.source_id='plant-model' AND json_extract(n.event_json,'$.event_type')='plant_feedback' "
        "AND json_extract(n.event_json,'$.sim_step')=?",
        (run_id, step),
    )
    if not fb_rows:
        return
    p = fb_rows[-1]['event']['payload']
    if not (p['equipment_id'] == 'dosing-pump-1' and not p['pump_running']
            and p['actual_delivery_mg_s'] == 0 and p.get('accepted_feed_mg_s', 0) > 0):
        return
    announced = conn.execute(
        "SELECT 1 FROM normalized_events WHERE run_id=? AND json_extract(event_json,'$.event_type')='lab_action' "
        "AND json_extract(event_json,'$.payload.action')='stop-pump' "
        "AND json_extract(event_json,'$.sim_step') < ? LIMIT 1",
        (run_id, step),
    ).fetchone()
    if announced:
        return
    stopped_rows = evidence_rows(
        conn,
        "WHERE n.run_id=? AND n.source_id='plant-model' AND json_extract(n.event_json,'$.event_type')='plant_feedback' "
        "AND json_extract(n.event_json,'$.payload.pump_running')=0 "
        "AND json_extract(n.event_json,'$.payload.actual_delivery_mg_s')=0 "
        "AND json_extract(n.event_json,'$.payload.accepted_feed_mg_s')>0 "
        "ORDER BY json_extract(n.event_json,'$.sim_step') ASC",
        (run_id,),
    )
    if not stopped_rows:
        return
    first_step = int(stopped_rows[0]['event']['sim_step'])
    last_step = int(stopped_rows[-1]['event']['sim_step'])
    sample_rows = stopped_rows if len(stopped_rows) <= 10 else [stopped_rows[0], *stopped_rows[-9:]]
    conflicts = conflict_receipts(conn, sample_rows)
    if conflicts:
        outcome = ('UNVERIFIED', 'Conflicting plant feedback prevents verification of the unannounced pump stop.')
    else:
        span = f'step {first_step}' if first_step == last_step else f'steps {first_step}–{last_step}'
        outcome = ('FAIL', f"Unannounced pump stop detected ({span}, no lab marker): accepted setting {p['accepted_feed_mg_s']:g} mg/s, actual delivery 0 mg/s.")
    save(conn, AUTO_PUMP_RULE, run_id, None, sample_rows, outcome, conflicts=conflicts,
         verdict_key='dosing-pump-1',
         scope='Independent plant-feedback check; does not rely on a lab_action marker.',
         extra={'equipment_id': 'dosing-pump-1', 'first_step': first_step, 'last_step': last_step})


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
        save(conn, AUTO_SENSOR_RULE, run_id, None, window_rows, ('UNVERIFIED', reason), conflicts=conflicts,
             verdict_key=f'missing-{missing}',
             scope='Independent rolling ten-step sensor availability check; does not rely on a lab_action marker.',
             extra={'missing_source': missing, 'peer_source': peer, 'first_step': first, 'last_step': last})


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
    save(conn, DELAY_RULE, run_id, change_id, rows, outcome, deadline=deadline, conflicts=conflicts,
         scope='Contract water-response check (4-step transport delay + 20%/step curve). Separate from approval or safety claims.',
         extra={'anchor_step': anchor, 'first_step': first, 'last_step': last, 'delay_ticks': delay})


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
