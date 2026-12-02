"""Explained checks over copied events.

These rules read saved envelopes. They do not command the plant, invent missing
samples, or turn a PASS into a drinking-water safety certificate. Windows below
are the teaching deadlines from the runbook and still need team review.
"""
import json
from pathlib import Path

from monitor.storage import _utc_now
from monitor.validation import utc_time

ROOT = Path(__file__).resolve().parents[1]
BASELINE = json.loads((ROOT / 'contracts' / 'baseline.json').read_text(encoding='utf-8'))

APPROVED_RULE = 'approved-change-response-v1'
LAB_RULE = 'lab-unapproved-change-v1'
PUMP_RULE = 'stopped-pump-delivery-v1'
MISSING_A_RULE = 'missing-sensor-a-v1'
RESPONSE_STEPS = 8
MISSING_A_STEPS = 10
TOLERANCE_MG_L = 0.000001
ACTION_TYPES = {
    'dose_request', 'dose_approval', 'command', 'acknowledgement',
    'lab_action', 'plant_feedback', 'sensor_observation',
}
SAFETY = 'Educational simulation check only. Not a drinking-water safety certificate or a human acceptance record.'


def expected_residual(step: int, command_step: int, accepted_feed_mg_s: float) -> float:
    """Residual after `step` ticks when the feed changes at `command_step`.

    The delay queue starts full of the baseline delivery. A new feed is appended
    on each later tick and reaches the water after response_delay_ticks.
    Pump-running and baseline flow are assumed. Callers skip steps that disagree.
    """
    delay = int(BASELINE['response_delay_ticks'])
    fraction = float(BASELINE['response_fraction_per_tick'])
    demand = float(BASELINE['demand_mg_l'])
    flow = float(BASELINE['flow_l_s'])
    residual = float(BASELINE['initial_residual_mg_l'])
    old_delivery = float(BASELINE['accepted_feed_mg_s']) * float(BASELINE['delivery_factor'])
    new_delivery = float(accepted_feed_mg_s) * float(BASELINE['delivery_factor'])
    for current in range(1, step + 1):
        delivery = new_delivery if current > command_step + delay else old_delivery
        if flow > 0:
            target = max(0.0, delivery / flow - demand)
            residual += fraction * (target - residual)
    return residual


def backfill_assurance(store) -> None:
    """Recompute saved checks for runs already in the database."""
    rows = store._conn.execute('SELECT DISTINCT run_id FROM normalized_events').fetchall()
    for row in rows:
        evaluate_assurance(store, {'run_id': row['run_id'], 'event_type': 'plant_feedback'})


def evaluate_assurance(store, event) -> None:
    """Update run-level checks after a relevant saved event."""
    if not isinstance(event, dict) or event.get('event_type') not in ACTION_TYPES:
        return
    run_id = event.get('run_id')
    if not isinstance(run_id, str) or not run_id.strip():
        return
    loaded = _load(store, run_id)
    if not loaded:
        return
    _approved_changes(store, run_id, loaded)
    _lab_changes(store, run_id, loaded)
    _stopped_pump(store, run_id, loaded)
    _missing_sensor_a(store, run_id, loaded)
    _unauthorized_command(store, run_id, loaded)
    _delivery_discrepancy(store, run_id, loaded)
    _concealed_setting(store, run_id, loaded)
    _evasion_reporting_blocked(store, run_id, loaded)
    _evasion_sensors_miss_delivery(store, run_id, loaded)
    _evasion_trusted_spoof(store, run_id, loaded)
    _evasion_audit_silent(store, run_id, loaded)


def _load(store, run_id):
    rows = store._conn.execute(
        '''SELECT normalized_id, first_receipt_id, event_json
           FROM normalized_events WHERE run_id=?''',
        (run_id,),
    ).fetchall()
    loaded = []
    for row in rows:
        loaded.append({'row': row, 'event': json.loads(row['event_json'])})
    return loaded


def _of_type(loaded, event_type):
    return [item for item in loaded if item['event']['event_type'] == event_type]


def _ref(item):
    event = item['event']
    return {
        'event_id': event['event_id'],
        'source_id': event['source_id'],
        'normalized_id': item['row']['normalized_id'],
        'receipt_id': item['row']['first_receipt_id'],
    }


