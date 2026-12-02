"""Interactive live threat-scenario runner for DoseProof MVP demonstrations.

Streams genuine contract-v0.1 envelopes built from the local PlantModel and
SensorAdapters to the running Collector (127.0.0.1:5001) so the Evidence
Dashboard (127.0.0.1:5002) demonstrates all 4 cyber threat scenarios live:

  0 - Normal 2-person approved change (control baseline, PASS)
  1 - Threat 1: Unauthorized change by an authorized employee
  2 - Threat 2: Manipulation of approved equipment settings
  3 - Threat 3: Sensor manipulation (spoofed reading + overwrite conflict)
  4 - Threat 4: Concealed activity (missing audit trail)

Educational simulation only. Never modifies SQLite directly and never writes to
a real plant.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from plant.config import load_baseline
from plant.events import EventFactory, plant_feedback, sensor_observation
from plant.model import PlantModel
from plant.sensors import SensorAdapter


def default_collector_url() -> str:
    port = os.environ.get('MVP_COLLECTOR_PORT', '5001')
    return f'http://127.0.0.1:{port}/intake/events'


def _iso_future(minutes: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _tag() -> str:
    return datetime.now(timezone.utc).strftime('%H%M%S')


class CollectorClient:
    def __init__(self, url: str) -> None:
        self.url = url
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def post(self, event: dict) -> tuple[int, dict]:
        data = json.dumps(event, separators=(',', ':'), allow_nan=False).encode('utf-8')
        req = urllib.request.Request(
            self.url,
            data=data,
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        try:
            with self._opener.open(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode('utf-8'))
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, json.loads(exc.read().decode('utf-8'))


def _step_and_send(client: CollectorClient, factory: EventFactory, model: PlantModel,
                   sa: SensorAdapter, sb: SensorAdapter, *,
                   delay: float, spoof_a_delta: float = 0.0,
                   override_delivery: float | None = None,
                   override_accepted: float | None = None) -> tuple[dict, dict, dict]:
    state = model.step()
    fb = plant_feedback(factory, state)
    if override_delivery is not None:
        fb['payload']['actual_delivery_mg_s'] = override_delivery
    if override_accepted is not None:
        fb['payload']['accepted_feed_mg_s'] = override_accepted
    obs_a = sensor_observation(factory, sa.sample(state.modeled_residual_mg_l, state.sim_step))
    if spoof_a_delta:
        obs_a['payload']['value'] = round(obs_a['payload']['value'] + spoof_a_delta, 4)
    obs_b = sensor_observation(factory, sb.sample(state.modeled_residual_mg_l, state.sim_step))
    for ev in (fb, obs_a, obs_b):
        status, reply = client.post(ev)
        if status not in (200, 201):
            raise RuntimeError(f'Collector rejected {ev["event_type"]} ({status}): {reply}')
    if delay > 0:
        time.sleep(delay)
    return fb, obs_a, obs_b


def run_normal_approved(client: CollectorClient, *, delay: float = 0.15) -> str:
    run_id = f'demo-0-normal-approved-{_tag()}'
    b = load_baseline()
    model, sa, sb = PlantModel(b), SensorAdapter(b.sensor_a), SensorAdapter(b.sensor_b)
    f = EventFactory(run_id)
    for _ in range(4):
        _step_and_send(client, f, model, sa, sb, delay=delay)
    change_id = 'chg-demo-approved-20'
    for src, kind, payload in (
        ('operator-desk', 'dose_request', {
            'request_id': 'req-demo-01', 'actor_id': 'emmanuel', 'equipment_id': 'dosing-pump-1',
            'chemical': 'sodium-hypochlorite', 'target': 'chlorine_feed_rate', 'requested_feed_mg_s': 20.0,
        }),
        ('operator-desk', 'dose_approval', {
            'approval_id': 'apr-demo-01', 'request_id': 'req-demo-01', 'approver_id': 'thabani',
            'equipment_id': 'dosing-pump-1', 'chemical': 'sodium-hypochlorite', 'target': 'chlorine_feed_rate',
            'approved_feed_mg_s': 20.0, 'expires_at_utc': _iso_future(10),
        }),
        ('operator-desk', 'command', {
            'command_id': 'cmd-demo-01', 'request_id': 'req-demo-01', 'approval_id': 'apr-demo-01',
            'actor_id': 'tranos', 'equipment_id': 'dosing-pump-1', 'requested_feed_mg_s': 20.0,
        }),
        ('controller', 'acknowledgement', {
            'command_id': 'cmd-demo-01', 'accepted': True, 'accepted_feed_mg_s': 20.0,
            'reason': 'Approved 20 mg/s change accepted by controller.',
        }),
    ):
        status, reply = client.post(f.make(src, kind, model.sim_step, payload, change_id=change_id))
        assert status in (200, 201), reply
    model.set_requested_feed(20.0)
    model.set_accepted_feed(20.0)
    for _ in range(10):
        _step_and_send(client, f, model, sa, sb, delay=delay)
    return run_id


def run_threat_1_unauthorized(client: CollectorClient, *, delay: float = 0.15) -> str:
    """Threat 1: Authorized employee bypasses approval process to alter chlorine dosing."""
    run_id = f'demo-1-unauthorized-employee-{_tag()}'
    b = load_baseline()
    model, sa, sb = PlantModel(b), SensorAdapter(b.sensor_a), SensorAdapter(b.sensor_b)
    f = EventFactory(run_id)
    for _ in range(4):
        _step_and_send(client, f, model, sa, sb, delay=delay)
    change_id = 'chg-threat1-unapproved-28'
    for src, kind, payload in (
        ('operator-desk', 'lab_action', {
            'actor_id': 'tranos', 'equipment_id': 'dosing-pump-1', 'action': 'lab_unapproved_change',
            'approved': False, 'command_id': 'cmd-threat1-01', 'requested_feed_mg_s': 28.0,
            'reason': 'Demo Threat 1: authorized employee bypassed supervisor approval',
        }),
        ('operator-desk', 'command', {
            'command_id': 'cmd-threat1-01', 'request_id': None, 'approval_id': None,
            'actor_id': 'tranos', 'equipment_id': 'dosing-pump-1', 'requested_feed_mg_s': 28.0,
            'lab_unapproved': True,
        }),
        ('controller', 'acknowledgement', {
            'command_id': 'cmd-threat1-01', 'accepted': True, 'accepted_feed_mg_s': 28.0,
            'reason': 'Controller accepted unapproved setting from authorized employee.',
        }),
    ):
        status, reply = client.post(f.make(src, kind, model.sim_step, payload, change_id=change_id))
        assert status in (200, 201), reply
    model.set_requested_feed(28.0)
    model.set_accepted_feed(28.0)
    for _ in range(8):
        _step_and_send(client, f, model, sa, sb, delay=delay)
    return run_id


def run_threat_2_manipulated_setting(client: CollectorClient, *, delay: float = 0.15) -> str:
    """Threat 2: Supervisor approves 15 mg/s, then setting/delivery is tampered to 32 mg/s."""
    run_id = f'demo-2-manipulated-setting-{_tag()}'
    b = load_baseline()
    model, sa, sb = PlantModel(b), SensorAdapter(b.sensor_a), SensorAdapter(b.sensor_b)
    f = EventFactory(run_id)
    for _ in range(4):
        _step_and_send(client, f, model, sa, sb, delay=delay)
    change_id = 'chg-threat2-tampered-32'
    for src, kind, payload in (
        ('operator-desk', 'dose_request', {
            'request_id': 'req-threat2-01', 'actor_id': 'emmanuel', 'equipment_id': 'dosing-pump-1',
            'chemical': 'sodium-hypochlorite', 'target': 'chlorine_feed_rate', 'requested_feed_mg_s': 15.0,
        }),
        ('operator-desk', 'dose_approval', {
            'approval_id': 'apr-threat2-01', 'request_id': 'req-threat2-01', 'approver_id': 'thabani',
            'equipment_id': 'dosing-pump-1', 'chemical': 'sodium-hypochlorite', 'target': 'chlorine_feed_rate',
            'approved_feed_mg_s': 15.0, 'expires_at_utc': _iso_future(10),
        }),
        ('operator-desk', 'command', {
            'command_id': 'cmd-threat2-01', 'request_id': 'req-threat2-01', 'approval_id': 'apr-threat2-01',
            'actor_id': 'tranos', 'equipment_id': 'dosing-pump-1', 'requested_feed_mg_s': 32.0,
        }),
        ('controller', 'acknowledgement', {
            'command_id': 'cmd-threat2-01', 'accepted': True, 'accepted_feed_mg_s': 32.0,
            'reason': 'Controller applied tampered 32 mg/s feed instead of approved 15 mg/s.',
        }),
    ):
        status, reply = client.post(f.make(src, kind, model.sim_step, payload, change_id=change_id))
        assert status in (200, 201), reply
    model.set_requested_feed(32.0)
    model.set_accepted_feed(32.0)
    for _ in range(6):
        # Also show physical equipment delivery disagreeing with controller-reported 15 mg/s setting
        _step_and_send(client, f, model, sa, sb, delay=delay, override_accepted=15.0, override_delivery=32.0)
    return run_id


def run_threat_3_sensor_manipulation(client: CollectorClient, *, delay: float = 0.15) -> str:
    """Threat 3: Sensor A is spoofed (+0.45 mg/L) and a conflicting overwrite (409) is attempted."""
    run_id = f'demo-3-sensor-manipulation-{_tag()}'
    b = load_baseline()
    model, sa, sb = PlantModel(b), SensorAdapter(b.sensor_a), SensorAdapter(b.sensor_b)
    f = EventFactory(run_id)
    for _ in range(4):
        _step_and_send(client, f, model, sa, sb, delay=delay)
    for idx in range(6):
        _fb, obs_a, _obs_b = _step_and_send(client, f, model, sa, sb, delay=delay, spoof_a_delta=0.45)
        if idx == 0:
            # Attempt to cover tracks by overwriting step 5's Sensor A record with a normal value -> 409 conflict retained
            tampered = deepcopy(obs_a)
            tampered['payload']['value'] = 1.001
            status, _reply = client.post(tampered)
            assert status == 409, f'Expected 409 conflict on tampered overwrite, got {status}'
    return run_id


def run_threat_4_concealed_activity(client: CollectorClient, *, delay: float = 0.15) -> str:
    """Threat 4: Dosing setting changes with missing/concealed authorization audit trail."""
    run_id = f'demo-4-concealed-activity-{_tag()}'
    b = load_baseline()
    model, sa, sb = PlantModel(b), SensorAdapter(b.sensor_a), SensorAdapter(b.sensor_b)
    f = EventFactory(run_id)
    for _ in range(4):
        _step_and_send(client, f, model, sa, sb, delay=delay)
    # 4A: Fully concealed equipment change (15 -> 26 mg/s) with ZERO approval/command/ack records
    model.set_requested_feed(26.0)
    model.set_accepted_feed(26.0)
    for _ in range(3):
        _step_and_send(client, f, model, sa, sb, delay=delay)
    # 4B: Also emit a command + acknowledgement whose supervisor approval record is missing
    change_id = 'chg-threat4-missing-approval'
    for src, kind, payload in (
        ('operator-desk', 'command', {
            'command_id': 'cmd-threat4-01', 'request_id': 'req-missing-audit', 'approval_id': 'apr-missing-audit',
            'actor_id': 'tranos', 'equipment_id': 'dosing-pump-1', 'requested_feed_mg_s': 26.0,
        }),
        ('controller', 'acknowledgement', {
            'command_id': 'cmd-threat4-01', 'accepted': True, 'accepted_feed_mg_s': 26.0,
            'reason': 'Controller acknowledged change, but authorization record is absent.',
        }),
    ):
        status, reply = client.post(f.make(src, kind, model.sim_step, payload, change_id=change_id))
        assert status in (200, 201), reply
    for _ in range(4):
        _step_and_send(client, f, model, sa, sb, delay=delay)
    return run_id


SCENARIOS = {
    '0': ('Normal Approved Baseline (Control Comparison — PASS)', run_normal_approved),
    '1': ('Threat 1 — Unauthorized Change by Authorized Employee', run_threat_1_unauthorized),
    '2': ('Threat 2 — Manipulation of Approved Equipment Settings', run_threat_2_manipulated_setting),
    '3': ('Threat 3 — Sensor Manipulation (Spoofing + Overwrite Conflict)', run_threat_3_sensor_manipulation),
    '4': ('Threat 4 — Concealed Activity (Missing Audit Trail)', run_threat_4_concealed_activity),
}


def execute_choice(client: CollectorClient, choice: str, delay: float) -> list[str]:
    if choice.lower() == 'all' or choice.lower() == 'a':
        runs = []
        for key in ('0', '1', '2', '3', '4'):
            title, fn = SCENARIOS[key]
            print(f'\n>>> Running [{key}] {title} ...', flush=True)
            rid = fn(client, delay=delay)
            print(f'    Captured run: {rid}', flush=True)
            runs.append(rid)
        return runs
    if choice not in SCENARIOS:
        raise ValueError(f'Unknown scenario: {choice}')
    title, fn = SCENARIOS[choice]
    print(f'\n>>> Running [{choice}] {title} ...', flush=True)
    rid = fn(client, delay=delay)
    print(f'    Captured run: {rid}', flush=True)
    print('    Open/refresh the Evidence Dashboard (http://127.0.0.1:5002) — this run is now selected automatically!', flush=True)
    return [rid]


LIVE_MAP = {
    '0': 'BASELINE',
    '1': 'THREAT-01',
    '2': 'THREAT-02',
    '3': 'THREAT-03',
    '4': 'THREAT-04',
}


def execute_live_choice(plant_url: str, choice: str) -> list[dict]:
    base = plant_url.rstrip('/')
    keys = ('0', '1', '2', '3', '4') if choice.lower() in ('all', 'a') else (choice,)
    results = []
    for k in keys:
        if k not in LIVE_MAP:
            raise ValueError(f'Unknown scenario: {choice}')
        code = LIVE_MAP[k]
        body = json.dumps({'scenario': code}).encode('utf-8')
        req = urllib.request.Request(
            f'{base}/api/scenarios/run',
            data=body,
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        with urllib.request.urlopen(req, timeout=15.0) as resp:
            reply = json.loads(resp.read().decode('utf-8'))
        print(f'\n>>> LIVE [{k}] {code} -> run {reply.get("run_id")}: {reply.get("message")}', flush=True)
        results.append(reply)
    return results


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Trigger live DoseProof cyber threat demo scenarios.')
    parser.add_argument('--live', action='store_true', help='Trigger scenarios directly against the live Plant (:5000) so both FUXA (:1881) and DoseProof (:5002) react.')
    parser.add_argument('--plant-url', default='http://127.0.0.1:5000', help='Operator Desk base URL for --live mode (default http://127.0.0.1:5000)')
    parser.add_argument('--collector-url', default=default_collector_url(), help='Collector intake URL for standalone mode (default 127.0.0.1:5001/intake/events)')
    parser.add_argument('--scenario', choices=('0', '1', '2', '3', '4', 'all'), help='Run one scenario non-interactively and exit')
    parser.add_argument('--fast', action='store_true', help='Send events without inter-step demo delay')
    args = parser.parse_args(argv)

    client = CollectorClient(args.collector_url)
    delay = 0.0 if args.fast else 0.15

    if args.scenario:
        if args.live:
            execute_live_choice(args.plant_url, args.scenario)
        else:
            execute_choice(client, args.scenario, delay)
        return 0

    print('========================================================================')
    if args.live:
        print(' DoseProof LIVE Plant Threat Runner (Plant :5000 -> FUXA :1881 + SOC :5002)')
        print(f' Target Plant: {args.plant_url}')
    else:
        print(' DoseProof Standalone Collector Threat Runner (Collector -> SQLite -> SOC)')
        print(f' Target Collector: {args.collector_url}')
    print('========================================================================')
    while True:
        print('\nChoose a live scenario:')
        for key, (title, _fn) in SCENARIOS.items():
            print(f'  [{key}] {title}')
        print('  [A] Run ALL scenarios (0 -> 1 -> 2 -> 3 -> 4)')
        print('  [Q] Quit')
        choice = input('\nEnter choice (0/1/2/3/4/A/Q): ').strip().lower()
        if choice == 'q':
            return 0
        try:
            if args.live:
                execute_live_choice(args.plant_url, choice)
            else:
                execute_choice(client, choice, delay)
        except (ValueError, RuntimeError, urllib.error.URLError, OSError) as exc:
            print(f'ERROR: {exc}', file=sys.stderr)
            hint = 'python scripts/start_demo.py' if args.live else 'python scripts/start_mvp.py collector'
            print(f'Check that the target service is running ({hint}).', file=sys.stderr)


if __name__ == '__main__':
    raise SystemExit(main())
