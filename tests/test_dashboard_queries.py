"""Dashboard query shape for action trails and explained checks."""
import json

from monitor.api_app import create_app as api_app
from monitor.collector_app import create_app as collector_app
from plant.events import EventFactory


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
    assert b'public_demo' in script.data