def _save(store, verdict_id, run_id, change_id, rule_id, status, reason, refs, urgency, confidence, extra):
    if not refs:
        return
    now = _utc_now()
    finding = {
        'rule_id': rule_id,
        'run_id': run_id,
        'change_id': change_id,
        'status': status,
        'reason': reason,
        'supporting_records': refs,
        'scope': SAFETY,
        'urgency': urgency,
        'confidence': confidence,
        **extra,
    }
    with store._conn:
        store._conn.execute(
            '''INSERT INTO linked_evidence VALUES (?,?,?,?,?,?)
               ON CONFLICT(evidence_id) DO UPDATE SET
                 recorded_at_utc=excluded.recorded_at_utc,
                 evidence_json=excluded.evidence_json,
                 change_id=excluded.change_id,
                 anchor_receipt_id=excluded.anchor_receipt_id''',
            (verdict_id, run_id, change_id, refs[0]['receipt_id'], now, json.dumps(refs)),
        )
        store._conn.execute(
            '''INSERT INTO verdicts VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(verdict_id) DO UPDATE SET
                 status=excluded.status,
                 reason=excluded.reason,
                 evidence_id=excluded.evidence_id,
                 recorded_at_utc=excluded.recorded_at_utc,
                 finding_json=excluded.finding_json''',
            (verdict_id, run_id, rule_id, status, reason, verdict_id, now, json.dumps(finding)),
        )


def _urgency(status, *, attention=False):
    if attention or status in ('FAIL', 'UNVERIFIED'):
        return 'attention', 'supported' if status in ('PASS', 'FAIL') else 'insufficient'
    if status == 'PENDING':
        return 'information', 'partial'
    return 'information', 'supported'


def _approved_changes(store, run_id, loaded):
    requests = _of_type(loaded, 'dose_request')
    approvals = _of_type(loaded, 'dose_approval')
    commands = _of_type(loaded, 'command')
    acknowledgements = _of_type(loaded, 'acknowledgement')
    plants = _of_type(loaded, 'plant_feedback')
    lab_changes = {
        item['event']['change_id']
        for item in _of_type(loaded, 'lab_action')
        if item['event']['payload'].get('action') == 'lab_unapproved_change'
    }
    for request_item in requests:
        request = request_item['event']
        change_id = request.get('change_id')
        if not change_id:
            continue
        verdict_id = f'{APPROVED_RULE}:{run_id}:{change_id}'
        payload = request['payload']
        related_approvals = [
            item for item in approvals if item['event']['payload'].get('request_id') == payload.get('request_id')
        ]
        refs = [_ref(request_item)]
        latest = max((item['event']['sim_step'] for item in plants), default=request['sim_step'])

        def finish(status, reason, extra_refs=(), attention=False):
            urgency, confidence = _urgency(status, attention=attention)
            _save(
                store, verdict_id, run_id, change_id, APPROVED_RULE, status, reason,
                refs + list(extra_refs), urgency, confidence,
                {'sim_step': latest, 'deadline_steps': RESPONSE_STEPS},
            )

        if change_id in lab_changes:
            finish('UNVERIFIED', 'This change id is also used by a labelled lab-unapproved action, so the approved-response expectation is not applied.')
            continue
        mismatched = [item for item in related_approvals if not _approval_matches(request, item['event'])]
        matched = [item for item in related_approvals if _approval_matches(request, item['event'])]
        if mismatched:
            finish(
                'FAIL',
                'An approval that names this request does not match its change id, approver, equipment, chemical or feed value.',
                [_ref(item) for item in mismatched],
            )
            continue
        if len(matched) != 1:
            _waiting_or_unverified(
                finish, request['sim_step'], latest,
                'No single matching approval is saved for this request yet.' if not matched
                else 'More than one matching approval is saved for this request.',
                [_ref(item) for item in matched],
            )
            continue
        approval = matched[0]
        approval_id = approval['event']['payload']['approval_id']
        same_change_commands = [
            item for item in commands
            if item['event'].get('change_id') == change_id and item['event']['payload'].get('lab_unapproved') is not True
        ]
        good_commands = [
            item for item in same_change_commands
            if item['event']['payload'].get('request_id') == payload.get('request_id')
            and item['event']['payload'].get('approval_id') == approval_id
            and item['event']['payload'].get('requested_feed_mg_s') == payload.get('requested_feed_mg_s')
            and item['event']['payload'].get('equipment_id') == payload.get('equipment_id')
        ]
        if len(same_change_commands) != 1 or len(good_commands) != 1:
            bad = [_ref(item) for item in same_change_commands]
            if same_change_commands and not good_commands:
                finish('FAIL', 'The command on this change does not match the request and approval.', bad)
            else:
                _waiting_or_unverified(finish, request['sim_step'], latest, 'The matching command is not saved yet.', bad)
            continue
        command = good_commands[0]
        try:
            expires = utc_time(approval['event']['payload']['expires_at_utc'])
            commanded_at = utc_time(command['event']['source_timestamp_utc'])
        except Exception:
            finish('UNVERIFIED', 'The approval expiry or command time could not be read.', [_ref(approval), _ref(command)])
            continue
        if commanded_at >= expires:
            finish('FAIL', 'The command source time is not inside the approval validity window.', [_ref(approval), _ref(command)])
            continue
        command_id = command['event']['payload']['command_id']
        acks = [
            item for item in acknowledgements
            if item['event']['payload'].get('command_id') == command_id and item['event'].get('change_id') == change_id
        ]
        if len(acks) != 1:
            _waiting_or_unverified(
                finish, request['sim_step'], latest, 'The controller acknowledgement is not saved yet.',
                [_ref(approval), _ref(command)],
            )
            continue
        ack = acks[0]
        ack_payload = ack['event']['payload']
        chain_refs = [_ref(approval), _ref(command), _ref(ack)]
        if ack_payload.get('accepted') is not True or ack_payload.get('accepted_feed_mg_s') != payload.get('requested_feed_mg_s'):
            finish('FAIL', 'The controller acknowledgement does not accept the approved feed.', chain_refs)
            continue
        earlier = [
            item for item in acknowledgements
            if item is not ack and item['event']['payload'].get('accepted') is True
            and item['event']['sim_step'] <= ack['event']['sim_step']
            and item['event']['payload'].get('accepted_feed_mg_s') != payload.get('requested_feed_mg_s')
        ]
        if earlier or any(item['event']['payload'].get('action') == 'lab_unapproved_change' for item in _of_type(loaded, 'lab_action')):
            finish(
                'UNVERIFIED',
                'Another feed change is already in this run. The baseline response expectation covers one approved change from the untouched baseline.',
                chain_refs,
            )
            continue
        _compare_response(finish, plants, ack['event']['sim_step'], payload['requested_feed_mg_s'], chain_refs)


