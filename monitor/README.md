# Implementation responsibility

Emmanuel owns collection, validation, normalization, linking, health and rules. Thabani owns storage and the read-only API. `python -m monitor.collector_app` and `python -m monitor.api_app` now run separate loopback listeners. See [the integration guide](../docs/integrated-evidence-path.md).

DPM-11 supplies `storage.py`, migration 001 and `python -m monitor.check_storage`.
Read the [storage handoff](../docs/dpm-11-storage.md) for inputs, transaction order,
uniqueness, retry/conflict handling and pending agreement. Preserve original bytes
with `write_raw` before parsing. The fixture check is not plant/collector acceptance.

`assurance.py` adds four explained checks on copied events: approved-change response,
labelled lab-unapproved change, stopped pump, and missing Sensor A. They write the
existing verdicts table. They do not command the plant. `python -m monitor.public_app`
runs the collector, plant, evidence API, and operator desk behind one public port
for the classroom demo in [DEPLOY.md](../DEPLOY.md). The collector stays on loopback.
