"""Narrow first assurance check: same-step sensor/model consistency, not approval."""
import json

from monitor.storage import _utc_now
from monitor.assurance import process_assurance, save as save_assurance_verdict
from monitor.threats import EVASION_SPOOF_RULE, enrich_threat

EXPECTED = ('plant-model', 'sensor-a', 'sensor-b')
RULE = 'sensor-model-consistency-v1'
CONFLICTS = '''
    FROM validation_errors AS error
    JOIN raw_events AS disputed ON disputed.receipt_id = error.receipt_id
    JOIN normalized_events AS original
      ON original.run_id = json_extract(CAST(disputed.body AS TEXT), '$.run_id')
     AND original.source_id = json_extract(CAST(disputed.body AS TEXT), '$.source_id')
     AND original.event_id = json_extract(CAST(disputed.body AS TEXT), '$.event_id')
    WHERE error.code = 'event_identity_conflict'
'''


def _sensor_threat(status, conflicts):
    if status == 'FAIL':
        return enrich_threat({
            'code': 'THREAT-03',
            'name': 'Sensor Manipulation (Spoofed Reading)',
            'severity': 'CRITICAL',
            'escalation_target': 'Instrumentation Lead & OT Security',
            'sla_minutes': 5,
            'recommended_action': 'Compare Sensor A and Sensor B against manual grab-sample verification, isolate suspected sensor spoofing, and preserve raw receipts.',
        })
    if status == 'UNVERIFIED' and conflicts:
        return enrich_threat({
            'code': 'THREAT-03',
            'name': 'Sensor Record Tampering (Identity Conflict)',
            'severity': 'CRITICAL',
            'escalation_target': 'OT Security & Forensic Investigator',
            'sla_minutes': 5,
            'recommended_action': 'Investigate duplicate source identity with conflicting payload; inspect both retained raw receipts.',
        })
    if status == 'UNVERIFIED':
        return enrich_threat({
            'code': 'THREAT-03',
            'name': 'Sensor Disruption / Unreliable Telemetry',
            'severity': 'HIGH',
            'escalation_target': 'Instrumentation Lead & Shift Operator',
            'sla_minutes': 15,
            'recommended_action': 'Check sensor health/quality flags and verify analyzer calibration before trusting displayed readings.',
        })
    return None


def recheck_conflicts(store, receipt_id=None):
    """Reevaluate stored observations implicated by new or historical conflicts."""
    query = 'SELECT DISTINCT original.event_json ' + CONFLICTS
    args = ()
    if receipt_id is not None:
        query += ' AND disputed.receipt_id = ?'
        args = (receipt_id,)
    for row in store._conn.execute(query, args).fetchall():
        event = json.loads(row['event_json'])
        process_snapshot(store, event)
        process_assurance(store, event)


def _update_source_health(conn, run_id, source_id, now):
    latest_obs = conn.execute(
        "SELECT first_receipt_id, source_timestamp_utc FROM normalized_events "
        "WHERE run_id=? AND source_id=? AND json_extract(event_json,'$.event_type') IN ('plant_feedback','sensor_observation') "
        "ORDER BY julianday(source_timestamp_utc) DESC, json_extract(event_json,'$.source_seq') DESC LIMIT 1",
        (run_id, source_id),
    ).fetchone()
    latest_hb = conn.execute(
        "SELECT first_receipt_id, event_json FROM normalized_events "
        "WHERE run_id=? AND source_id=? AND json_extract(event_json,'$.event_type')='source_heartbeat' "
        "ORDER BY julianday(source_timestamp_utc) DESC, json_extract(event_json,'$.source_seq') DESC LIMIT 1",
        (run_id, source_id),
    ).fetchone()
    if latest_obs is None and latest_hb is None:
        return
    hb_info = None
    if latest_hb is not None:
        hb_event = json.loads(latest_hb['event_json'])
        hb_info = {
            'status': hb_event['payload']['status'],
            'reason': hb_event['payload'].get('reason'),
            'source_timestamp_utc': hb_event['source_timestamp_utc'],
            'source_seq': hb_event['source_seq'],
            'sim_step': hb_event['sim_step'],
            'receipt_id': latest_hb['first_receipt_id'],
        }
    last_receipt = latest_obs['first_receipt_id'] if latest_obs else latest_hb['first_receipt_id']
    health_id = f'{run_id}:{source_id}'
    health_doc = {
        'last_sample_time': latest_obs['source_timestamp_utc'] if latest_obs else None,
        'last_observation_receipt_id': latest_obs['first_receipt_id'] if latest_obs else None,
        'heartbeat': hb_info,
        'meaning': 'Last retained observation and heartbeat; freshness is evaluated at read time',
    }
    conn.execute(
        'INSERT INTO source_health VALUES (?,?,?,?,?,?) '
        'ON CONFLICT(health_id) DO UPDATE SET checked_at_utc=excluded.checked_at_utc,'
        'last_receipt_id=excluded.last_receipt_id,health_json=excluded.health_json',
        (health_id, run_id, source_id, now, last_receipt, json.dumps(health_doc)),
    )


