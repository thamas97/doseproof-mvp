"""Threat demonstrations and the incident report."""
import json
from pathlib import Path

import pytest

from monitor.api_app import create_app as api_app
from monitor.collector_app import create_app as collector_app
from monitor.incident_report import build_incident, render_html, render_markdown
from plant.config import ServiceSettings
from plant.app import Plant
from plant.desk import DeskError
from plant.desk_users import USERS
from plant.events import EventFactory, plant_feedback, sensor_observation
from plant.model import PlantModel
from plant.sensors import SensorAdapter
from plant.config import load_baseline


def post_all(folder, events):
    folder.mkdir(parents=True, exist_ok=True)
    collector = collector_app(folder / 'doseproof.db').test_client()
    api = api_app(folder / 'doseproof.db').test_client()
    for event in events:
        response = collector.post('/intake/events', data=json.dumps(event).encode(), content_type='application/json')
        assert response.status_code == 201, response.json
    return api


def status(api, rule_id):
    scenarios = api.get('/api/threats').json['scenarios']
    return next(item for item in scenarios if item['rule_id'] == rule_id)


def test_unauthorized_command_fails_and_the_label_stays_honest(tmp_path):
    factory = EventFactory('run-threat-01')
    change = 'chg-unauth'
    action = factory.make('operator-desk', 'lab_action', 0, {
        'actor_id': 'tranos', 'equipment_id': 'dosing-pump-1', 'action': 'lab_unapproved_change',
        'reason': 'THREAT-01 classroom demo.', 'approved': False,
    }, change_id=change)
    command = factory.make('operator-desk', 'command', 0, {
        'command_id': 'cmd-unauth', 'request_id': None, 'approval_id': None, 'actor_id': 'tranos',
        'equipment_id': 'dosing-pump-1', 'requested_feed_mg_s': 20, 'lab_unapproved': True,
    }, change_id=change)
    ack = factory.make('controller', 'acknowledgement', 0, {
        'command_id': 'cmd-unauth', 'accepted': True, 'accepted_feed_mg_s': 20,
        'reason': 'Setting accepted. Delivery is separate.',
    }, change_id=change)
    api = post_all(tmp_path, [action, command, ack])
    found = status(api, 'unauthorized-command-v1')
    assert found['status'] == 'FAIL'
    assert found['severity'] == 'high'
    assert found['confidence'] == 'supported'
    assert found['id'] == 'THREAT-01'
    assert any(step.startswith('1.') or 'approver' in step.lower() or 'unapproved' in step.lower() for step in found['immediate_fix'])
    assert found['recommendations_only'] is True
    lab = next(item for item in api.get('/api/findings?limit=20').json['items'] if item['rule_id'] == 'lab-unapproved-change-v1')
    assert lab['status'] == 'PASS'


def test_delivery_and_concealed_setting_fail_on_saved_feedback(tmp_path):
    factory = EventFactory('run-threat-24')
    model = PlantModel(load_baseline())
    model.delivery_factor = 0.5
    halved = plant_feedback(factory, model.step())
    api = post_all(tmp_path / 'half', [halved])
    assert status(api, 'delivery-discrepancy-v1')['status'] == 'FAIL'
    assert status(api, 'concealed-setting-v1')['status'] == 'PASS'
    model = PlantModel(load_baseline())
    model.set_accepted_feed(30)
    hidden = plant_feedback(factory, model.step())
    hidden['run_id'] = 'run-conceal'
    api = post_all(tmp_path / 'hide', [hidden])
    concealed = status(api, 'concealed-setting-v1')
    assert concealed['status'] == 'FAIL'
    assert '30' in concealed['what_happened']
    assert concealed['severity'] == 'high'
    assert status(api, 'unauthorized-command-v1')['status'] == 'PASS'


