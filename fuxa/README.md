# FUXA process view

Install with `npm --prefix fuxa ci` (`npm.cmd --prefix fuxa ci` on Windows). FUXA 1.3.4 is pinned from the reviewed starter.

Before first startup create project-local `fuxa/state/_appdata/settings.js` that imports `../../node_modules/@frangoteam/fuxa/settings.default.js` and sets `uiHost` to `127.0.0.1` and `uiPort` to `1881`. Do not overwrite an existing state folder. Start FUXA with `npm --prefix fuxa start` and verify loopback binding (`http://127.0.0.1:1881`) in actual startup output.

## Default local ports across all FUXA projects

All saved FUXA exports in this folder use the standard local DoseProof ports so they work out of the box with `scripts/start-mvp.ps1` or `scripts/start_mvp.py`:

| Saved file | Role | Default endpoints |
| --- | --- | --- |
| [doseproof-target-profile.fuxap](doseproof-target-profile.fuxap) | Live demo SCADA Target Profile: direct Modbus TCP mimic + 5 native FUXA threshold alarms (works even when DoseProof is offline; auto-loaded by `scripts/start_demo.py`) | `127.0.0.1:1502` (device 1) |
| [doseproof-observer-project.json](doseproof-observer-project.json) | Read-only Modbus observer connection (13 UInt16 holding registers, 1000 ms poll, ÷100 scaling once) + SCADA mimic & alarms | `127.0.0.1:1502` (device 1) |
| [doseproof-process-overview.fuxap](doseproof-process-overview.fuxap) | Legacy read-only visual mimic backed by DoseProof Evidence API | `http://127.0.0.1:5002/api/sources` |
| [doseproof-scenario-console.fuxap](doseproof-scenario-console.fuxap) | Local rehearsal view pairing the read-only mimic with the Operator Desk panel | `http://127.0.0.1:5002/api/sources` and `http://127.0.0.1:5000/` |

## Modbus observer setup

Enable the `modbus-serial` driver if required. Connect localhost port `1502`, device `1`, holding registers and poll every `1000 ms`. Verify protocol address `0` against UI address `1` with `scripts/observer-readback.py`; apply division by `100` once for the six scaled values only. Use display widgets only — the observer server itself rejects single, multi, and mixed register writes.

## Visual process overview and scenario console

Import [doseproof-process-overview.fuxap](doseproof-process-overview.fuxap) into FUXA (`127.0.0.1:1881`) for a read-only visual mimic of the inlet, dosing pump, contact tank, and virtual A/B sensors. Start the collector (`5001`), evidence API (`5002`), and plant (`5000`/`1502`/`1503`) first. The tank graphic provides process context and does not measure water level. During the missing-A rehearsal, the retained Sensor A reading turns uncertain at age 3 and unavailable at age 10 while Sensor B remains fresh.

Import [doseproof-scenario-console.fuxap](doseproof-scenario-console.fuxap) only on the local demo laptop when combining the read-only mimic on the left with the authenticated Operator Desk panel on the right (`http://127.0.0.1:5000/`). Each team member sets their own password privately from the repository root without committing secrets:

```powershell
.\.venv\Scripts\python.exe -m plant.desk_users set tranos
```

Replace `tranos` with `emmanuel` or `thabani` for the other accounts. Start each scenario from a fresh run and follow [the five-scenario rehearsal](../docs/demo-rehearsal.md).
