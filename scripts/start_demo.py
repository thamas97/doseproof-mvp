"""Single-command live demo orchestrator for DoseProof MVP.

Starts all operational surfaces cleanly on loopback, auto-configures FUXA loopback
settings, pushes the Modbus Target Profile + 5 native SCADA alarms into FUXA, and
verifies health before handing control to the presenter.

Usage:
  python scripts/start_demo.py                     # Full 4-service live demo (Plant + FUXA + DoseProof)
  python scripts/start_demo.py --vulnerable-only   # Stage 1: Plant + FUXA only (DoseProof offline)
  python scripts/start_demo.py --monitor-only      # Stage 3: Bring DoseProof Collector + SOC online
  python scripts/start_demo.py --no-fuxa           # Python services only (Plant + Collector + SOC)
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.load_fuxa_profile import TARGET_PROFILE_PATH, generate_exports, load_into_fuxa


FUXA_SETTINGS = (
    "// DoseProof MVP: project-local FUXA settings. Loopback only, port 1881.\n"
    "const defaults = require('../../node_modules/@frangoteam/fuxa/settings.default.js');\n"
    "module.exports = Object.assign({}, defaults, { uiHost: '127.0.0.1', uiPort: 1881 });\n"
)


def _port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def _wait_http(url: str, timeout_s: float = 20.0) -> None:
    deadline = time.monotonic() + timeout_s
    last_err = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
                if 200 <= resp.status < 500:
                    return
        except urllib.error.HTTPError as exc:
            if 200 <= exc.code < 500:
                return
            last_err = exc
        except OSError as exc:
            last_err = exc
        time.sleep(0.35)
    raise RuntimeError(f"Timed out waiting for {url} ({last_err})")


def _ensure_fuxa_settings() -> Path:
    settings_path = ROOT / "fuxa" / "state" / "_appdata" / "settings.js"
    if not settings_path.is_file():
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings_path.write_text(FUXA_SETTINGS, encoding="ascii")
    return settings_path


def _npm_command() -> str:
    for candidate in ("npm.cmd", "npm"):
        found = shutil.which(candidate)
        if found:
            return found
    raise RuntimeError("npm not found on PATH. Install Node.js 20+ or pass --no-fuxa.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Start DoseProof live 4-threat defense-evasion demo.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--vulnerable-only", action="store_true", help="Stage 1: start Plant + FUXA only (no DoseProof).")
    mode.add_argument("--monitor-only", action="store_true", help="Stage 3: start DoseProof Collector + SOC API only.")
    parser.add_argument("--no-fuxa", action="store_true", help="Skip starting FUXA.")
    parser.add_argument("--database", default=str(ROOT / "doseproof.db"), help="SQLite evidence database path.")
    parser.add_argument("--fresh-db", action="store_true", help="Remove existing SQLite database before starting.")
    args = parser.parse_args(argv)

    start_monitor = not args.vulnerable_only
    start_plant = not args.monitor_only
    start_fuxa = (not args.monitor_only) and (not args.no_fuxa)

    db_path = Path(args.database).resolve()
    if args.fresh_db and start_monitor:
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(db_path) + suffix)
            if p.exists():
                p.unlink()

    env = os.environ.copy()
    env.setdefault("MVP_DATABASE", str(db_path))
    env.setdefault("MVP_LAB_MODE", "1")
    env.setdefault("MVP_DEMO_MODE", "1")

    procs: list[tuple[str, subprocess.Popen]] = []
    log_dir = ROOT / "evidence" / "demo-logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_files = []

    def spawn(name: str, cmd: list[str], cwd: Path = ROOT) -> subprocess.Popen:
        lf = open(log_dir / f"{name}.log", "ab")
        log_files.append(lf)
        kwargs: dict = {"cwd": str(cwd), "env": env, "stdout": lf, "stderr": subprocess.STDOUT}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **kwargs)
        procs.append((name, proc))
        return proc

    def shutdown(*_sig) -> None:
        print("\nShutting down DoseProof demo services...", flush=True)
        for name, proc in reversed(procs):
            if proc.poll() is None:
                try:
                    if os.name == "nt":
                        subprocess.run(
                            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
                        )
                    else:
                        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                except OSError:
                    try:
                        proc.terminate()
                    except OSError:
                        pass
        deadline = time.monotonic() + 5.0
        for name, proc in reversed(procs):
            rem = max(0.1, deadline - time.monotonic())
            try:
                proc.wait(timeout=rem)
            except subprocess.TimeoutExpired:
                try:
                    if os.name != "nt":
                        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                    else:
                        proc.kill()
                except OSError:
                    pass
        for lf in log_files:
            try:
                lf.close()
            except OSError:
                pass

    signal.signal(signal.SIGINT, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))

    try:
        if start_monitor:
            print("[1/4] Starting DoseProof Collector (127.0.0.1:5001)...", flush=True)
            spawn("collector", [sys.executable, str(ROOT / "monitor" / "collector_app.py")])
            _wait_http("http://127.0.0.1:5001/intake/health", timeout_s=15.0)

            print("[2/4] Starting DoseProof Evidence API & SOC Console (127.0.0.1:5002)...", flush=True)
            spawn("api", [sys.executable, str(ROOT / "monitor" / "api_app.py")])
            _wait_http("http://127.0.0.1:5002/api/health", timeout_s=15.0)

        if start_plant:
            print("[3/4] Starting Simulated Plant + Modbus Observer (:1502) + Operator Desk (:5000)...", flush=True)
            spawn("plant", [sys.executable, str(ROOT / "plant" / "app.py")])
            _wait_http("http://127.0.0.1:5000/api/scenarios/status", timeout_s=20.0)

        if start_fuxa:
            _ensure_fuxa_settings()
            if not TARGET_PROFILE_PATH.is_file():
                generate_exports()
            if not (ROOT / "fuxa" / "node_modules").is_dir():
                raise RuntimeError("fuxa/node_modules missing. Run `npm --prefix fuxa ci` first.")
            print("[4/4] Starting FUXA SCADA/HMI (127.0.0.1:1881) & loading Target Profile...", flush=True)
            npm = _npm_command()
            spawn("fuxa", [npm, "--prefix", str(ROOT / "fuxa"), "start"])
            _wait_http("http://127.0.0.1:1881/api/project", timeout_s=30.0)
            info = load_into_fuxa("http://127.0.0.1:1881", TARGET_PROFILE_PATH, timeout_s=20.0)
            print(f"      FUXA loaded: {info['devices']} devices, {info['alarms_configured']} alarms ({', '.join(info['alarm_names'])})", flush=True)

        print("\n" + "=" * 74)
        print("DOSEPROOF LIVE DEFENSE-EVASION DEMO READY")
        print("=" * 74)
        if start_plant:
            print("  Operator Desk & 1-Click Threat Console : http://127.0.0.1:5000/scenarios")
            print("  Two-Person Approval Login              : http://127.0.0.1:5000/login")
            print("  Read-Only Modbus Observer              : 127.0.0.1:1502 (device 1)")
        if start_fuxa:
            print("  FUXA SCADA / HMI Target Profile        : http://127.0.0.1:1881")
        if start_monitor:
            print("  DoseProof 2027 SOC / SIEM Console      : http://127.0.0.1:5002")
            print("  DoseProof Read-Only Collector          : http://127.0.0.1:5001/intake/events")
        else:
            print("  DoseProof SOC                          : OFFLINE (Stage 1 Vulnerable Baseline)")
            print("  To enable DoseProof live mid-demo      : python scripts/start_demo.py --monitor-only")
        print(f"  Service logs                           : {log_dir}")
        print("  Press Ctrl+C to stop all services cleanly.")
        print("=" * 74 + "\n", flush=True)

        while True:
            for name, proc in procs:
                code = proc.poll()
                if code is not None:
                    raise RuntimeError(f"Service '{name}' exited unexpectedly with code {code}. Check {log_dir / (name + '.log')}")
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
