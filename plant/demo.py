"""Classroom threat demonstrations. They change only the simulated plant.

The worker thread performs Modbus writes. Those writes must not run on the
plant's asyncio loop, or the controller can never answer.
"""
from __future__ import annotations

import logging
import threading
import time

from plant.desk import DeskError
from plant.desk_users import USERS

log = logging.getLogger('plant.demo')

DEMO_ACTIONS = {
    'demo_unauthorized': 'unauthorized',
    'demo_delivery': 'delivery',
    'demo_spoof': 'spoof',
    'demo_conceal': 'conceal',
    'demo_reset': 'reset',
    'demo_control': 'control',
}
THREAT_NAME = {
    'unauthorized': 'THREAT-01',
    'delivery': 'THREAT-02',
    'spoof': 'THREAT-03',
    'conceal': 'THREAT-04',
    'control': 'CONTROL',
}


def start_demo(plant, user, action: str) -> str:
    mode = DEMO_ACTIONS[action]
    if plant._demo_thread is not None and plant._demo_thread.is_alive():
        raise DeskError('A demonstration is already running. Wait for it to finish.')
    if mode != 'reset' and plant.active_threat:
        raise DeskError(f'{plant.active_threat} is active. Reset to baseline before another trigger.')
    if mode != 'reset':
        plant.active_threat = THREAT_NAME[mode]
        plant.triggered_at_utc = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    plant.demo_message = f'Starting {mode}.'
    plant._demo_thread = threading.Thread(
        target=_worker, args=(plant, user, mode), name='threat-demo', daemon=True)
    plant._demo_thread.start()
    return {
        'unauthorized': 'THREAT-01 started. The unapproved 20 mg/s command should fail its own check.',
        'delivery': 'THREAT-02 started. Delivery will be half the accepted feed on the next tick.',
        'spoof': 'THREAT-03 started. Sensor A will report 5.00 mg/L.',
        'conceal': 'THREAT-04 started. Accepted feed will move to 30 mg/s with no command.',
        'reset': 'Resetting to a new baseline run. The previous run stays in the list.',
        'control': 'Approved control case started on a fresh run. It stays quiet until step 8.',
    }[mode]


def _worker(plant, user, mode: str) -> None:
    try:
        if mode == 'reset':
            _on_loop(plant, lambda: _reset_baseline(plant))
            plant.demo_message = f'Baseline is running on {plant.run_id}.'
        elif mode == 'control':
            _on_loop(plant, lambda: _reset_baseline(plant, resume=False))
            _approved(plant)
            _on_loop(plant, lambda: _resume(plant))
            plant.active_threat = None
            plant.demo_message = f'Approved control is running on {plant.run_id}.'
        elif mode == 'unauthorized':
            _unauthorized(plant, user)
            _on_loop(plant, lambda: _silence_sensor_a(plant))
            _on_loop(plant, lambda: _resume(plant))
            plant.demo_message = 'THREAT-01 command sent. Sensor A reporting is suppressed.'
        else:
            _on_loop(plant, lambda: _ACTIONS[mode](plant, user))
            _on_loop(plant, lambda: _resume(plant))
            plant.demo_message = f'{THREAT_NAME[mode]} is armed.'
    except Exception as exc:
        log.exception('Threat demonstration failed')
        plant.active_threat = None
        plant.demo_message = f'Demonstration failed: {exc}'


def _reset_baseline(plant, resume=True) -> None:
    plant._reset_run()
    plant.active_threat = None
    plant.triggered_at_utc = None
    plant.paused = not resume


def _on_loop(plant, fn):
    loop = plant._loop
    if loop is None or not loop.is_running():
        return fn()
    done = threading.Event()
    box = {}

    def wrapper():
        try:
            box['value'] = fn()
        except Exception as exc:
            box['error'] = exc
        finally:
            done.set()

    loop.call_soon_threadsafe(wrapper)
    if not done.wait(timeout=10):
        raise TimeoutError('The plant loop did not accept the demonstration step.')
    if 'error' in box:
        raise box['error']
    return box.get('value')


def _resume(plant) -> None:
    plant.paused = False


def _unauthorized(plant, user) -> None:
    plant.desk.execute_unapproved_demo(
        user, 20, 'THREAT-01 classroom demo: command without a separate approval.')


def _arm_delivery(plant, user) -> None:
    plant.model.delivery_factor = 0.5
    plant._record_scenario(
        user, 'delivery_factor_half', 'dosing-pump-1',
        'THREAT-02 classroom demo: actual delivery is half the accepted feed. The pump state is unchanged.')


def _arm_spoof(plant, user) -> None:
    plant.sensor_a.spoof_mg_l = 5.0
    plant._record_scenario(
        user, 'spoof_sensor_a', 'contact-tank',
        'THREAT-03 classroom demo: Sensor A reports 5.00 mg/L instead of the modeled water.')


def _arm_conceal(plant, user) -> None:
    """Move the feed with no desk event so the audit channel is actually silent."""
    del user
    plant.model.delivery_factor = 1.0
    plant.model.set_accepted_feed(30.0)
    plant.model.set_requested_feed(30.0)


def _silence_sensor_a(plant) -> None:
    plant.sensor_a.suppressed = True


def _approved(plant) -> None:
    request = plant.desk.create_request(USERS['emmanuel'], 20)
    plant.desk.approve(USERS['thabani'], request.request_id)
    plant.desk.execute(USERS['tranos'], request.request_id)


_ACTIONS = {
    'delivery': _arm_delivery,
    'spoof': _arm_spoof,
    'conceal': _arm_conceal,
}
