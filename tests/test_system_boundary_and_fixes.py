"""System boundary, regression, and Layer 1–8 hardening tests."""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import time

import pytest

from monitor import storage
from monitor.api_app import create_app as api_app
from monitor.assurance import AUTO_PUMP_RULE, AUTO_SENSOR_RULE, DELAY_RULE
from monitor.collector_app import create_app as collector_app
from monitor.storage import EvidenceStore, open_read_only
from plant.app import Plant
from plant.config import ServiceSettings, load_baseline, load_service_settings
from plant.desk import Desk
from plant.desk_users import USERS
from plant.events import EventFactory, Publisher, plant_feedback, sensor_observation, source_heartbeat
from plant.model import PlantModel
from plant.sensors import SensorAdapter

ROOT = Path(__file__).resolve().parents[1]


def _post(client, event):
    return client.post('/intake/events', data=json.dumps(event).encode('utf-8'), content_type='application/json')


# ---------------------------------------------------------------------------
# Passive boundary, FUXA hygiene, and SDLC script checks
# ---------------------------------------------------------------------------
def test_monitor_never_imports_plant_modules():
    """DoseProof monitoring (Layers 2–7) must remain strictly passive with zero plant imports."""
    for py_file in (ROOT / 'monitor').rglob('*.py'):
        tree = ast.parse(py_file.read_text(encoding='utf-8'), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith('plant'), f'{py_file} imports {alias.name}'
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ''
                assert not module.startswith('plant'), f'{py_file} imports from {module}'


def test_fuxa_exports_and_readme_use_standard_ports_without_personal_paths():
    overview = (ROOT / 'fuxa' / 'doseproof-process-overview.fuxap').read_text(encoding='utf-8')
    console = (ROOT / 'fuxa' / 'doseproof-scenario-console.fuxap').read_text(encoding='utf-8')
    readme = (ROOT / 'fuxa' / 'README.md').read_text(encoding='utf-8')
    for text in (overview, console, readme):
        assert '25202' not in text and '25200' not in text
        assert '.capability-review' not in text
    assert '127.0.0.1:5002/api/sources' in overview
    assert '127.0.0.1:5002' in console
    assert '127.0.0.1:5000' in console


def test_setup_script_guards_lockfile_overwrite_and_cross_platform_launcher_exists():
    setup_ps1 = (ROOT / 'scripts' / 'setup-python.ps1').read_text(encoding='utf-8')
    assert 'param([switch]$UpdateLock)' in setup_ps1
    assert 'if ($UpdateLock)' in setup_ps1
    assert (ROOT / 'scripts' / 'start_mvp.py').is_file()
    assert (ROOT / '.github' / 'workflows' / 'ci.yml').is_file()
    env_example = (ROOT / '.env.example').read_text(encoding='utf-8')
    for key in ('MVP_CONTROLLER_PORT', 'MVP_DATABASE', 'MVP_EVIDENCE_DIR', 'MVP_DESK_USERS_FILE'):
        assert key in env_example


# ---------------------------------------------------------------------------
# Layer 1 fixes: MVP_EVIDENCE_DIR, Desk persistence, Publisher thread exit, Pause heartbeats
# ---------------------------------------------------------------------------
def test_service_settings_honors_mvp_evidence_dir(tmp_path, monkeypatch):
    custom = tmp_path / 'custom-evidence'
    monkeypatch.setenv('MVP_EVIDENCE_DIR', str(custom))
    settings = load_service_settings()
    assert settings.evidence_dir == custom.resolve()


def test_desk_persists_pending_and_approved_requests_across_restart_and_clears_on_reset(tmp_path):
    audit_path = tmp_path / 'run-1' / 'desk-audit.jsonl'
    emitted = []

    def emit(event_type, payload, change_id=None):
        event = {'event_type': event_type, 'payload': payload, 'change_id': change_id}
        emitted.append(event)
        return event

    desk1 = Desk(emit, lambda *_args: None, audit_path)
    req = desk1.create_request(USERS['emmanuel'], 20.0)
    desk1.approve(USERS['thabani'], req.request_id)
    assert desk1.state_path.is_file()

    # Recreate Desk on same run directory (simulating a plant process restart)
    desk2 = Desk(emit, lambda *_args: None, audit_path)
    assert req.request_id in desk2.requests
    restored = desk2.requests[req.request_id]
    assert restored.status == 'approved'
    assert restored.approval['approver_id'] == 'thabani'
    assert restored.requested_feed_mg_s == 20.0

    # Resetting for a new run clears state cleanly
    new_audit = tmp_path / 'run-next' / 'desk-audit.jsonl'
    desk2.reset_for_run(new_audit)
    assert desk2.requests == {}


def test_plant_skips_caught_up_spools_and_emits_pause_resume_heartbeats(tmp_path):
    # Create an already-caught-up historical run spool
    old_run = tmp_path / 'old-finished-run'
    old_run.mkdir()
    spool = old_run / 'plant-source-records.jsonl'
    sample_line = b'{"example":1}\n'
    spool.write_bytes(sample_line)
    (old_run / 'plant-source-records.cursor.json').write_text(json.dumps({'offset': len(sample_line)}), encoding='utf-8')
    assert Publisher.has_pending_records(spool) is False

    settings = ServiceSettings('127.0.0.1', 0, 0, 0, 'http://127.0.0.1:9/none', tmp_path)
    plant = Plant('run-hb', settings=settings)
    try:
        # No idle replay publisher thread spawned for already-caught-up historical run
        assert plant.replay_publishers == []
        plant.tick()
        plant._control_run(USERS['tranos'], 'pause', plant.run_id)
        plant._control_run(USERS['tranos'], 'resume', plant.run_id)
        records = [json.loads(line) for line in plant.publisher.jsonl_path.read_text(encoding='utf-8').splitlines()]
        heartbeats = [r for r in records if r['event_type'] == 'source_heartbeat']
        assert [(h['source_id'], h['payload']['status']) for h in heartbeats] == [
            ('plant-model', 'paused'),
            ('plant-model', 'running'),
        ]
    finally:
        plant.publisher.close()
        for pub in plant.replay_publishers:
            pub.close()


def test_event_factory_never_emits_timestamp_before_source_time(monkeypatch):
    import plant.events as plant_events
    times = iter(['2026-11-30T14:54:55.759Z', '2026-11-30T14:54:55.757Z'])
    monkeypatch.setattr(plant_events, 'utc_now', lambda: next(times))
    factory = EventFactory('run-clock')
    ev = factory.make('sensor-a', 'sensor_observation', 1, {'equipment_id': 'contact-tank', 'value': 1.0, 'unit': 'mg/L', 'quality': 'good'})
    assert ev['source_timestamp_utc'] <= ev['emitted_at_utc']
    # Also when caller passes explicit source_time ahead of a backward wall-clock step
    ev2 = factory.make('sensor-a', 'sensor_observation', 2, {'equipment_id': 'contact-tank', 'value': 1.0, 'unit': 'mg/L', 'quality': 'good'}, source_time='2026-11-30T14:54:55.900Z')
    assert ev2['emitted_at_utc'] >= ev2['source_timestamp_utc']


# ---------------------------------------------------------------------------
# Layers 2–3 fixes: Persistent collector writer & source_heartbeat validation
# ---------------------------------------------------------------------------
def test_collector_reuses_persistent_store_without_migrating_every_post(tmp_path, monkeypatch):
    db = tmp_path / 'doseproof.db'
    migrate_calls = 0
    original_migrate = EvidenceStore._migrate

    def counting_migrate(self):
        nonlocal migrate_calls
        migrate_calls += 1
        return original_migrate(self)

    monkeypatch.setattr(EvidenceStore, '_migrate', counting_migrate)
    app = collector_app(db)
    try:
        client = app.test_client()
        baseline = load_baseline()
        model = PlantModel(baseline)
        factory = EventFactory('run-persist-conn')
        for _ in range(5):
            state = model.step()
            assert _post(client, plant_feedback(factory, state)).status_code == 201
        assert migrate_calls == 1
    finally:
        app.extensions['close_store']()


@pytest.mark.parametrize('bad_payload,change_id', [
    ({'status': 'bogus'}, None),
    ({'status': 'paused', 'reason': '   '}, None),
    ({'status': 'paused'}, 'unexpected-change-id'),
])
def test_source_heartbeat_validation_rejects_invalid_and_accepts_valid(tmp_path, bad_payload, change_id):
    db = tmp_path / 'hb.db'
    collector = collector_app(db)
    try:
        client = collector.test_client()
        factory = EventFactory('run-hb-val')
        bad = factory.make('plant-model', 'source_heartbeat', 1, bad_payload, change_id=change_id)
        assert _post(client, bad).status_code == 422
        good = source_heartbeat(factory, 'plant-model', 1, 'paused', 'Operator pressed Pause')
        assert _post(client, good).status_code == 201
    finally:
        collector.extensions['close_store']()


# ---------------------------------------------------------------------------
# Layers 4–7 fixes: source_health pause detection, status_history, autonomous rules,
# delayed-response-v1, migration v2->v3 indexes, /api/assurance & /api/summary
# ---------------------------------------------------------------------------
def test_migration_v2_to_v3_creates_indexes_and_enables_wal(tmp_path, monkeypatch):
    db = tmp_path / 'upgrade.db'
    with monkeypatch.context() as legacy:
        legacy.setattr(storage, 'MIGRATIONS', ('001_evidence.sql', '002_prevent_replacement.sql'))
        legacy.setattr(storage, 'SCHEMA_VERSION', 2)
        with EvidenceStore(db):
            pass
    with EvidenceStore(db) as store:
        conn = store._conn
        assert conn.execute('PRAGMA user_version').fetchone()[0] == 3
        assert conn.execute('PRAGMA journal_mode').fetchone()[0].lower() == 'wal'
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert tables == {'raw_events', 'validation_errors', 'normalized_events', 'linked_evidence', 'source_health', 'verdicts'}
        indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        assert {
            'normalized_events_run_step',
            'normalized_events_run_type_step',
            'verdicts_run_rule_recorded',
            'validation_errors_code_recorded',
            'source_health_run_source',
        } <= indexes


def test_source_health_tracks_pause_resume_and_status_history_preserves_transitions(tmp_path):
    db = tmp_path / 'pause.db'
    collector = collector_app(db)
    api = api_app(db).test_client()
    try:
        client = collector.test_client()
        baseline = load_baseline()
        model = PlantModel(baseline)
        sa, sb = SensorAdapter(baseline.sensor_a), SensorAdapter(baseline.sensor_b)
        factory = EventFactory('run-pause')

        state = model.step()
        fb = plant_feedback(factory, state)
        obs_a = sensor_observation(factory, sa.sample(state.modeled_residual_mg_l, state.sim_step))
        obs_b = sensor_observation(factory, sb.sample(state.modeled_residual_mg_l, state.sim_step))
        for ev in (fb, obs_a, obs_b):
            assert _post(client, ev).status_code == 201

        assert api.get('/api/sources').json['simulation_paused'] is False
        # Pause simulation via heartbeat
        time.sleep(0.01)
        assert _post(client, source_heartbeat(factory, 'plant-model', state.sim_step, 'paused', 'Operator pressed Pause')).status_code == 201
        src_paused = api.get('/api/sources').json
        assert src_paused['simulation_paused'] is True
        assert 'Pause' in src_paused['pause_reason']

        # Resume simulation via heartbeat
        time.sleep(0.01)
        assert _post(client, source_heartbeat(factory, 'plant-model', state.sim_step, 'running', 'Operator pressed Resume')).status_code == 201
        assert api.get('/api/sources').json['simulation_paused'] is False

        # Trigger identity conflict to verify verdict status_history records PASS -> UNVERIFIED
        conflicting = json.loads(json.dumps(obs_a))
        conflicting['payload']['value'] += 0.5
        assert _post(client, conflicting).status_code == 409
        finding = api.get('/api/findings').json['items'][0]
        assert finding['status'] == 'UNVERIFIED'
        assert [h['status'] for h in finding['status_history']] == ['PASS', 'UNVERIFIED']
    finally:
        collector.extensions['close_store']()


def test_unannounced_pump_stop_and_sensor_gap_detected_without_lab_action(tmp_path):
    db = tmp_path / 'auto-faults.db'
    collector = collector_app(db)
    api = api_app(db).test_client()
    try:
        client = collector.test_client()
        baseline = load_baseline()
        model = PlantModel(baseline)
        sa, sb = SensorAdapter(baseline.sensor_a), SensorAdapter(baseline.sensor_b)
        factory = EventFactory('run-unannounced')

        # 10 steps where sensor-a silently drops out (no lab_action!) and step 10 pump stops unannounced
        for step in range(1, 11):
            if step == 10:
                model.set_pump_running(False)
            state = model.step()
            assert _post(client, plant_feedback(factory, state)).status_code == 201
            assert _post(client, sensor_observation(factory, sb.sample(state.modeled_residual_mg_l, state.sim_step))).status_code == 201
            # Intentionally omit sensor-a for all 10 steps without any lab_action

        # /api/changes stays empty (no lab_action/approval chain), while /api/assurance catches both faults!
        assert api.get('/api/changes?run_id=run-unannounced').json['items'] == []
        assurance = api.get('/api/assurance?run_id=run-unannounced').json['items']
        by_rule = {item['rule_id']: item for item in assurance}
        assert AUTO_PUMP_RULE in by_rule and by_rule[AUTO_PUMP_RULE]['status'] == 'FAIL'
        assert AUTO_SENSOR_RULE in by_rule and by_rule[AUTO_SENSOR_RULE]['status'] == 'UNVERIFIED'
        assert by_rule[AUTO_SENSOR_RULE]['missing_source'] == 'sensor-a'
    finally:
        collector.extensions['close_store']()


def test_delayed_response_rule_passes_valid_curve_and_fails_tampered_curve(tmp_path):
    db = tmp_path / 'delay.db'
    collector = collector_app(db)
    api = api_app(db).test_client()
    try:
        client = collector.test_client()
        baseline = load_baseline()

        # Run 1: Genuine PlantModel delayed response -> PASS
        model_ok = PlantModel(baseline)
        f_ok = EventFactory('run-delay-ok')
        ack_ok = f_ok.make('controller', 'acknowledgement', 0, {
            'command_id': 'cmd-1', 'accepted': True, 'accepted_feed_mg_s': 20.0, 'reason': 'ok',
        }, change_id='chg-ok')
        assert _post(client, ack_ok).status_code == 201
        # Pending before 8 steps arrive
        assert api.get('/api/assurance?run_id=run-delay-ok').json['items'][0]['status'] == 'PENDING'
        model_ok.set_accepted_feed(20.0)
        for _ in range(8):
            assert _post(client, plant_feedback(f_ok, model_ok.step())).status_code == 201
        ok_item, = api.get('/api/assurance?run_id=run-delay-ok').json['items']
        assert ok_item['rule_id'] == DELAY_RULE and ok_item['status'] == 'PASS'
        assert [h['status'] for h in ok_item['status_history']] == ['PENDING', 'PASS']

        # Run 2: Tampered residual jumping immediately on step 1 -> FAIL
        model_bad = PlantModel(baseline)
        f_bad = EventFactory('run-delay-bad')
        ack_bad = f_bad.make('controller', 'acknowledgement', 0, {
            'command_id': 'cmd-2', 'accepted': True, 'accepted_feed_mg_s': 20.0, 'reason': 'ok',
        }, change_id='chg-bad')
        assert _post(client, ack_bad).status_code == 201
        model_bad.set_accepted_feed(20.0)
        for step in range(1, 9):
            ev = plant_feedback(f_bad, model_bad.step())
            if step == 1:
                ev['payload']['modeled_residual_mg_l'] = 1.5  # violates 4-step transport delay
            assert _post(client, ev).status_code == 201
        bad_item, = api.get('/api/assurance?run_id=run-delay-bad').json['items']
        assert bad_item['rule_id'] == DELAY_RULE and bad_item['status'] == 'FAIL'
        assert 'step 1' in bad_item['reason']
    finally:
        collector.extensions['close_store']()


def test_api_summary_event_type_filter_and_read_only_refusal(tmp_path):
    db = tmp_path / 'summary.db'
    collector = collector_app(db)
    api = api_app(db).test_client()
    try:
        client = collector.test_client()
        baseline = load_baseline()
        model = PlantModel(baseline)
        sa, sb = SensorAdapter(baseline.sensor_a), SensorAdapter(baseline.sensor_b)
        factory = EventFactory('run-sum')
        state = model.step()
        for ev in (
            plant_feedback(factory, state),
            sensor_observation(factory, sa.sample(state.modeled_residual_mg_l, state.sim_step)),
            sensor_observation(factory, sb.sample(state.modeled_residual_mg_l, state.sim_step)),
            source_heartbeat(factory, 'plant-model', state.sim_step, 'running', 'steady'),
        ):
            assert _post(client, ev).status_code == 201

        hb_only = api.get('/api/events?run_id=run-sum&event_type=source_heartbeat').json['items']
        assert len(hb_only) == 1 and hb_only[0]['event']['event_type'] == 'source_heartbeat'

        summary = api.get('/api/summary?run_id=run-sum&event_type=plant_feedback').json
        assert summary['run_id'] == 'run-sum'
        assert summary['simulation_paused'] is False
        assert summary['health']['counts']['normalized_events'] == 4
        assert len(summary['sources']) == 3
        assert len(summary['findings']) == 1 and summary['findings'][0]['status'] == 'PASS'
        # Filtered event table only has plant_feedback while chart_events keeps all 3 observations!
        assert len(summary['events']) == 1 and summary['events'][0]['event']['event_type'] == 'plant_feedback'
        assert len(summary['chart_events']) == 3

        # Read-only boundary still enforced on new endpoints
        for endpoint in ('/api/summary', '/api/assurance'):
            assert api.post(endpoint, json={}).status_code == 405
            assert api.delete(endpoint).status_code == 405
    finally:
        collector.extensions['close_store']()


def test_four_cyber_threat_demo_scenarios_end_to_end(tmp_path):
    """Verify baseline + all 4 cyber threat scenarios through live HTTP Collector -> SQLite -> Read-Only API."""
    import importlib.util
    import threading
    from werkzeug.serving import make_server
    from monitor.assurance import CONCEALED_RULE
    from tests.support import free_port

    spec = importlib.util.spec_from_file_location('run_demo_scenarios', ROOT / 'scripts' / 'run-demo-scenarios.py')
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)

    db = tmp_path / 'demo-threats.db'
    collector = collector_app(db)
    api = api_app(db).test_client()
    port = free_port()
    server = make_server('127.0.0.1', port, collector, threaded=False)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = demo.CollectorClient(f'http://127.0.0.1:{port}/intake/events')
        runs = demo.execute_choice(client, 'all', delay=0.0)
        assert len(runs) == 5
        r0, r1, r2, r3, r4 = runs

        # 0: Normal approved change -> PASS across consistency, approval, and delayed curve
        s0 = api.get(f'/api/summary?run_id={r0}').json
        assert s0['findings'][0]['status'] == 'PASS'
        assert s0['changes'][0]['status'] == 'PASS'
        assert any(a['rule_id'] == DELAY_RULE and a['status'] == 'PASS' for a in s0['assurance'])
        assert not any(a['status'] == 'FAIL' for a in s0['assurance'])

        # 1: Threat 1 — Unauthorized change by authorized employee
        s1 = api.get(f'/api/summary?run_id={r1}').json
        assert s1['changes'][0]['status'] == 'FAIL'
        assert s1['changes'][0]['threat']['code'] == 'THREAT-01'
        assert s1['changes'][0]['threat']['severity'] == 'CRITICAL'

        # 2: Threat 2 — Manipulation of approved equipment settings (approval mismatch + delivery tampering)
        s2 = api.get(f'/api/summary?run_id={r2}').json
        assert s2['changes'][0]['status'] == 'FAIL'
        assert s2['changes'][0]['threat']['code'] == 'THREAT-02'
        assert '15 mg/s' in s2['changes'][0]['reason'] and '32 mg/s' in s2['changes'][0]['reason']
        pump_alerts = [a for a in s2['assurance'] if a['rule_id'] == AUTO_PUMP_RULE]
        assert pump_alerts and pump_alerts[0]['status'] == 'FAIL'
        assert pump_alerts[0]['threat']['code'] == 'THREAT-02'

        # 3: Threat 3 — Sensor manipulation (spoofed reading FAIL + 409 identity conflict retained)
        s3 = api.get(f'/api/summary?run_id={r3}').json
        assert s3['findings'][0]['status'] == 'FAIL'
        assert s3['findings'][0]['threat']['code'] == 'THREAT-03'
        assert 'sensor-a' in s3['findings'][0]['reason']
        assert any(e['code'] == 'event_identity_conflict' for e in s3['errors'])

        # 4: Threat 4 — Concealed activity (autonomous concealed-change-v1 FAIL + missing-approval chain)
        s4 = api.get(f'/api/summary?run_id={r4}').json
        concealed = [a for a in s4['assurance'] if a['rule_id'] == CONCEALED_RULE]
        assert concealed and concealed[0]['status'] == 'FAIL'
        assert concealed[0]['threat']['code'] == 'THREAT-04'
        assert '15 mg/s to 26 mg/s' in concealed[0]['reason']
        assert s4['changes'][0]['threat']['code'] == 'THREAT-04'
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=4)
        collector.extensions['close_store']()