def test_spoofed_sensor_fails_the_consistency_check(tmp_path):
    baseline = load_baseline()
    model = PlantModel(baseline)
    factory = EventFactory('run-spoof')
    state = model.step()
    sensor_b = SensorAdapter(baseline.sensor_b)
    events = [
        plant_feedback(factory, state),
        sensor_observation(factory, SensorAdapter(baseline.sensor_a).sample(state.modeled_residual_mg_l, state.sim_step)),
        sensor_observation(factory, sensor_b.sample(state.modeled_residual_mg_l, state.sim_step)),
    ]
    events[1]['payload']['value'] = 5.0
    api = post_all(tmp_path, events)
    found = status(api, 'sensor-model-consistency-v1')
    assert found['id'] == 'THREAT-03'
    assert found['status'] == 'FAIL'
    assert any('Sensor B' in step for step in found['immediate_fix'])


def test_incident_report_exports_do_not_command_the_plant(tmp_path):
    baseline = load_baseline()
    model = PlantModel(baseline)
    model.set_accepted_feed(30)
    factory = EventFactory('run-report')
    api = post_all(tmp_path, [plant_feedback(factory, model.step())])
    report = api.get('/api/report.json')
    assert report.status_code == 200
    body = report.json
    assert body['disclaimer'].startswith('Recommendations only')
    concealed = next(item for item in body['findings'] if item['id'] == 'THREAT-04')
    assert concealed['status'] == 'FAIL'
    assert len(concealed['immediate_fix']) >= 3
    markdown = api.get('/api/report.md')
    assert markdown.status_code == 200
    assert b'THREAT-04' in markdown.data
    assert b'Immediate fix' in markdown.data
    page = api.get('/api/report.html')
    assert page.status_code == 200
    assert b'Immediate fix' in page.data
    assert b'T1692.001' in page.data
    assert b'does not send' in page.data.lower()
    built = build_incident('run-report', [])
    assert 'THREAT-01' in render_markdown(built)
    assert 'T0819' in render_html(built)


def test_spoof_and_conceal_are_labelled_and_reset_clears_them(tmp_path):
    settings = ServiceSettings('127.0.0.1', 0, 0, 0, 'http://127.0.0.1:9/none', tmp_path / 'evidence')
    plant = Plant('run-demo-plant', settings=settings)
    try:
        plant._arm = None
        from plant.demo import _arm_spoof, _arm_conceal
        _arm_spoof(plant, USERS['tranos'])
        sample = plant.sensor_a.sample(1.0, 1)
        assert sample.value_mg_l == 5.0
        kinds = [json.loads(line)['payload']['action'] for line in plant.publisher.jsonl_path.read_text().splitlines()]
        assert 'spoof_sensor_a' in kinds
        _arm_conceal(plant, USERS['tranos'])
        assert plant.model.accepted_feed_mg_s == 30
        assert plant.model.delivery_factor == 1
        plant._reset_run()
        assert plant.sensor_a.spoof_mg_l is None
        assert plant.model.accepted_feed_mg_s == 15
        assert plant.paused is True
    finally:
        plant.publisher.close()
        for publisher in plant.replay_publishers:
            publisher.close()


def _baseline(run):
    baseline = load_baseline()
    model = PlantModel(baseline)
    factory = EventFactory(run)
    state = model.step()
    return factory, [
        plant_feedback(factory, state),
        sensor_observation(factory, SensorAdapter(baseline.sensor_a).sample(state.modeled_residual_mg_l, state.sim_step)),
        sensor_observation(factory, SensorAdapter(baseline.sensor_b).sample(state.modeled_residual_mg_l, state.sim_step)),
    ]


def test_baseline_has_no_failing_threat(tmp_path):
    _factory, events = _baseline('run-clean')
    api = post_all(tmp_path, events)
    scenarios = api.get('/api/threats').json['scenarios']
    threats = [item for item in scenarios if item['id'].startswith('THREAT')]
    assert [item['status'] for item in threats] == ['PASS', 'PASS', 'PASS', 'PASS']
    assert all(item['status'] != 'FAIL' for item in scenarios)


