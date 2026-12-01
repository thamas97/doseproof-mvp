"""Public front door: one port, loopback collector, read-only evidence API."""
from types import SimpleNamespace
import time

from flask import url_for
from werkzeug.test import Client

from monitor.api_app import create_app as api_app
from monitor.public_app import start_runtime, unused_port
from plant.desk import Desk
from plant.desk_web import create_desk_app


def test_standalone_api_points_at_the_local_desk(tmp_path):
    api = api_app(tmp_path / 'doseproof.db').test_client()
    page = api.get('/operator/')
    assert page.status_code == 200
    assert b'127.0.0.1:5000' in page.data
    assert b'treatment commands' in page.data
    assert b'password' not in page.data.lower()
    assert api.post('/operator/').status_code == 405


def test_front_door_serves_evidence_and_keeps_intake_off_the_public_app(tmp_path, monkeypatch):
    monkeypatch.delenv('MVP_PUBLIC_DEMO', raising=False)
    monkeypatch.setenv('MVP_DESK_USERS_FILE', str(tmp_path / 'users.json'))
    runtime = start_runtime(
        database=tmp_path / 'doseproof.db',
        evidence_dir=tmp_path / 'evidence',
        collector_port=unused_port(),
        observer_port=unused_port(),
        controller_port=unused_port(),
        paused=True,
    )
    try:
        client = Client(runtime.front)
        health = client.get('/api/health')
        assert health.status_code == 200
        assert health.json['database'] == 'readable'
        assert health.json['public_demo'] is False
        before = health.json['counts']['raw_events']
        rejected = client.post('/api/events', data=b'{}', content_type='application/json')
        assert rejected.status_code == 405
        missing = client.post('/intake/events', data=b'{}', content_type='application/json')
        assert missing.status_code == 405
        assert client.get('/api/health').json['counts']['raw_events'] == before
        assert runtime.collector.server_address[0] == '127.0.0.1'
        login = client.get('/operator/login')
        assert login.status_code == 200
        assert b'Operator desk sign-in' in login.data
        assert b'Shared classroom demo' not in login.data
        redirect = client.get('/operator', follow_redirects=False)
        assert redirect.status_code == 302
        assert redirect.headers['Location'] == '/operator/'
        runtime.plant.tick()
        saved = None
        for _ in range(40):
            response = client.get('/api/events?limit=10')
            if response.status_code == 200 and response.json['items']:
                saved = response.json['items']
                break
            time.sleep(0.1)
        assert saved, 'plant event did not reach the collector'
        assert {item['event']['source_id'] for item in saved} >= {'plant-model', 'sensor-a', 'sensor-b'}
    finally:
        runtime.close()


def test_public_demo_shows_shared_sign_ins(tmp_path, monkeypatch):
    monkeypatch.setenv('MVP_PUBLIC_DEMO', '1')
    monkeypatch.setenv('MVP_DESK_USERS_FILE', str(tmp_path / 'demo-users.json'))
    runtime = start_runtime(
        database=tmp_path / 'demo.db',
        evidence_dir=tmp_path / 'evidence',
        collector_port=unused_port(),
        observer_port=unused_port(),
        controller_port=unused_port(),
        paused=True,
    )
    try:
        client = Client(runtime.front)
        page = client.get('/operator/login')
        assert page.status_code == 200
        assert b'demo-requester' in page.data
        assert b'demo-approver' in page.data
        assert b'demo-operator' in page.data
        assert b'not private credentials' in page.data
        health = client.get('/api/health')
        assert health.json['public_demo'] is True
        assert b'demo-requester' not in client.get('/').data
    finally:
        runtime.close()


def test_mounted_desk_links_include_the_operator_prefix(tmp_path):
    state = SimpleNamespace(
        sim_step=0, flow_l_s=10.0, requested_feed_mg_s=15.0, accepted_feed_mg_s=15.0,
        actual_delivery_mg_s=15.0, pump_running=True, modeled_residual_mg_l=1.0,
    )
    desk = Desk(lambda *_args, **_kwargs: {}, lambda *_args, **_kwargs: None, tmp_path / 'audit.jsonl')
    desk_app = create_desk_app(
        desk, lambda: state, control=lambda *_args: 'ok',
        run_state=lambda: ('run-1', False),
        scenario_state=lambda: {'sensor_a_suppressed': False, 'pump_running': True},
    )
    with desk_app.test_request_context('/', environ_overrides={'SCRIPT_NAME': '/operator'}):
        assert url_for('control_run') == '/operator/simulation/control'
        assert url_for('login') == '/operator/login'