def process_snapshot(store, event):
    if event['source_id'] not in EXPECTED or event['event_type'] not in ('plant_feedback', 'sensor_observation', 'source_heartbeat'):
        return
    conn = store._conn  # Internal processing shares the collector's sole writer.
    run_id, step = event['run_id'], event['sim_step']
    now = _utc_now()
    with conn:
        _update_source_health(conn, run_id, event['source_id'], now)
    if event['event_type'] == 'source_heartbeat':
        return
    rows = conn.execute(
        "SELECT normalized_id,first_receipt_id,event_json FROM normalized_events WHERE run_id=? AND source_id IN ('plant-model','sensor-a','sensor-b') AND json_extract(event_json,'$.event_type') IN ('plant_feedback','sensor_observation') AND json_extract(event_json,'$.sim_step')=?",
        (run_id, step),
    ).fetchall()
    grouped = {}
    for row in rows:
        item = json.loads(row['event_json'])
        grouped.setdefault(item['source_id'], []).append((row, item))
    if any(source not in grouped for source in EXPECTED):
        return  # No complete observation set; do not invent a PASS.
    ambiguous = any(len(grouped[s]) != 1 for s in EXPECTED)
    conflicts = [dict(row, meaning='Conflicting source identity') for row in conn.execute(
        'SELECT DISTINCT disputed.receipt_id, original.event_id, original.source_id ' + CONFLICTS +
        " AND original.run_id=? AND json_extract(original.event_json,'$.sim_step')=?"
        " AND original.source_id IN ('plant-model','sensor-a','sensor-b')"
        " AND json_extract(original.event_json,'$.event_type') IN ('plant_feedback','sensor_observation')",
        (run_id, step),
    )]
    chosen = [grouped[s][-1] for s in EXPECTED]
    plant, a, b = [item['payload'] for row, item in chosen]
    usable = not ambiguous and not conflicts and plant['equipment_id'] == 'dosing-pump-1' and all(
        sample['equipment_id'] == 'contact-tank' and sample['quality'] == 'good' for sample in (a, b))
    residual = plant['modeled_residual_mg_l']
    deviations = [
        (name, s['value'], abs(s['value'] - residual))
        for name, s in (('sensor-a', a), ('sensor-b', b))
        if abs(s['value'] - residual) > 0.010000001
    ]
    status = 'UNVERIFIED' if not usable else 'PASS' if not deviations else 'FAIL'
    if status == 'PASS':
        reason = 'Same-run, same-step A/B measurements match modeled water within ±0.01 mg/L.'
    elif status == 'FAIL':
        detail = '; '.join(f'{name}: {val:.3f} mg/L vs modeled {residual:.3f} mg/L (Δ={diff:.3f} mg/L)' for name, val, diff in deviations)
        reason = f'At least one same-step sensor differs from modeled water by more than ±0.01 mg/L ({detail}).'
    else:
        reason = 'Ambiguous/conflicting observations, unexpected equipment or non-good sample quality prevent verification.'
    references = [{'event_id': item['event_id'], 'source_id': item['source_id'], 'normalized_id': row['normalized_id'],
                   'receipt_id': row['first_receipt_id']} for group in grouped.values() for row, item in group] + conflicts
    evidence_id = f'{RULE}:{run_id}:{step}'
    prev = conn.execute('SELECT status, reason, recorded_at_utc, finding_json FROM verdicts WHERE verdict_id=?', (evidence_id,)).fetchone()
    history = []
    if prev:
        prev_finding = json.loads(prev['finding_json'])
        history = list(prev_finding.get('status_history', []))
        if not history:
            history = [{'status': prev['status'], 'recorded_at_utc': prev['recorded_at_utc'], 'reason': prev['reason']}]
    if not history or history[-1]['status'] != status or history[-1]['reason'] != reason:
        history.append({'status': status, 'recorded_at_utc': now, 'reason': reason})
    finding = {'rule_id': RULE, 'run_id': run_id, 'sim_step': step, 'status': status, 'reason': reason,
               'supporting_records': references, 'scope': 'Simulation sensor/model consistency only; no approval or drinking-water safety claim',
               'urgency': 'attention' if status != 'PASS' else 'information',
               'confidence': 'insufficient' if status == 'UNVERIFIED' else 'supported',
               'status_history': history}
    threat = _sensor_threat(status, conflicts)
    if threat:
        finding['threat'] = threat
    with conn:
        conn.execute('INSERT INTO linked_evidence VALUES (?,?,?,?,?,?) ON CONFLICT(evidence_id) DO UPDATE SET recorded_at_utc=excluded.recorded_at_utc,evidence_json=excluded.evidence_json',
                     (evidence_id, run_id, None, chosen[0][0]['first_receipt_id'], now, json.dumps(references)))
        conn.execute('INSERT INTO verdicts VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(verdict_id) DO UPDATE SET status=excluded.status,reason=excluded.reason,recorded_at_utc=excluded.recorded_at_utc,finding_json=excluded.finding_json',
                     (evidence_id, run_id, RULE, status, reason, evidence_id, now, json.dumps(finding)))
    if status == 'FAIL' and deviations:
        ev_rows = [{'event': item, 'first_receipt_id': row['first_receipt_id'], 'normalized_id': row['normalized_id']}
                   for row, item in chosen]
        ev_detail = '; '.join(f'{name}={val:.3f} mg/L (quality=good vs model {residual:.3f} mg/L)' for name, val, _d in deviations)
        ev_reason = (
            f'Defense evasion (EVASION-03): spoofed sensor kept quality=good at step {step} ({ev_detail}), '
            f'bypassing flag-based SCADA checks and triggering false overdose panic in FUXA.'
        )
        save_assurance_verdict(
            conn, EVASION_SPOOF_RULE, run_id, None, ev_rows, ('FAIL', ev_reason), conflicts=conflicts,
            verdict_key='trusted-quality-flag',
            scope='Defense-evasion check (T1562.001 / T1692.002 ICS trusted-flag analogue). Based strictly on saved receipts.',
            extra={'evasion_code': 'EVASION-03', 'pairs_with': 'THREAT-03', 'sim_step': step, 'threat': threat},
        )
