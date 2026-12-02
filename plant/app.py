"""DoseProof plant entrypoint (Layer 1). Educational simulation only.

One process runs the operator side of the simulation:
  * teaching model + Sensor A/B adapters, one tick per second
  * read-only observer for FUXA/DoseProof        127.0.0.1:1502
  * private controller (operator desk only)        127.0.0.1:1503
  * named operator desk (request/approve/execute)  http://127.0.0.1:5000
Source copies go to evidence/<run_id>/plant-source-records.jsonl and the collector.

Start:  .\\.venv\\Scripts\\python.exe plant\\app.py   (or scripts\\start-mvp.ps1 -Service plant)
Stop:   Ctrl+C
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pymodbus.client import ModbusTcpClient
from werkzeug.serving import make_server

from plant.config import load_baseline, load_service_settings
from plant.controller import CommandRegistry, ControllerServer, PendingCommand
from plant.desk import Desk, DeskError
from plant.desk_web import create_desk_app
from plant.events import EventFactory, Publisher, plant_feedback, sensor_observation, source_heartbeat
from plant.model import PlantModel
from plant.observer import ObserverServer, build_snapshot
from plant.sensors import SensorAdapter

log = logging.getLogger("plant")


def new_run_id() -> str:
    return datetime.now(timezone.utc).strftime("run-%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:6]


class Plant:
    def __init__(self, run_id: str | None = None, settings=None) -> None:
        self.baseline = load_baseline()
        self.settings = settings or load_service_settings()
        self.run_id = run_id or new_run_id()
        self.model = PlantModel(self.baseline)
        self.sensor_a = SensorAdapter(self.baseline.sensor_a)
        self.sensor_b = SensorAdapter(self.baseline.sensor_b)
        self.ack_counter = 0
        self.paused = False
        self.sensor_a_suppressed = False
        self.active_threat: str | None = None
        self.triggered_at_utc: str | None = None
        self.scenario_note: str = ""
        self._tick_lock = threading.RLock()
        run_dir = self.settings.evidence_dir / self.run_id
        self.events = EventFactory(self.run_id)
        self.publisher = Publisher(self.settings.collector_url, run_dir / "plant-source-records.jsonl")
        # Resume only older run outboxes with unsent records; their threads exit once caught up.
        self.replay_publishers = [
            Publisher(self.settings.collector_url, path, stop_when_caught_up=True)
            for path in self.settings.evidence_dir.glob('*/plant-source-records.jsonl')
            if path.parent != run_dir and Publisher.has_pending_records(path)
        ]
        self.observer = ObserverServer(self.settings.bind_host, self.settings.observer_port)
        self.registry = CommandRegistry()
        self.controller = ControllerServer(
            self.settings.bind_host, self.settings.controller_port, self.registry, self._controller_accept)
        lab_mode = self.settings.bind_host == '127.0.0.1' and os.environ.get('MVP_LAB_MODE') == '1'
        self.desk = Desk(self._desk_emit, self._send_command, run_dir / "desk-audit.jsonl", lab_mode=lab_mode)

    # --- plant tick ------------------------------------------------------------------------
    def tick_unlocked(self) -> list[int]:
        state = self.model.step()
        a = None if self.sensor_a_suppressed else self.sensor_a.sample(state.modeled_residual_mg_l, state.sim_step)
        b = self.sensor_b.sample(state.modeled_residual_mg_l, state.sim_step)
        snapshot = build_snapshot(
            state, self.sensor_a.last_sample, b,
            self.sensor_a.quality(state.sim_step), self.sensor_b.quality(state.sim_step),
            self.sensor_a.age_steps(state.sim_step), self.sensor_b.age_steps(state.sim_step),
            self.ack_counter,
        )
        self.observer.update(snapshot)
        self.publisher.publish(plant_feedback(self.events, state))
        if a is not None:
            self.publisher.publish(sensor_observation(self.events, a))
        self.publisher.publish(sensor_observation(self.events, b))
        log.info(
            "step %d  flow %.2f L/s  accepted %.2f mg/s  delivery %.2f mg/s  residual %.4f  A %s  B %.3f",
            state.sim_step, state.flow_l_s, state.accepted_feed_mg_s, state.actual_delivery_mg_s,
            state.modeled_residual_mg_l,
            f'{a.value_mg_l:.3f}' if a else
            f'missing (age {self.sensor_a.age_steps(state.sim_step)}, {self.sensor_a.quality(state.sim_step)})',
            b.value_mg_l,
        )
        return snapshot

    def tick(self) -> list[int]:
        with self._tick_lock:
            return self.tick_unlocked()

    def reset_run_unlocked(self, *, start_paused: bool = True) -> str:
        run_id = new_run_id()
        run_dir = self.settings.evidence_dir / run_id
        publisher = Publisher(self.settings.collector_url, run_dir / 'plant-source-records.jsonl')
        self.publisher.stop_when_caught_up = True
        self.replay_publishers.append(self.publisher)
        self.run_id, self.events, self.publisher = run_id, EventFactory(run_id), publisher
        self.model.reset()
        self.sensor_a.reset()
        self.sensor_b.reset()
        self.sensor_a_suppressed = False
        self.active_threat = None
        self.triggered_at_utc = None
        self.scenario_note = ""
        self.ack_counter = 0
        self.observer.clear()
        self.desk.reset_for_run(run_dir / 'desk-audit.jsonl')
        self.paused = start_paused
        return run_id

    def run_scenario(self, scenario_id: str, actor_id: str = "tranos") -> dict:
        from plant.scenarios import execute_live_scenario
        return execute_live_scenario(
            self,
            scenario_id,
            actor_id=actor_id,
            use_controller=(self.controller.server is not None),
        )

    def scenario_status(self) -> dict:
        from plant.scenarios import SCENARIO_CATALOG, _status_payload
        payload = _status_payload(self, self.active_threat or "BASELINE", self.scenario_note or "Plant running normally.")
        payload["catalog"] = SCENARIO_CATALOG
        return payload

    # --- operator side ---------------------------------------------------------------------
    def _desk_emit(self, event_type: str, payload: dict, change_id: str) -> dict:
        event = self.events.make("operator-desk", event_type, self.model.sim_step, payload, change_id=change_id)
        self.publisher.publish(event)
        return event

    def _send_command(self, command_id: str, change_id: str, feed_mg_s: float,
                      expires_at: datetime) -> None:
        """Desk -> private controller over Modbus (FC16: [sequence, feed x100])."""
        client = ModbusTcpClient(self.settings.bind_host, port=self.settings.controller_port, timeout=3)
        cmd = self.registry.register(command_id, change_id, feed_mg_s, expires_at)
        try:
            if not client.connect():
                raise ConnectionError("private controller not reachable")
            result = client.write_registers(0, [cmd.seq, round(feed_mg_s * 100)], device_id=1)
            if result.isError():
                raise RuntimeError(f"controller refused: {result}")
        finally:
            self.registry.revoke(cmd)
            client.close()

    def _controller_accept(self, cmd: PendingCommand) -> None:
        """Runs in the plant loop when the controller accepts an authorised write."""
        self.model.set_requested_feed(cmd.requested_feed_mg_s)
        self.model.set_accepted_feed(cmd.requested_feed_mg_s)
        self.ack_counter += 1
        ack = {
            "command_id": cmd.command_id,
            "accepted": True,
            "accepted_feed_mg_s": cmd.requested_feed_mg_s,
            "reason": "Setting accepted by controller. Delivery and water response are reported separately.",
        }
        event = self.events.make("controller", "acknowledgement", self.model.sim_step, ack, change_id=cmd.change_id)
        self.publisher.publish(event)
        self.desk.record_acknowledgement(cmd.command_id, ack)
        log.info("controller accepted %s: accepted feed now %.2f mg/s", cmd.command_id, cmd.requested_feed_mg_s)

    def _control_run(self, user, action, expected_run):
        """Called on the plant loop, between ticks and controller writes."""
        with self._tick_lock, self.desk._lock:
            if user.role != 'operator':
                self.desk._refuse(user, action, 'Only the operator can control the simulation run.')
            if expected_run != self.run_id:
                self.desk._refuse(user, action, 'The run changed. Reload the desk and try again.')
            if action == 'reset':
                if self.desk._in_flight:
                    self.desk._refuse(user, action, 'Wait for the current command to finish before resetting.')
                self.reset_run_unlocked(start_paused=True)
            elif action in ('pause', 'resume'):
                self.paused = action == 'pause'
                self.publisher.publish(source_heartbeat(
                    self.events, 'plant-model', self.model.sim_step,
                    'paused' if self.paused else 'running',
                    f'Operator {user.user_id} selected {action}',
                ))
            elif action in ('stop-pump', 'suppress-a'):
                if not self.desk.lab_mode:
                    self.desk._refuse(user, action, 'Enable local lab mode before applying a demo fault.')
                if (action == 'stop-pump' and not self.model.pump_running or
                        action == 'suppress-a' and self.sensor_a_suppressed):
                    self.desk._refuse(user, action, 'This fault is already active. Reset to clear it.')
                self._desk_emit('lab_action', {
                    'actor_id': user.user_id, 'action': action,
                    'equipment_id': 'dosing-pump-1' if action == 'stop-pump' else 'contact-tank',
                    'reason': 'Labelled demo fault. Reset clears it.',
                }, 'chg-' + uuid.uuid4().hex[:12])
                if action == 'stop-pump':
                    self.model.set_pump_running(False)
                else:
                    self.sensor_a_suppressed = True
            else:
                self.desk._refuse(user, action, 'Unknown simulation control.')
            state = 'paused' if self.paused else 'running'
            self.desk._audit(user, action, 'recorded', f'{self.run_id} is {state}')
            if action in ('stop-pump', 'suppress-a'):
                return f'Lab fault {action} recorded for {self.run_id}. Reset clears it.'
            return f'{self.run_id} is {state}.'

    # --- run -------------------------------------------------------------------------------
    def start_desk(self):
        loop = asyncio.get_running_loop()

        async def control_on_loop(user, action, expected_run):
            return self._control_run(user, action, expected_run)

        def control(user, action, expected_run):
            future = asyncio.run_coroutine_threadsafe(control_on_loop(user, action, expected_run), loop)
            try:
                return future.result(timeout=5)
            except TimeoutError as exc:
                future.cancel()
                raise DeskError('Simulation control outcome could not be confirmed. Reload the desk.') from exc

        app = create_desk_app(
            self.desk,
            self.model.state,
            control=control,
            run_state=lambda: (self.run_id, self.paused),
            run_scenario=self.run_scenario,
            scenario_status=self.scenario_status,
        )
        server = make_server(self.settings.bind_host, self.settings.desk_port, app, threaded=True)
        threading.Thread(target=server.serve_forever, name="operator-desk", daemon=True).start()
        log.info("Operator desk on http://%s:%d", self.settings.bind_host, self.settings.desk_port)
        return server

    async def run(self) -> None:
        async def loop() -> None:
            while True:
                try:
                    if not self.paused:
                        self.tick()
                except Exception:  # keep the plant alive; record the error
                    log.exception("tick failed")
                await asyncio.sleep(self.baseline.tick_seconds)

        log.info("Plant run %s starting (records: %s)", self.run_id, self.publisher.jsonl_path)
        desk_server = self.start_desk()
        try:
            await asyncio.gather(self.observer.serve(), self.controller.serve(), loop())
        finally:
            desk_server.shutdown(); desk_server.server_close()
            self.publisher.close()
            for publisher in self.replay_publishers:
                publisher.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    try:
        asyncio.run(Plant().run())
    except KeyboardInterrupt:
        log.info("Plant stopped")


if __name__ == "__main__":
    main()
