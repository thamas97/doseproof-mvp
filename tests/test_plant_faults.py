"""Stopped pump and missing Sensor A on the simulated plant."""
import json

import pytest

from plant.app import Plant
from plant.config import ServiceSettings, load_baseline
from plant.desk import DeskError
from plant.desk_users import USERS
from plant.desk_web import create_desk_app
from plant.model import PlantModel


def _plant(tmp_path):
    evidence = tmp_path / 'evidence'
    settings = ServiceSettings('127.0.0.1', 0, 0, 0, 'http://127.0.0.1:9/none', evidence)
    return Plant('run-faults', settings=settings)


def _events(plant):
    raw = plant.publisher.jsonl_path.read_bytes()
    return [json.loads(line) for line in raw.splitlines()]


def test_stopped_pump_keeps_accepted_feed_and_delays_the_water_response():
    model = PlantModel(load_baseline())
    model.set_accepted_feed(20)
    for _ in range(64):
        model.step()
    assert model.residual_mg_l == pytest.approx(1.5, abs=0.000001)
    before = model.residual_mg_l
    model.set_pump_running(False)
    stopped = model.step()
    assert stopped.accepted_feed_mg_s == 20
    assert stopped.actual_delivery_mg_s == 0
    assert stopped.modeled_residual_mg_l != before
    for _ in range(3):
        model.step()
    still_delayed = model.residual_mg_l
    for _ in range(12):
        model.step()
    assert model.actual_delivery_mg_s() == 0
    assert model.residual_mg_l < still_delayed


def test_suppressing_sensor_a_publishes_nothing_and_reset_restores_sampling(tmp_path):
    plant = _plant(tmp_path)
    try:
        plant.tick()
        first = _events(plant)
        assert sum(event['event_type'] == 'sensor_observation' and event['source_id'] == 'sensor-a' for event in first) == 1
        with pytest.raises(DeskError):
            plant._control_run(USERS['emmanuel'], 'stop_pump', plant.run_id)
        plant._control_run(USERS['tranos'], 'suppress_sensor_a', plant.run_id)
        plant._control_run(USERS['tranos'], 'stop_pump', plant.run_id)
        held = plant.sensor_a.last_sample.value_mg_l
        plant.tick()
        plant.tick()
        later = _events(plant)
        new_a = [event for event in later[len(first):] if event['source_id'] == 'sensor-a']
        new_b = [event for event in later[len(first):] if event['source_id'] == 'sensor-b']
        assert new_a == []
        assert len(new_b) == 2
        assert all(event['payload']['value'] != 0 or held == 0 for event in new_b)
        assert plant.sensor_a.last_sample.value_mg_l == held
        assert plant.observer.snapshot[8] == 3
        assert plant.observer.snapshot[10] == 2
        assert plant.model.accepted_feed_mg_s == 15
        assert plant.model.actual_delivery_mg_s() == 0
        labels = [event for event in later if event['event_type'] == 'lab_action']
        assert [event['payload']['action'] for event in labels] == ['suppress_sensor_a', 'stop_pump']
        assert all(event['payload']['approved'] is False for event in labels)
        assert not any(event['event_type'] == 'dose_approval' for event in later)
        old_run = plant.run_id
        old_bytes = plant.publisher.jsonl_path.read_bytes()
        plant._control_run(USERS['tranos'], 'reset', old_run)
        assert plant.run_id != old_run
        assert plant.model.pump_running is True
        assert plant.sensor_a.suppressed is False
        assert (plant.settings.evidence_dir / old_run / 'plant-source-records.jsonl').read_bytes() == old_bytes
        plant.tick()
        assert any(event['source_id'] == 'sensor-a' for event in _events(plant))
    finally:
        plant.publisher.close()
        for publisher in plant.replay_publishers:
            publisher.close()


def test_operator_desk_shows_scenario_controls(tmp_path):
    plant = _plant(tmp_path)
    try:
        app = create_desk_app(
            plant.desk, plant.model.state, control=plant._control_run,
            run_state=lambda: (plant.run_id, plant.paused),
            scenario_state=plant._scenario_state,
        )
        client = app.test_client()
        with client.session_transaction() as session:
            session.update(user_id='tranos', csrf='test-token')
        page = client.get('/')
        assert b'Suppress Sensor A' in page.data
        assert b'Stop pump' in page.data
        response = client.post(
            '/simulation/control',
            data={'csrf': 'test-token', 'action': 'stop_pump', 'run_id': plant.run_id},
            follow_redirects=True,
        )
        assert response.status_code == 200
        assert plant.model.pump_running is False
        assert b'Accepted feed is unchanged' in response.data
    finally:
        plant.publisher.close()
        for publisher in plant.replay_publishers:
            publisher.close()