def test_each_trigger_fails_only_its_own_check(tmp_path):
    factory, events = _baseline('run-only-01')
    change = 'chg-only'
    events += [
        factory.make('operator-desk', 'lab_action', 1, {
            'actor_id': 'tranos', 'equipment_id': 'dosing-pump-1', 'action': 'lab_unapproved_change',
            'reason': 'only threat 1', 'approved': False,
        }, change_id=change),
        factory.make('operator-desk', 'command', 1, {
            'command_id': 'cmd-only', 'request_id': None, 'approval_id': None, 'actor_id': 'tranos',
            'equipment_id': 'dosing-pump-1', 'requested_feed_mg_s': 20, 'lab_unapproved': True,
        }, change_id=change),
        factory.make('controller', 'acknowledgement', 1, {
            'command_id': 'cmd-only', 'accepted': True, 'accepted_feed_mg_s': 20,
            'reason': 'Accepted without approval.',
        }, change_id=change),
    ]
    api = post_all(tmp_path / 't1', events)
    failed = [item['id'] for item in api.get('/api/threats').json['scenarios'] if item['status'] == 'FAIL']
    assert failed == ['THREAT-01']


def test_baseline_evasions_stay_quiet(tmp_path):
    _factory, events = _baseline('run-clean-evasion')
    api = post_all(tmp_path, events)
    evasions = api.get('/api/threats').json['evasions']
    assert [item['status'] for item in evasions] == ['PASS', 'PASS', 'PASS', 'PASS']


def test_each_evasion_fails_from_saved_events(tmp_path):
    baseline = load_baseline()
    model = PlantModel(baseline)
    model.delivery_factor = 0.5
    state = model.step()
    factory = EventFactory('run-evasion-02')
    sensors = []
    for settings in (baseline.sensor_a, baseline.sensor_b):
        sample = sensor_observation(factory, SensorAdapter(settings).sample(state.modeled_residual_mg_l, state.sim_step))
        sample['payload']['value'] = state.modeled_residual_mg_l
        sensors.append(sample)
    api = post_all(tmp_path / 'cut', [plant_feedback(factory, state), *sensors])
    body = api.get('/api/threats').json
    assert next(item['status'] for item in body['scenarios'] if item['id'] == 'THREAT-02') == 'FAIL'
    evasion = next(item for item in body['evasions'] if item['id'] == 'EVASION-02')
    assert evasion['status'] == 'FAIL'
    assert any(tech['id'] == 'T1562.006' for tech in evasion['attack'])

    spoof_factory = EventFactory('run-evasion-03')
    clean = PlantModel(baseline).step()
    spoofed = sensor_observation(spoof_factory, SensorAdapter(baseline.sensor_a).sample(clean.modeled_residual_mg_l, clean.sim_step))
    spoofed['payload']['value'] = 5.0
    api = post_all(tmp_path / 'spoof', [
        plant_feedback(spoof_factory, clean),
        spoofed,
        sensor_observation(spoof_factory, SensorAdapter(baseline.sensor_b).sample(clean.modeled_residual_mg_l, clean.sim_step)),
    ])
    evasions = api.get('/api/threats').json['evasions']
    assert next(item['status'] for item in evasions if item['id'] == 'EVASION-03') == 'FAIL'
    assert 'T1562.001' in json.dumps(next(item for item in evasions if item['id'] == 'EVASION-03'))

    hidden_factory = EventFactory('run-evasion-04')
    hidden_model = PlantModel(baseline)
    hidden_model.set_accepted_feed(30)
    api = post_all(tmp_path / 'silent', [plant_feedback(hidden_factory, hidden_model.step())])
    report = api.get('/api/report.md').data
    assert b'EVASION-04' in report
    assert b'Immediate fix' in report

    gap_factory = EventFactory('run-evasion-01')
    gap_model = PlantModel(baseline)
    first = gap_model.step()
    events = [
        plant_feedback(gap_factory, first),
        sensor_observation(gap_factory, SensorAdapter(baseline.sensor_a).sample(first.modeled_residual_mg_l, first.sim_step)),
        sensor_observation(gap_factory, SensorAdapter(baseline.sensor_b).sample(first.modeled_residual_mg_l, first.sim_step)),
        gap_factory.make('operator-desk', 'command', first.sim_step, {
            'command_id': 'cmd-gap', 'request_id': None, 'approval_id': None, 'actor_id': 'tranos',
            'equipment_id': 'dosing-pump-1', 'requested_feed_mg_s': 20, 'lab_unapproved': True,
        }, change_id='chg-gap'),
        gap_factory.make('controller', 'acknowledgement', first.sim_step, {
            'command_id': 'cmd-gap', 'accepted': True, 'accepted_feed_mg_s': 20, 'reason': 'Accepted.',
        }, change_id='chg-gap'),
    ]
    later = gap_model.step()
    events.append(plant_feedback(gap_factory, later))
    events.append(sensor_observation(gap_factory, SensorAdapter(baseline.sensor_b).sample(later.modeled_residual_mg_l, later.sim_step)))
    api = post_all(tmp_path / 'gap', events)
    payload = api.get('/api/threats').json
    assert next(item['status'] for item in payload['scenarios'] if item['id'] == 'THREAT-01') == 'FAIL'
    assert next(item['status'] for item in payload['scenarios'] if item['id'] == 'THREAT-03') == 'PASS'
    assert next(item['status'] for item in payload['evasions'] if item['id'] == 'EVASION-01') == 'FAIL'


