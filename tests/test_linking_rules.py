"""Approved-change and labelled lab-unapproved checks over copied events."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from monitor.api_app import create_app as api_app
from monitor.assurance import expected_residual
from monitor.collector_app import create_app as collector_app
from plant.config import load_baseline
from plant.events import EventFactory, plant_feedback
from plant.model import PlantModel


def post_all(tmp_path, events):
    tmp_path.mkdir(parents=True, exist_ok=True)
    collector = collector_app(tmp_path / 'doseproof.db').test_client()
    api = api_app(tmp_path / 'doseproof.db').test_client()
    for event in events:
        response = collector.post('/intake/events', data=json.dumps(event).encode(), content_type='application/json')
        assert response.status_code in (200, 201), response.json
    return api


def finding(api, rule_id, change_id=None):
    query = '/api/findings?limit=40'
    if change_id:
        query += '&change_id=' + change_id
    items = [item for item in api.get(query).json['items'] if item['rule_id'] == rule_id]
    assert items, api.get('/api/findings?limit=40').json
    return items[0]


def chain(feed=20, approver='thabani', approved_feed=None, target='chlorine_feed_rate'):
    factory = EventFactory('run-approved')
    change = 'chg-approved'
    expires = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    request = factory.make('operator-desk', 'dose_request', 0, {
        'request_id': 'req-1', 'actor_id': 'emmanuel', 'equipment_id': 'dosing-pump-1',
        'chemical': 'sodium-hypochlorite', 'target': target, 'requested_feed_mg_s': feed,
    }, change_id=change)
    approval = factory.make('operator-desk', 'dose_approval', 0, {
        'approval_id': 'apr-1', 'request_id': 'req-1', 'approver_id': approver,
        'equipment_id': 'dosing-pump-1', 'chemical': 'sodium-hypochlorite', 'target': target,
        'approved_feed_mg_s': feed if approved_feed is None else approved_feed, 'expires_at_utc': expires,
    }, change_id=change)
    command = factory.make('operator-desk', 'command', 0, {
        'command_id': 'cmd-1', 'request_id': 'req-1', 'approval_id': 'apr-1', 'actor_id': 'tranos',
        'equipment_id': 'dosing-pump-1', 'requested_feed_mg_s': feed,
    }, change_id=change)
    ack = factory.make('controller', 'acknowledgement', 0, {
        'command_id': 'cmd-1', 'accepted': True, 'accepted_feed_mg_s': feed,
        'reason': 'Setting accepted by controller. Delivery is separate.',
    }, change_id=change)
    return factory, change, [request, approval, command, ack]


def feedback(factory, steps, feed):
    model = PlantModel(load_baseline())
    model.set_accepted_feed(feed)
    return [plant_feedback(factory, model.step()) for _ in range(steps)]


def test_response_expectation_matches_the_plant_model():
    model = PlantModel(load_baseline())
    model.set_accepted_feed(20)
    for _ in range(64):
        state = model.step()
        assert state.modeled_residual_mg_l == pytest.approx(expected_residual(state.sim_step, 0, 20), abs=1e-12)


def test_approved_change_is_pending_until_the_response_window_closes(tmp_path):
    factory, change, events = chain()
    api = post_all(tmp_path, events + feedback(factory, 3, 20))
    result = finding(api, 'approved-change-response-v1', change)
    assert result['status'] == 'PENDING'
    assert result['deadline_steps'] == 8
    assert result['confidence'] == 'partial'
    assert 'safety certificate' in result['scope']


def test_approved_change_passes_when_residuals_match(tmp_path):
    factory, change, events = chain()
    api = post_all(tmp_path, events + feedback(factory, 8, 20))
    result = finding(api, 'approved-change-response-v1', change)
    assert result['status'] == 'PASS'
    assert result['urgency'] == 'information'
    sources = {record['source_id'] for record in result['supporting_records']}
    assert sources == {'operator-desk', 'controller', 'plant-model'}
    assert 'sensor-a' not in sources


def test_residual_disagreement_fails(tmp_path):
    factory, change, events = chain()
    samples = feedback(factory, 8, 20)
    samples[4]['payload']['modeled_residual_mg_l'] = 9
    api = post_all(tmp_path, events + samples)
    assert finding(api, 'approved-change-response-v1')['status'] == 'FAIL'


def test_mismatched_or_self_approval_fails_without_waiting(tmp_path):
    _factory, _change, events = chain(approved_feed=21)
    api = post_all(tmp_path / 'mismatch', events)
    assert finding(api, 'approved-change-response-v1')['status'] == 'FAIL'
    _factory, _change, events = chain(approver='emmanuel')
    api = post_all(tmp_path / 'self', events)
    assert finding(api, 'approved-change-response-v1')['status'] == 'FAIL'


def test_missing_approval_becomes_unverified_after_the_deadline(tmp_path):
    factory = EventFactory('run-waiting')
    request = factory.make('operator-desk', 'dose_request', 0, {
        'request_id': 'req-1', 'actor_id': 'emmanuel', 'equipment_id': 'dosing-pump-1',
        'chemical': 'sodium-hypochlorite', 'target': 'chlorine_feed_rate', 'requested_feed_mg_s': 20,
    }, change_id='chg-wait')
    api = post_all(tmp_path, [request, *feedback(factory, 8, 15)])
    result = finding(api, 'approved-change-response-v1')
    assert result['status'] == 'UNVERIFIED'
    assert 'deadline' in result['reason']


def test_labelled_lab_change_stays_distinct_from_approval(tmp_path):
    factory = EventFactory('run-lab')
    change = 'chg-lab'
    action = factory.make('operator-desk', 'lab_action', 0, {
        'actor_id': 'tranos', 'equipment_id': 'dosing-pump-1', 'action': 'lab_unapproved_change',
        'reason': 'Classroom demonstration of an unapproved change.', 'approved': False,
    }, change_id=change)
    command = factory.make('operator-desk', 'command', 0, {
        'command_id': 'cmd-lab', 'request_id': None, 'approval_id': None, 'actor_id': 'tranos',
        'equipment_id': 'dosing-pump-1', 'requested_feed_mg_s': 20, 'lab_unapproved': True,
    }, change_id=change)
    ack = factory.make('controller', 'acknowledgement', 0, {
        'command_id': 'cmd-lab', 'accepted': True, 'accepted_feed_mg_s': 20,
        'reason': 'Setting accepted by controller. Delivery is separate.',
    }, change_id=change)
    api = post_all(tmp_path, [action, command, ack])
    result = finding(api, 'lab-unapproved-change-v1', change)
    assert result['status'] == 'PASS'
    assert result['urgency'] == 'attention'
    assert 'Authorization was not granted' in result['reason']
    assert api.get('/api/findings?change_id=' + change).json['items']
    assert 'approved-change-response-v1' not in {item['rule_id'] for item in api.get('/api/findings?limit=20').json['items']}