def _approval_matches(request, approval) -> bool:
    requested = request['payload']
    approved = approval['payload']
    return (
        approval.get('change_id') == request.get('change_id')
        and approval.get('run_id') == request.get('run_id')
        and approved.get('request_id') == requested.get('request_id')
        and approved.get('equipment_id') == requested.get('equipment_id')
        and approved.get('chemical') == requested.get('chemical')
        and approved.get('target') == requested.get('target')
        and approved.get('approved_feed_mg_s') == requested.get('requested_feed_mg_s')
        and isinstance(approved.get('approver_id'), str)
        and approved.get('approver_id') != requested.get('actor_id')
    )


def _waiting_or_unverified(finish, start_step, latest, reason, extra_refs):
    deadline = start_step + RESPONSE_STEPS
    if latest < deadline:
        finish(
            'PENDING',
            f'{reason} The response deadline is {RESPONSE_STEPS} simulation steps after step {start_step}.',
            extra_refs,
        )
    else:
        finish('UNVERIFIED', f'{reason} The {RESPONSE_STEPS}-step response deadline has passed.', extra_refs)


def _compare_response(finish, plants, command_step, accepted_feed, chain_refs):
    by_step = {}
    for item in plants:
        by_step.setdefault(item['event']['sim_step'], []).append(item)
    end = command_step + RESPONSE_STEPS
    window = list(range(command_step + 1, end + 1))
    latest = max(by_step, default=command_step)
    ambiguous = [step for step in window if len(by_step.get(step, [])) > 1]
    if ambiguous:
        finish('UNVERIFIED', 'More than one plant feedback shares a response step.', chain_refs)
        return
    mismatches = []
    stopped = []
    flow_differs = []
    present_refs = []
    for step in window:
        items = by_step.get(step)
        if not items or step > latest:
            continue
        item = items[0]
        present_refs.append(_ref(item))
        payload = item['event']['payload']
        if payload.get('pump_running') is not True:
            stopped.append(step)
            continue
        if payload.get('flow_l_s') != float(BASELINE['flow_l_s']):
            flow_differs.append(step)
            continue
        expected = expected_residual(step, command_step, accepted_feed)
        if abs(payload.get('modeled_residual_mg_l') - expected) > TOLERANCE_MG_L:
            mismatches.append(step)
    settle_ref = []
    settle_fail = False
    settle_step = command_step + 64
    if len(by_step.get(settle_step, [])) == 1:
        item = by_step[settle_step][0]
        settle_ref.append(_ref(item))
        payload = item['event']['payload']
        if payload.get('pump_running') is True and payload.get('flow_l_s') == float(BASELINE['flow_l_s']):
            expected = expected_residual(settle_step, command_step, accepted_feed)
            settle_fail = abs(payload.get('modeled_residual_mg_l') - expected) > TOLERANCE_MG_L
    refs = chain_refs + present_refs + settle_ref
    if mismatches or settle_fail:
        detail = f'Steps {mismatches} disagree with the baseline delay model.' if mismatches else ''
        if settle_fail:
            detail = (detail + ' ' if detail else '') + f'Step {settle_step} is outside {TOLERANCE_MG_L:g} mg/L of the settled expectation.'
        finish('FAIL', detail.strip(), refs)
        return
    if stopped or flow_differs:
        finish(
            'UNVERIFIED',
            'Plant feedback inside the response window is stopped or is not at the baseline flow, so the healthy response cannot be confirmed.',
            refs,
        )
        return
    missing = [step for step in window if step not in by_step and step <= latest]
    if missing:
        finish('UNVERIFIED', f'Plant feedback is missing for response steps {missing}.', refs)
        return
    if latest < end:
        finish(
            'PENDING',
            f'Accepted feed {accepted_feed:g} mg/s is acknowledged at step {command_step}. '
            f'Observed residuals so far match the delayed model. The deadline is step {end}.',
            refs,
        )
        return
    finish(
        'PASS',
        f'A matching request, approval, command and acknowledgement are saved. '
        f'Residual at steps {window[0]}–{window[-1]} matches the baseline delay model within {TOLERANCE_MG_L:g} mg/L. '
        f'Acknowledgement is the accepted setting. It is separate from delivery and from later sensor samples.',
        refs,
    )


