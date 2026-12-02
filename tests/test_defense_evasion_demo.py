"""End-to-end verification of all 4 live plant threat scenarios, defense evasion rules,
FUXA Target Profile alarms, and read-only forensic incident reports."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from werkzeug.serving import make_server

from monitor.api_app import create_app as api_app
from monitor.collector_app import create_app as collector_app
from plant.app import Plant
from plant.config import ServiceSettings
from tests.support import free_port

ROOT = Path(__file__).resolve().parents[1]


def _flush_jsonl_to_collector(jsonl_path: Path, client) -> None:
    for line in jsonl_path.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        res = client.post('/intake/events', data=line.encode('utf-8'), content_type='application/json')
        assert res.status_code in (200, 201, 409), res.json


def test_fuxa_target_profile_has_direct_modbus_and_five_scada_alarms():
    profile = json.loads((ROOT / 'fuxa' / 'doseproof-target-profile.fuxap').read_text(encoding='utf-8'))
    observers = [d for d in profile['devices'].values() if d.get('type') == 'ModbusTCP']
    assert len(observers) == 1
    assert observers[0]['property']['address'] == '127.0.0.1:1502'
    assert len(observers[0]['tags']) == 13
    alarm_names = {a['name'] for a in profile.get('alarms', [])}
    assert alarm_names == {
        'CHLORINE_HIGH_SENSOR_A',
        'CHLORINE_LOW_SENSOR_B',
        'PUMP_STOPPED',
        'FEED_LIMIT_HIGH',
        'SENSOR_A_STALE',
    }
    # Verify all configured FUXA alarms use float ackmode so baseline reset clears them cleanly
    for alarm in profile['alarms']:
        enabled_subs = [
            alarm[level] for level in ('highhigh', 'high', 'low', 'info')
            if alarm.get(level, {}).get('enabled')
        ]
        assert len(enabled_subs) == 1
        assert enabled_subs[0]['ackmode'] == 'float'


def test_all_four_live_plant_scenarios_expose_defense_evasion_and_reports(tmp_path):
    db = tmp_path / 'live-evasion.db'
    collector = collector_app(db)
    api = api_app(db)
    c_port = free_port()
    c_server = make_server('127.0.0.1', c_port, collector, threaded=True)
    c_thread = threading.Thread(target=c_server.serve_forever, daemon=True)
    c_thread.start()

    api_client = api.test_client()
    col_client = collector.test_client()
    settings = ServiceSettings(
        '127.0.0.1', 0, 0, 0, f'http://127.0.0.1:{c_port}/intake/events', tmp_path / 'evidence',
    )
    plant = Plant('run-init', settings=settings)

    try:
        # 0. Clean Baseline
        res0 = plant.run_scenario('BASELINE')
        _flush_jsonl_to_collector(plant.publisher.jsonl_path, col_client)
        s0 = api_client.get(f"/api/summary?run_id={res0['run_id']}").json
        assert s0['soc']['overall_posture'] == 'CLEAR'
        assert s0['soc']['active_threat_count'] == 0
        assert s0['soc']['active_evasion_count'] == 0
        assert s0['soc']['fuxa_vs_doseproof']['fuxa_active_alarms'] == []

        # 1. THREAT-01: Insider bypass (20 mg/s unapproved) + Sensor A silenced
        res1 = plant.run_scenario('THREAT-01')
        _flush_jsonl_to_collector(plant.publisher.jsonl_path, col_client)
        s1 = api_client.get(f"/api/summary?run_id={res1['run_id']}").json
        assert 'THREAT-01' in s1['soc']['active_threat_codes']
        assert any(e['rule_id'] == 'evasion-reporting-blocked-v1' for e in s1['evasions'])
        assert 'EVADED' in s1['soc']['fuxa_vs_doseproof']['scada_posture']
        assert plant.observer.snapshot[4] == 2000  # accepted_feed = 20.00 mg/s on Modbus

        # 2. THREAT-02: Approved 20 mg/s, then covert 50% delivery cut (pump still RUNNING)
        res2 = plant.run_scenario('THREAT-02')
        _flush_jsonl_to_collector(plant.publisher.jsonl_path, col_client)
        s2 = api_client.get(f"/api/summary?run_id={res2['run_id']}").json
        assert 'THREAT-02' in s2['soc']['active_threat_codes']
        assert any(e['rule_id'] == 'evasion-sensors-miss-delivery-v1' for e in s2['evasions'])
        assert plant.observer.snapshot[4] == 2000  # accepted_feed = 20.00
        assert plant.observer.snapshot[5] == 1000  # actual_delivery = 10.00
        assert plant.observer.snapshot[6] == 1     # pump_running = 1 (FUXA PUMP_STOPPED evaded!)

        # 3. THREAT-03: Sensor A spoofed to 5.00 mg/L with quality=good + 409 identity conflict
        res3 = plant.run_scenario('THREAT-03')
        _flush_jsonl_to_collector(plant.publisher.jsonl_path, col_client)
        s3 = api_client.get(f"/api/summary?run_id={res3['run_id']}").json
        assert 'THREAT-03' in s3['soc']['active_threat_codes']
        assert any(e['rule_id'] == 'evasion-trusted-spoof-v1' for e in s3['evasions'])
        assert plant.observer.snapshot[0] == 500   # sensor_a = 5.00 mg/L
        assert plant.observer.snapshot[8] == 0     # sensor_a_quality = 0 (good)
        assert any(a['name'] == 'CHLORINE_HIGH_SENSOR_A' for a in s3['soc']['fuxa_vs_doseproof']['fuxa_active_alarms'])
        assert 'MISLED' in s3['soc']['fuxa_vs_doseproof']['scada_posture']
        assert any(e['code'] == 'event_identity_conflict' for e in s3['errors'])

        # 4. THREAT-04: Silent PLC write 15 -> 24 mg/s with ZERO Operator Desk trail
        res4 = plant.run_scenario('THREAT-04')
        _flush_jsonl_to_collector(plant.publisher.jsonl_path, col_client)
        s4 = api_client.get(f"/api/summary?run_id={res4['run_id']}").json
        assert 'THREAT-04' in s4['soc']['active_threat_codes']
        assert any(e['rule_id'] == 'evasion-audit-silent-v1' for e in s4['evasions'])
        assert s4['soc']['fuxa_vs_doseproof']['fuxa_active_alarms'] == []
        assert 'EVADED' in s4['soc']['fuxa_vs_doseproof']['scada_posture']
        assert plant.observer.snapshot[4] == 2400  # accepted_feed = 24.00 (< 26 FUXA limit)

        # Verify read-only JSON and Markdown forensic incident reports
        rep_json = api_client.get(f"/api/report?run_id={res4['run_id']}&format=json")
        assert rep_json.status_code == 200
        assert rep_json.json['active_threat_count'] >= 1
        assert len(rep_json.json['receipt_integrity_manifest']) >= 1
        assert 'read-only' in rep_json.json['disclaimer'].lower()

        rep_md = api_client.get(f"/api/report?run_id={res4['run_id']}&format=md")
        assert rep_md.status_code == 200
        md_text = rep_md.data.decode('utf-8')
        assert 'THREAT-04' in md_text and 'EVASION-04' in md_text and 'T0872' in md_text

        # Confirm POST to /api/report is still strictly refused (passive boundary)
        assert api_client.post('/api/report').status_code == 405
    finally:
        plant.publisher.close()
        for pub in plant.replay_publishers:
            pub.close()
        c_server.shutdown()
        c_server.server_close()
        c_thread.join(timeout=3)
        collector.extensions['close_store']()
