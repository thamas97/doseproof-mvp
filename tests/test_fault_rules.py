"""Stopped-pump and missing-Sensor-A checks over copied events."""
import json

from monitor.api_app import create_app as api_app
from monitor.collector_app import create_app as collector_app
from plant.config import load_baseline
from plant.events import EventFactory, plant_feedback, sensor_observation
from plant.model import PlantModel
from plant.sensors import SensorAdapter


def post_all(tmp_path, events):
    collector = collector_app(tmp_path / 'doseproof.db').test_client()
    api = api_app(tmp_path / 'doseproof.db').test_client()
    for event in events:
        response = collector.post('/intake/events', data=json.dumps(event).encode(), content_type='application/json')
        assert response.status_code in (200, 201), response.json
    return api


def finding(api, rule_id):
    items = [item for item in api.get('/api/findings?limit=40').json['items'] if item['rule_id'] == rule_id]
    assert items
    return items[0]


def test_stopped_pump_is_a_supported_delivery_discrepancy(tmp_path):
    factory = EventFactory('run-pump')
    ack = factory.make('controller', 'acknowledgement', 0, {
        'command_id': 'cmd-1', 'accepted': True, 'accepted_feed_mg_s': 20,
        'reason': 'Setting accepted. Delivery is reported by the plant.',
    }, change_id='chg-pump')
    model = PlantModel(load_baseline())
    model.set_accepted_feed(20)
    model.set_pump_running(False)
    api = post_all(tmp_path, [ack, plant_feedback(factory, model.step())])
    result = finding(api, 'stopped-pump-delivery-v1')
    assert result['status'] == 'FAIL'
    assert result['confidence'] == 'supported'
    assert '20' in result['reason']
    assert '0' in result['reason']


def test_stopped_pump_without_an_acknowledgement_stays_unverified(tmp_path):
    factory = EventFactory('run-pump-unknown')
    model = PlantModel(load_baseline())
    model.set_pump_running(False)
    api = post_all(tmp_path, [plant_feedback(factory, model.step())])
    assert finding(api, 'stopped-pump-delivery-v1')['status'] == 'UNVERIFIED'


def _gap(factory, steps, include_a=False):
    baseline = load_baseline()
    model = PlantModel(baseline)
    sensor_b = SensorAdapter(baseline.sensor_b)
    sensor_a = SensorAdapter(baseline.sensor_a)
    records = []
    for _ in range(steps):
        state = model.step()
        records.append(plant_feedback(factory, state))
        if include_a:
            records.append(sensor_observation(factory, sensor_a.sample(state.modeled_residual_mg_l, state.sim_step)))
        records.append(sensor_observation(factory, sensor_b.sample(state.modeled_residual_mg_l, state.sim_step)))
    return records


def test_missing_sensor_a_is_pending_then_unverified(tmp_path):
    factory = EventFactory('run-missing-a')
    suppress = factory.make('operator-desk', 'lab_action', 0, {
        'actor_id': 'tranos', 'equipment_id': 'contact-tank', 'action': 'suppress_sensor_a',
        'reason': 'Hold Sensor A for the ten-step check.', 'approved': False,
    }, change_id='chg-missing-a')
    early = post_all(tmp_path, [suppress, *_gap(factory, 3)])
    pending = finding(early, 'missing-sensor-a-v1')
    assert pending['status'] == 'PENDING'
    assert pending['confidence'] == 'partial'
    done = post_all(tmp_path, [suppress, *_gap(factory, 10)])
    result = finding(done, 'missing-sensor-a-v1')
    assert result['status'] == 'UNVERIFIED'
    assert 'Sensor B' in result['reason']
    assert all(record['source_id'] != 'sensor-a' for record in result['supporting_records'])


def test_a_sample_during_suppression_fails(tmp_path):
    factory = EventFactory('run-invented-a')
    suppress = factory.make('operator-desk', 'lab_action', 0, {
        'actor_id': 'tranos', 'equipment_id': 'contact-tank', 'action': 'suppress_sensor_a',
        'reason': 'Hold Sensor A.', 'approved': False,
    }, change_id='chg-invented')
    api = post_all(tmp_path, [suppress, *_gap(factory, 2, include_a=True)])
    result = finding(api, 'missing-sensor-a-v1')
    assert result['status'] == 'FAIL'
    assert any(record['source_id'] == 'sensor-a' for record in result['supporting_records'])