def _lab_changes(store, run_id, loaded):
    actions = [
        item for item in _of_type(loaded, 'lab_action')
        if item['event']['payload'].get('action') == 'lab_unapproved_change'
    ]
    commands = _of_type(loaded, 'command')
    acknowledgements = _of_type(loaded, 'acknowledgement')
    approvals = _of_type(loaded, 'dose_approval')
    for action in actions:
        event = action['event']
        change_id = event.get('change_id')
        if not change_id:
            continue
        payload = event['payload']
        refs = [_ref(action)]
        verdict_id = f'{LAB_RULE}:{run_id}:{change_id}'
        same_commands = [item for item in commands if item['event'].get('change_id') == change_id]
        same_approvals = [item for item in approvals if item['event'].get('change_id') == change_id]
        if payload.get('approved') is True or same_approvals:
            _save_simple(
                store, verdict_id, run_id, change_id, LAB_RULE, 'FAIL',
                'The labelled lab-unapproved action also carries an approval or an approved flag.',
                refs + [_ref(item) for item in same_approvals],
                event['sim_step'],
            )
            continue
        good_commands = [
            item for item in same_commands
            if item['event']['payload'].get('lab_unapproved') is True
            and item['event']['payload'].get('request_id') is None
            and item['event']['payload'].get('approval_id') is None
        ]
        if len(good_commands) != 1:
            status = 'UNVERIFIED'
            reason = 'The labelled lab command with null request and approval ids is not the only command on this change.'
            if not good_commands and event['sim_step'] + RESPONSE_STEPS > _latest_step(loaded, event['sim_step']):
                status = 'PENDING'
                reason = 'The labelled lab command is not saved yet. The waiting window is 8 simulation steps.'
            _save_simple(store, verdict_id, run_id, change_id, LAB_RULE, status, reason, refs, event['sim_step'])
            continue
        command = good_commands[0]
        command_id = command['event']['payload']['command_id']
        acks = [
            item for item in acknowledgements
            if item['event'].get('change_id') == change_id
            and item['event']['payload'].get('command_id') == command_id
        ]
        refs = [_ref(action), _ref(command)]
        if len(acks) != 1 or acks[0]['event']['payload'].get('accepted') is not True:
            _save_simple(
                store, verdict_id, run_id, change_id, LAB_RULE, 'UNVERIFIED',
                'The lab command does not have one accepted controller acknowledgement.',
                refs + [_ref(item) for item in acks], event['sim_step'],
            )
            continue
        _save_simple(
            store, verdict_id, run_id, change_id, LAB_RULE, 'PASS',
            'The lab action, command and acknowledgement agree. Request and approval ids are null, and no approval event is linked here. '
            'Authorization was not granted. The acknowledgement records only that the controller accepted the setting.',
            refs + [_ref(acks[0])], event['sim_step'], attention=True,
        )


