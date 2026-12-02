"""Dashboard query shape for action trails and explained checks."""
from datetime import datetime, timedelta, timezone
import json

from monitor.api_app import create_app as api_app
from monitor.collector_app import create_app as collector_app
from plant.config import load_baseline
from plant.events import EventFactory, plant_feedback, sensor_observation
from plant.model import PlantModel
from plant.sensors import SensorAdapter


def test_change_filter_and_dashboard_page(tmp_path):
    path = tmp_path / 'doseproof.db'
    collector = collector_app(path).test_client()
    api = api_app(path).test_client()
    factory = EventFactory('run-dashboard')
    change = 'chg-dashboard'
    request = factory.make('operator-desk', 'dose_request', 0, {
        'request_id': 'req-1', 'actor_id': 'emmanuel', 'equipment_id': 'dosing-pump-1',
        'chemical': 'sodium-hypochlorite', 'target': 'chlorine_feed_rate', 'requested_feed_mg_s': 20,
    }, change_id=change)
    sensor = factory.make('sensor-a', 'sensor_observation', 1, {
        'equipment_id': 'contact-tank', 'value': 1.0, 'unit': 'mg/L', 'quality': 'good',
    })
    for event in (request, sensor):
        assert collector.post('/intake/events', data=json.dumps(event).encode(), content_type='application/json').status_code == 201
    changes = api.get('/api/changes').json
    assert changes['items'][0]['change_id'] == change
    trail = api.get('/api/events?change_id=' + change).json['items']
    assert [item['event']['event_type'] for item in trail] == ['dose_request']
    assert api.get('/api/events?change_id=' + change + '&source_id=sensor-a').json['items'] == []
    findings = api.get('/api/findings?change_id=' + change + '&limit=10').json['items']
    assert findings and findings[0]['rule_id'] == 'approved-change-response-v1'
    assert findings[0]['status'] == 'PENDING'
    page = api.get('/')
    assert page.status_code == 200
    assert b'Operator desk' in page.data
    assert b'id="change"' in page.data
    assert b'Waiting for captured events' in page.data
    assert b'name="requested_feed_mg_s"' not in page.data
    assert b'Suppress Sensor A' not in page.data
    script = api.get('/assets/app.js')
    assert script.status_code == 200
    assert b'/api/changes' in script.data
    assert b'/api/series' in script.data
    assert b'/api/summary' in script.data
    assert b'public_demo' in script.data
    assert b'data-dashboard="operations"' in page.data
    assert b'not connected to real treatment equipment' in page.data
    assert b'vs yesterday' not in page.data
    assert b'86.2' not in page.data


def _post(collector, event):
    response = collector.post('/intake/events', data=json.dumps(event).encode(), content_type='application/json')
    assert response.status_code == 201, response.json
    return response


def test_summary_is_empty_until_a_run_exists(tmp_path):
    path = tmp_path / 'doseproof.db'
    collector_app(path)
    body = api_app(path).test_client().get('/api/summary').json
    assert body['run_id'] is None
    assert body['verdict_counts'] == {'PASS': 0, 'FAIL': 0, 'PENDING': 0, 'UNVERIFIED': 0}
    assert body['latest_plant'] is None
    assert body['latest_request'] is None
    assert 'yesterday' not in json.dumps(body)
    assert api_app(path).test_client().get('/api/series?limit=0').status_code == 400
    assert api_app(path).test_client().get('/api/series?change_id=chg').status_code == 400


def test_series_omits_a_missing_sensor_and_keeps_the_later_sample(tmp_path):
    path = tmp_path / 'doseproof.db'
    collector = collector_app(path).test_client()
    api = api_app(path).test_client()
    baseline = load_baseline()
    model = PlantModel(baseline)
    factory = EventFactory('run-series')
    sensor_a = SensorAdapter(baseline.sensor_a)
    sensor_b = SensorAdapter(baseline.sensor_b)
    first = model.step()
    plant = plant_feedback(factory, first)
    sample_a = sensor_observation(factory, sensor_a.sample(first.modeled_residual_mg_l, first.sim_step))
    sample_b = sensor_observation(factory, sensor_b.sample(first.modeled_residual_mg_l, first.sim_step))
    second = model.step()
    for event in (plant, sample_a, sample_b, plant_feedback(factory, second),
                  sensor_observation(factory, sensor_b.sample(second.modeled_residual_mg_l, second.sim_step))):
        _post(collector, event)
    later = json.loads(json.dumps(sample_a))
    later['event_id'] = 'later-sensor-a'
    later['source_seq'] = 50
    now = datetime.now(timezone.utc)
    later['source_timestamp_utc'] = (now + timedelta(milliseconds=20)).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    later['emitted_at_utc'] = (now + timedelta(milliseconds=40)).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    later['payload']['value'] = 1.2
    _post(collector, later)
    series = api.get('/api/series?limit=10').json
    assert [step['sim_step'] for step in series['steps']] == [1, 2]
    assert series['steps'][0]['sensor_a_mg_l'] == 1.2
    assert 'sensor_a_mg_l' not in series['steps'][1]
    assert isinstance(series['steps'][1]['sensor_b_mg_l'], float)
    assert series['steps'][1]['actual_delivery_mg_s'] == 15
    assert 0 not in (series['steps'][1].get('sensor_a_mg_l'),)
    summary = api.get('/api/summary').json
    assert summary['latest_plant']['pump_running'] is True
    assert summary['latest_plant']['sim_step'] == 2
    assert summary['latest_request'] is None
    assert summary['latest_acknowledgement'] is None
    assert 'delta' not in summary
    assert 'versus_yesterday' not in summary
    rules = {item['rule_id'] for item in summary['latest_by_rule']}
    assert 'sensor-model-consistency-v1' in rules
    filtered = api.get('/api/summary?change_id=chg-not-a-sensor').json
    assert filtered['verdict_counts'] == {'PASS': 0, 'FAIL': 0, 'PENDING': 0, 'UNVERIFIED': 0}
    assert filtered['latest_plant']['sim_step'] == 2
