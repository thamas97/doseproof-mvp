"""Cross-platform launcher for DoseProof MVP local services (Linux, macOS, Windows)."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SERVICES = {
    'plant': ROOT / 'plant' / 'app.py',
    'collector': ROOT / 'monitor' / 'collector_app.py',
    'api': ROOT / 'monitor' / 'api_app.py',
}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Start one local DoseProof MVP service (FUXA starts separately).')
    parser.add_argument('service', choices=sorted(SERVICES), help='Service to run: collector, api, or plant')
    args = parser.parse_args(argv)
    entry = SERVICES[args.service]
    if not entry.is_file():
        print(f'Service entry not found: {entry}', file=sys.stderr)
        return 2
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
    os.chdir(ROOT)
    if os.name == 'posix':
        os.execve(sys.executable, [sys.executable, str(entry)], env)
    return subprocess.call([sys.executable, str(entry)], cwd=ROOT, env=env)


if __name__ == '__main__':
    raise SystemExit(main())