def _stopped_pump(store, run_id, loaded):
    plants = _of_type(loaded, 'plant_feedback')
    stopped = [item for item in plants if item['event']['payload'].get('pump_running') is False]
    if not stopped:
        return
    latest = max(stopped, key=lambda item: item['event']['sim_step'])
    payload = latest['event']['payload']
    acks = [
        item for item in _of_type(loaded, 'acknowledgement')
        if item['event']['payload'].get('accepted') is True
        and isinstance(item['event']['payload'].get('accepted_feed_mg_s'), (int, float))
        and item['event']['payload']['accepted_feed_mg_s'] > 0
        and item['event']['sim_step'] <= latest['event']['sim_step']
    ]
    refs = [_ref(latest)]
    if payload.get('actual_delivery_mg_s') != 0:
        status, reason = 'FAIL', 'The pump is stopped and actual delivery is not zero.'
    elif not acks:
        status = 'UNVERIFIED'
        reason = 'The pump is stopped and delivery is zero. No earlier acknowledgement records the accepted setting, so the setting and the delivery cannot be compared.'
    else:
        ack = max(acks, key=lambda item: (item['event']['sim_step'], item['event']['source_timestamp_utc']))
        feed = ack['event']['payload']['accepted_feed_mg_s']
        refs.append(_ref(ack))
        status = 'FAIL'
        reason = (
            f'Accepted feed remains {feed:g} mg/s while the pump is stopped and actual delivery is 0 mg/s. '
            'The accepted setting and the delivered amount are different facts.'
        )
    _save_simple(
        store, f'{PUMP_RULE}:{run_id}', run_id, None, PUMP_RULE, status, reason, refs,
        latest['event']['sim_step'],
    )


def _missing_sensor_a(store, run_id, loaded):
    suppressions = [
        item for item in _of_type(loaded, 'lab_action')
        if item['event']['payload'].get('action') == 'suppress_sensor_a'
    ]
    if not suppressions:
        return
    start = max(suppressions, key=lambda item: (item['event']['sim_step'], item['event']['source_timestamp_utc']))
    start_step = start['event']['sim_step']
    restores = [
        item for item in _of_type(loaded, 'lab_action')
        if item['event']['payload'].get('action') == 'restore_sensor_a'
        and item['event']['sim_step'] >= start_step
        and item['event']['source_timestamp_utc'] >= start['event']['source_timestamp_utc']
    ]
    restored = bool(restores)
    plants = [
        item for item in _of_type(loaded, 'plant_feedback')
        if item['event']['sim_step'] > start_step
    ]
    sensor_b = [
        item for item in _of_type(loaded, 'sensor_observation')
        if item['event']['source_id'] == 'sensor-b' and item['event']['sim_step'] > start_step
    ]
    sensor_a = [
        item for item in _of_type(loaded, 'sensor_observation')
        if item['event']['source_id'] == 'sensor-a' and item['event']['sim_step'] > start_step
    ]
    latest = max((item['event']['sim_step'] for item in plants), default=start_step)
    elapsed = latest - start_step

    def newest(items):
        return max(items, key=lambda item: item['event']['sim_step']) if items else None

    refs = [_ref(start)]
    for item in (newest(plants), newest(sensor_b)):
        if item is not None:
            refs.append(_ref(item))
    if sensor_a:
        status = 'FAIL'
        reason = 'A Sensor A sample was published after the suppress action. Missing samples are absence, not a new zero.'
        refs.extend(_ref(item) for item in sensor_a)
    elif not plants or not sensor_b:
        status = 'UNVERIFIED'
        reason = 'Sensor A is suppressed, and plant or Sensor B evidence did not continue.'
    elif elapsed < MISSING_A_STEPS and not restored:
        status = 'PENDING'
        reason = (
            f'Sensor A has no new sample for {elapsed} step(s). The missing-A window is {MISSING_A_STEPS} steps. '
            'The retained value is not a new measurement.'
        )
    else:
        status = 'UNVERIFIED'
        if restored and elapsed < MISSING_A_STEPS:
            reason = 'Sensor A was restored before the 10-step window ended. No new A sample was published during the gap.'
        else:
            reason = (
                f'No Sensor A sample arrived for {MISSING_A_STEPS} steps after suppression, while plant feedback and Sensor B continued. '
                'The last A value is retained and unavailable. Monitoring from A is unreliable.'
            )
    _save_simple(
        store, f'{MISSING_A_RULE}:{run_id}', run_id, start['event'].get('change_id'),
        MISSING_A_RULE, status, reason, refs, latest,
    )


UNAUTHORIZED_RULE = 'unauthorized-command-v1'
DELIVERY_RULE = 'delivery-discrepancy-v1'
CONCEALED_RULE = 'concealed-setting-v1'
FEED_TOLERANCE = 0.01


