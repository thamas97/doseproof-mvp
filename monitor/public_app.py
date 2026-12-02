"""One public HTTP entrypoint for the classroom demo.

The process still keeps the collector, the Modbus observer and the private
controller on 127.0.0.1. Only this front door binds the platform port.
DoseProof's evidence API stays read-only. The operator desk is a separate
mounted application and is the only place simulation controls are offered.

Free hosts that sleep wipe the local SQLite file. That is expected.
"""
from __future__ import annotations

import logging
import os
import signal
import socket
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from werkzeug.middleware.dispatcher import DispatcherMiddleware
from werkzeug.serving import make_server

from monitor.api_app import create_app as create_api
from monitor.collector_app import create_app as create_collector
from plant.app import Plant
from plant.config import ServiceSettings

log = logging.getLogger('doseproof.public')
ROOT = Path(__file__).resolve().parents[1]


def prepare_public_demo() -> None:
    """Install the documented shared demo sign-ins when the public demo is on.

    The hash file lives in the temporary directory and is not the private
    laptop file `.env.desk-users.json`.
    """
    if os.environ.get('MVP_PUBLIC_DEMO') != '1':
        return
    from plant.desk_users import DEMO_PASSWORDS, set_password
    path = Path(tempfile.gettempdir()) / 'doseproof-public-demo-users.json'
    os.environ['MVP_DESK_USERS_FILE'] = str(path)
    for user_id, password in DEMO_PASSWORDS.items():
        set_password(user_id, password, path)


def create_front_door(api, desk):
    """Serve the evidence desk at / and the operator desk under /operator."""
    mounted = DispatcherMiddleware(api.wsgi_app, {'/operator': desk.wsgi_app})

    def app(environ, start_response):
        if environ.get('PATH_INFO', '') == '/operator':
            start_response('302 FOUND', [('Location', '/operator/'), ('Content-Length', '0')])
            return [b'']
        return mounted(environ, start_response)

    return app


@dataclass
class Runtime:
    plant: Plant
    plant_thread: threading.Thread
    collector: object
    front: object
    database: Path

    def close(self) -> None:
        self.plant.stop()
        self.plant_thread.join(timeout=5)
        self.collector.shutdown()
        self.collector.server_close()


def start_runtime(*, database: Path, evidence_dir: Path, collector_port: int,
                  observer_port: int, controller_port: int, paused: bool = False) -> Runtime:
    """Start the loopback collector and plant, then build the public WSGI app."""
    database = database.resolve()
    database.parent.mkdir(parents=True, exist_ok=True)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    prepare_public_demo()
    collector = make_server(
        '127.0.0.1', collector_port, create_collector(database), threaded=False)
    if collector.server_address[0] != '127.0.0.1':
        collector.server_close()
        raise RuntimeError('Collector must stay on loopback')
    threading.Thread(target=collector.serve_forever, name='collector', daemon=True).start()
    settings = ServiceSettings(
        bind_host='127.0.0.1',
        observer_port=observer_port,
        controller_port=controller_port,
        desk_port=0,
        collector_url=f'http://127.0.0.1:{collector_port}/intake/events',
        evidence_dir=evidence_dir,
    )
    plant = Plant(settings=settings)
    plant.paused = paused

    def run_plant() -> None:
        import asyncio
        try:
            asyncio.run(plant.run(serve_desk=False))
        except Exception:
            log.exception('Plant stopped')

    plant_thread = threading.Thread(target=run_plant, name='plant', daemon=True)
    plant_thread.start()
    if not plant.desk_ready.wait(timeout=20):
        collector.shutdown()
        collector.server_close()
        raise RuntimeError('Plant did not finish starting the operator desk')
    front = create_front_door(create_api(database), plant.desk_app)
    return Runtime(plant, plant_thread, collector, front, database)


def unused_port() -> int:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def main() -> None:
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(name)s %(message)s')
    database = Path(os.environ.get('MVP_DATABASE', '/tmp/doseproof.db'))
    runtime = start_runtime(
        database=database,
        evidence_dir=ROOT / 'evidence',
        collector_port=int(os.environ.get('MVP_COLLECTOR_PORT', '5001')),
        observer_port=int(os.environ.get('MVP_OBSERVER_PORT', '1502')),
        controller_port=int(os.environ.get('MVP_CONTROLLER_PORT', '1503')),
    )
    port = int(os.environ.get('PORT', '10000'))
    server = make_server('0.0.0.0', port, runtime.front, threaded=True)

    def stop_serving(_signum, _frame):
        server.shutdown()

    signal.signal(signal.SIGTERM, stop_serving)
    log.info('Evidence desk and operator desk listening on 0.0.0.0:%s', port)
    log.info('Collector, observer and controller stay on 127.0.0.1')
    try:
        server.serve_forever()
    finally:
        server.server_close()
        runtime.close()


if __name__ == '__main__':
    main()