def test_attacker_route_needs_no_session(tmp_path):
    from plant.desk_web import create_desk_app
    seen = {}

    def control(user, action, run_id):
        seen['user'] = user.user_id
        seen['action'] = action
        seen['run_id'] = run_id
        if action != 'demo_reset' and seen.get('locked'):
            raise DeskError('already running')
        seen['locked'] = action != 'demo_reset'
        return 'armed'

    app = create_desk_app(
        object(),
        lambda: None,
        control=control,
        run_state=lambda: ('run-live', False),
        scenario_state=lambda: {'active_threat': 'THREAT-01' if seen.get('locked') else None, 'demo_message': 'armed'},
    )
    client = app.test_client()
    refused = client.post('/attacker/run', json={'scenario': 'THREAT-09'})
    assert refused.status_code == 400
    first = client.post('/attacker/run', json={'scenario': 'THREAT-02'})
    assert first.status_code == 200
    assert first.json['simulated'] is True
    assert first.json['emulation'] == 'atomic-style'
    assert seen == {'user': 'tranos', 'action': 'demo_delivery', 'run_id': 'run-live', 'locked': True}
    overlap = client.post('/attacker/run', json={'scenario': 'THREAT-03'})
    assert overlap.status_code == 409
    cleanup = client.post('/attacker/run', json={'scenario': 'cleanup'})
    assert cleanup.status_code == 200
    assert seen['action'] == 'demo_reset'
    catalog = client.get('/attacker/catalog')
    assert catalog.status_code == 200
    assert catalog.json['emulation'] == 'atomic-style'
    assert 'not Atomic Red Team ICS' in catalog.json['honesty']
    page = (Path(__file__).resolve().parents[1] / 'dashboard' / 'index.html').read_text(encoding='utf-8')
    assert 'Atomic-style emulation' in page
    assert 'not connected to real treatment equipment' in page

    from plant.demo import DEMO_ACTIONS, _reset_baseline, start_demo
    assert 'demo_four' not in DEMO_ACTIONS
    settings = ServiceSettings('127.0.0.1', 0, 0, 0, 'http://127.0.0.1:9/none', tmp_path / 'evidence')
    plant = Plant('run-lock', settings=settings)
    try:
        plant.active_threat = 'THREAT-01'
        with pytest.raises(DeskError):
            start_demo(plant, USERS['tranos'], 'demo_spoof')
        plant.sensor_a.spoof_mg_l = 5
        plant.model.delivery_factor = 0.5
        _reset_baseline(plant)
        assert plant.active_threat is None
        assert plant.sensor_a.spoof_mg_l is None
        assert plant.model.delivery_factor == 1
        assert plant.paused is False
        assert plant.run_id != 'run-lock'
    finally:
        plant.publisher.close()
        for publisher in plant.replay_publishers:
            publisher.close()