def _unauthorized_command(store, run_id, loaded):
    """A labelled command with a null approval is a detected unauthorized change."""
    hits = []
    refs = []
    for command in _of_type(loaded, 'command'):
        payload = command['event']['payload']
        if payload.get('lab_unapproved') is not True or payload.get('approval_id') is not None:
            continue
        command_id = payload.get('command_id')
        acks = [
            item for item in _of_type(loaded, 'acknowledgement')
            if item['event']['payload'].get('command_id') == command_id
            and item['event']['payload'].get('accepted') is True
        ]
        if not acks:
            continue
        hits.append((command, acks[0]))
        refs.extend((_ref(command), _ref(acks[0])))
    plants = _of_type(loaded, 'plant_feedback')
    if not hits:
        if not plants:
            return
        latest = max(plants, key=lambda item: item['event']['sim_step'])
        _save_simple(
            store, f'{UNAUTHORIZED_RULE}:{run_id}', run_id, None, UNAUTHORIZED_RULE, 'PASS',
            'No dosing command has been accepted without a separate approval in this run.',
            [_ref(latest)], latest['event']['sim_step'],
        )
        return
    feed = hits[-1][0]['event']['payload'].get('requested_feed_mg_s')
    _save_simple(
        store, f'{UNAUTHORIZED_RULE}:{run_id}', run_id, hits[-1][0]['event'].get('change_id'),
        UNAUTHORIZED_RULE, 'FAIL',
        f'A dosing command for {feed} mg/s was accepted with a null approval id. '
        'The operator account was valid, and no separate approver authorized that feed. '
        'The labelled lab record shows the command was not an approved change.',
        refs, hits[-1][0]['event']['sim_step'],
    )


def _delivery_discrepancy(store, run_id, loaded):
    mismatches = []
    matched = None
    for item in _of_type(loaded, 'plant_feedback'):
        payload = item['event']['payload']
        accepted = payload.get('accepted_feed_mg_s')
        delivery = payload.get('actual_delivery_mg_s')
        if not isinstance(accepted, (int, float)) or not isinstance(delivery, (int, float)):
            continue
        if abs(float(delivery) - float(accepted)) > FEED_TOLERANCE:
            mismatches.append(item)
        else:
            matched = item
    if not mismatches:
        if matched is None:
            return
        _save_simple(
            store, f'{DELIVERY_RULE}:{run_id}', run_id, None, DELIVERY_RULE, 'PASS',
            'Accepted feed and actual delivery agree on the saved plant feedback.',
            [_ref(matched)], matched['event']['sim_step'],
        )
        return
    latest = max(mismatches, key=lambda item: item['event']['sim_step'])
    payload = latest['event']['payload']
    _save_simple(
        store, f'{DELIVERY_RULE}:{run_id}', run_id, None, DELIVERY_RULE, 'FAIL',
        f"Accepted feed is {payload['accepted_feed_mg_s']} mg/s and actual delivery is "
        f"{payload['actual_delivery_mg_s']} mg/s at step {latest['event']['sim_step']}. "
        f"{len(mismatches)} saved plant feedback row(s) disagree. "
        'The acknowledgement is the setting. Delivery is what the pump reported.',
        [_ref(item) for item in mismatches[-8:]], latest['event']['sim_step'],
    )


def _concealed_setting(store, run_id, loaded):
    baseline_feed = float(BASELINE['accepted_feed_mg_s'])
    explained = []
    for item in _of_type(loaded, 'command') + _of_type(loaded, 'acknowledgement'):
        payload = item['event']['payload']
        for key in ('requested_feed_mg_s', 'accepted_feed_mg_s'):
            value = payload.get(key)
            if isinstance(value, (int, float)):
                explained.append(float(value))
    unexplained = []
    for item in _of_type(loaded, 'plant_feedback'):
        feed = item['event']['payload'].get('accepted_feed_mg_s')
        if not isinstance(feed, (int, float)) or abs(float(feed) - baseline_feed) <= FEED_TOLERANCE:
            continue
        if any(abs(float(feed) - known) <= FEED_TOLERANCE for known in explained):
            continue
        unexplained.append(item)
    plants = _of_type(loaded, 'plant_feedback')
    if not unexplained:
        if not plants:
            return
        latest = max(plants, key=lambda item: item['event']['sim_step'])
        _save_simple(
            store, f'{CONCEALED_RULE}:{run_id}', run_id, None, CONCEALED_RULE, 'PASS',
            'Every accepted feed in plant feedback is the baseline or has a command or acknowledgement.',
            [_ref(latest)], latest['event']['sim_step'],
        )
        return
    latest = max(unexplained, key=lambda item: item['event']['sim_step'])
    feed = latest['event']['payload']['accepted_feed_mg_s']
    _save_simple(
        store, f'{CONCEALED_RULE}:{run_id}', run_id, None, CONCEALED_RULE, 'FAIL',
        f'Plant feedback shows accepted feed {feed} mg/s and no command or acknowledgement records that feed. '
        'The baseline feed is explained by the starting model. This change has no dosing trail.',
        [_ref(item) for item in unexplained[-8:]], latest['event']['sim_step'],
    )


def _samples_by_step(loaded):
    grouped = {}
    for item in loaded:
        event = item['event']
        if event['event_type'] not in ('plant_feedback', 'sensor_observation'):
            continue
        slot = grouped.setdefault(event['sim_step'], {})
        if event['event_type'] == 'plant_feedback':
            slot['plant'] = item
        else:
            slot.setdefault(event['source_id'], item)
    return grouped


def _pass_if_plant(store, run_id, loaded, rule_id, reason):
    plants = _of_type(loaded, 'plant_feedback')
    if not plants:
        return False
    latest = max(plants, key=lambda item: item['event']['sim_step'])
    _save_simple(store, f'{rule_id}:{run_id}', run_id, None, rule_id, 'PASS', reason, [_ref(latest)], latest['event']['sim_step'])
    return True


def _evasion_reporting_blocked(store, run_id, loaded):
    """Commands stand while Sensor A publishes nothing and the plant and Sensor B continue."""
    rule = 'evasion-reporting-blocked-v1'
    gaps = []
    samples = _samples_by_step(loaded)
    unauthorized_steps = []
    for command in _of_type(loaded, 'command'):
        payload = command['event']['payload']
        if payload.get('lab_unapproved') is not True:
            continue
        command_id = payload.get('command_id')
        if any(item['event']['payload'].get('command_id') == command_id and item['event']['payload'].get('accepted') is True
               for item in _of_type(loaded, 'acknowledgement')):
            unauthorized_steps.append(command['event']['sim_step'])
    if not unauthorized_steps:
        _pass_if_plant(store, run_id, loaded, rule, 'Sensor A is still reporting on steps where the plant is reporting. No command is standing in a telemetry gap.')
        return
    start = min(unauthorized_steps)
    for step, slot in samples.items():
        if step <= start or 'plant' not in slot or 'sensor-b' not in slot or 'sensor-a' in slot:
            continue
        gaps.append(slot['plant'])
    if not gaps:
        return
    latest = max(gaps, key=lambda item: item['event']['sim_step'])
    _save_simple(
        store, f'{rule}:{run_id}', run_id, None, rule, 'FAIL',
        f'An unauthorized command is still in effect and Sensor A published nothing at step {latest["event"]["sim_step"]}, '
        'while plant feedback and Sensor B continued. This is an ICS analogue of indicator blocking: reporting stopped and command traffic did not. '
        'It is not a claim that a Windows EDR agent was stopped.',
        [_ref(latest)], latest['event']['sim_step'],
    )


def _evasion_sensors_miss_delivery(store, run_id, loaded):
    """Chlorine sensors still match the model while delivery no longer matches the accepted feed."""
    rule = 'evasion-sensors-miss-delivery-v1'
    samples = _samples_by_step(loaded)
    hits = []
    for step, slot in samples.items():
        plant = slot.get('plant')
        sensor_a = slot.get('sensor-a')
        sensor_b = slot.get('sensor-b')
        if not plant or not sensor_a or not sensor_b:
            continue
        payload = plant['event']['payload']
        accepted = payload.get('accepted_feed_mg_s')
        delivery = payload.get('actual_delivery_mg_s')
        residual = payload.get('modeled_residual_mg_l')
        if not all(isinstance(value, (int, float)) for value in (accepted, delivery, residual)):
            continue
        if abs(float(delivery) - float(accepted)) <= FEED_TOLERANCE:
            continue
        if sensor_a['event']['payload'].get('quality') != 'good' or sensor_b['event']['payload'].get('quality') != 'good':
            continue
        if abs(float(sensor_a['event']['payload'].get('value', 99)) - float(residual)) > 0.01:
            continue
        if abs(float(sensor_b['event']['payload'].get('value', 99)) - float(residual)) > 0.01:
            continue
        hits.append(plant)
    if not hits:
        _pass_if_plant(store, run_id, loaded, rule, 'No saved step shows a delivery gap hidden behind sensors that still match the model.')
        return
    latest = max(hits, key=lambda item: item['event']['sim_step'])
    _save_simple(
        store, f'{rule}:{run_id}', run_id, None, rule, 'FAIL',
        f'At step {latest["event"]["sim_step"]} both sensors still match modeled water within 0.01 mg/L, '
        f'while delivery is {latest["event"]["payload"]["actual_delivery_mg_s"]} mg/s and the accepted feed is '
        f'{latest["event"]["payload"]["accepted_feed_mg_s"]} mg/s. A sensor-only view would miss the cut. '
        'Enterprise analogue: T1562.006 Indicator Blocking. This is not that Windows test.',
        [_ref(latest)], latest['event']['sim_step'],
    )


def _evasion_trusted_spoof(store, run_id, loaded):
    """A sample marked good disagrees with the modeled residual."""
    rule = 'evasion-trusted-spoof-v1'
    samples = _samples_by_step(loaded)
    hits = []
    for slot in samples.values():
        plant = slot.get('plant')
        for source in ('sensor-a', 'sensor-b'):
            sample = slot.get(source)
            if not plant or not sample:
                continue
            if sample['event']['payload'].get('quality') != 'good':
                continue
            residual = plant['event']['payload'].get('modeled_residual_mg_l')
            value = sample['event']['payload'].get('value')
            if not isinstance(residual, (int, float)) or not isinstance(value, (int, float)):
                continue
            if abs(float(value) - float(residual)) > 0.01:
                hits.append(sample)
    if not hits:
        _pass_if_plant(store, run_id, loaded, rule, 'No good-quality sample disagrees with modeled water by more than 0.01 mg/L.')
        return
    latest = max(hits, key=lambda item: item['event']['sim_step'])
    _save_simple(
        store, f'{rule}:{run_id}', run_id, None, rule, 'FAIL',
        f'{latest["event"]["source_id"]} reported {latest["event"]["payload"]["value"]} mg/L with quality good at step {latest["event"]["sim_step"]}, '
        'and that value is not the modeled water. A monitor that trusts the quality flag would accept the spoof. '
        'Enterprise analogue: T1562.001 Impair Defenses: Disable or Modify Tools. The sensor was not a Windows agent.',
        [_ref(latest)], latest['event']['sim_step'],
    )


def _evasion_audit_silent(store, run_id, loaded):
    """The accepted feed left baseline and the operator desk published no event in the run."""
    rule = 'evasion-audit-silent-v1'
    desk = [item for item in loaded if item['event']['source_id'] == 'operator-desk']
    unexplained = []
    baseline_feed = float(BASELINE['accepted_feed_mg_s'])
    explained = []
    for item in _of_type(loaded, 'command') + _of_type(loaded, 'acknowledgement'):
        for key in ('requested_feed_mg_s', 'accepted_feed_mg_s'):
            value = item['event']['payload'].get(key)
            if isinstance(value, (int, float)):
                explained.append(float(value))
    for item in _of_type(loaded, 'plant_feedback'):
        feed = item['event']['payload'].get('accepted_feed_mg_s')
        if not isinstance(feed, (int, float)) or abs(float(feed) - baseline_feed) <= FEED_TOLERANCE:
            continue
        if any(abs(float(feed) - known) <= FEED_TOLERANCE for known in explained):
            continue
        unexplained.append(item)
    if unexplained and not desk:
        latest = max(unexplained, key=lambda item: item['event']['sim_step'])
        _save_simple(
            store, f'{rule}:{run_id}', run_id, None, rule, 'FAIL',
            f'Accepted feed is {latest["event"]["payload"]["accepted_feed_mg_s"]} mg/s and the operator desk published no event in this run. '
            'The audit channel is silent while the plant setting moved. Enterprise analogue: T1562.006 Indicator Blocking and T0872 Indicator Removal on Host. '
            'This does not prove a host log was deleted.',
            [_ref(latest)], latest['event']['sim_step'],
        )
        return
    _pass_if_plant(store, run_id, loaded, rule, 'The desk channel is not silent against an unexplained feed change.')


def _latest_step(loaded, default):
    steps = [item['event']['sim_step'] for item in loaded if item['event']['event_type'] == 'plant_feedback']
    return max(steps, default=default)


def _save_simple(store, verdict_id, run_id, change_id, rule_id, status, reason, refs, sim_step, attention=False):
    urgency, confidence = _urgency(status, attention=attention)
    _save(
        store, verdict_id, run_id, change_id, rule_id, status, reason, refs,
        urgency, confidence, {'sim_step': sim_step, 'deadline_steps': RESPONSE_STEPS if rule_id != MISSING_A_RULE else MISSING_A_STEPS},
    )
