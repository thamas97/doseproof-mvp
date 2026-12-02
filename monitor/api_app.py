"""Read-only evidence queries and local dashboard; no plant imports/credentials."""
import base64
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flask import Flask, Response, abort, jsonify, request, send_from_directory
from werkzeug.serving import make_server

from monitor.storage import open_read_only
from monitor.validation import utc_time
from monitor.assurance import (
    ACTION_RULE,
    ACTION_TYPES,
    AUTONOMOUS_RULES,
    FAULT_RULE,
    evidence_rows,
    reference,
    step_observations,
)
from monitor.incident_report import build_incident_report, render_markdown_report
from monitor.processing import RULE
from monitor.threats import EVASION_RULES, build_soc_summary, enrich_threat

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ('plant-model', 'sensor-a', 'sensor-b')


def _query_counts(conn):
    return {
        table: conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
        for table in ('raw_events', 'normalized_events', 'validation_errors', 'verdicts')
    }


def _query_runs(conn, limit):
    rows = conn.execute(
        'SELECT n.run_id, count(*) AS event_count, max(r.received_at_utc) AS last_received_at_utc '
        'FROM normalized_events n JOIN raw_events r ON r.receipt_id=n.first_receipt_id '
        'GROUP BY n.run_id ORDER BY last_received_at_utc DESC LIMIT ?',
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def _query_events(conn, run_id, limit, *, source_id=None, change_id=None, event_type=None):
    clauses, values = ['n.run_id=?'], [run_id]
    if source_id is not None:
        clauses.append('n.source_id=?')
        values.append(source_id)
    if change_id is not None:
        clauses.append('n.change_id=?')
        values.append(change_id)
    if event_type is not None:
        clauses.append("json_extract(n.event_json,'$.event_type')=?")
        values.append(event_type)
    rows = conn.execute(
        'SELECT n.normalized_id,n.first_receipt_id,n.event_json,r.received_at_utc '
        'FROM normalized_events n JOIN raw_events r ON r.receipt_id=n.first_receipt_id '
        'WHERE ' + ' AND '.join(clauses) + ' ORDER BY r.received_at_utc DESC LIMIT ?',
        (*values, limit),
    ).fetchall()
    return [
        {
            'normalized_id': r['normalized_id'],
            'receipt_id': r['first_receipt_id'],
            'received_at_utc': r['received_at_utc'],
            'event': json.loads(r['event_json']),
        }
        for r in rows
    ]


def _query_chart_events(conn, run_id, limit=180):
    rows = conn.execute(
        'SELECT n.normalized_id,n.first_receipt_id,n.event_json,r.received_at_utc '
        'FROM normalized_events n JOIN raw_events r ON r.receipt_id=n.first_receipt_id '
        "WHERE n.run_id=? AND json_extract(n.event_json,'$.event_type') IN ('plant_feedback','sensor_observation') "
        'ORDER BY r.received_at_utc DESC LIMIT ?',
        (run_id, limit),
    ).fetchall()
    return [
        {
            'normalized_id': r['normalized_id'],
            'receipt_id': r['first_receipt_id'],
            'received_at_utc': r['received_at_utc'],
            'event': json.loads(r['event_json']),
        }
        for r in rows
    ]


def _query_findings(conn, run_id, limit):
    rows = conn.execute(
        'SELECT recorded_at_utc,finding_json FROM verdicts '
        'WHERE run_id=? AND rule_id=? ORDER BY recorded_at_utc DESC LIMIT ?',
        (run_id, RULE, limit),
    ).fetchall()
    return [dict(json.loads(r['finding_json']), recorded_at_utc=r['recorded_at_utc']) for r in rows]


def _query_changes(conn, run_id, limit):
    rows = conn.execute(
        'SELECT recorded_at_utc,finding_json FROM verdicts WHERE run_id=? '
        'AND rule_id IN (?,?) ORDER BY recorded_at_utc DESC, verdict_id LIMIT ?',
        (run_id, ACTION_RULE, FAULT_RULE, limit),
    ).fetchall()
    items = []
    for row in rows:
        finding = json.loads(row['finding_json'])
        records = evidence_rows(
            conn,
            'WHERE n.run_id=? AND n.change_id=? ORDER BY r.received_at_utc',
            (run_id, finding['change_id']),
        )
        records = [record for record in records if record['event']['event_type'] in ACTION_TYPES]
        anchors = [
            r['event'] for r in records
            if r['event']['event_type'] == ('acknowledgement' if finding['rule_id'] == ACTION_RULE else 'lab_action')
        ]
        observations = []
        if len(anchors) == 1:
            first = int(anchors[0]['sim_step']) + 1
            window = 8 if finding['rule_id'] == ACTION_RULE else 10
            observations = step_observations(conn, run_id, first, first + window - 1)
        items.append({
            **finding,
            'recorded_at_utc': row['recorded_at_utc'],
            'actions': [{**reference(r), 'event': r['event']} for r in records],
            'observations': [{**reference(r), 'event': r['event']} for r in observations],
        })
    return items


def _query_assurance(conn, run_id, limit):
    placeholders = ','.join('?' for _ in AUTONOMOUS_RULES)
    rows = conn.execute(
        f'SELECT recorded_at_utc,finding_json FROM verdicts WHERE run_id=? '
        f'AND rule_id IN ({placeholders}) ORDER BY recorded_at_utc DESC, verdict_id LIMIT ?',
        (run_id, *AUTONOMOUS_RULES, limit),
    ).fetchall()
    items = []
    for r in rows:
        doc = dict(json.loads(r['finding_json']), recorded_at_utc=r['recorded_at_utc'])
        if doc.get('threat'):
            doc['threat'] = enrich_threat(doc['threat'])
        items.append(doc)
    return items


def _query_evasions(conn, run_id, limit):
    placeholders = ','.join('?' for _ in EVASION_RULES)
    rows = conn.execute(
        f'SELECT recorded_at_utc,finding_json FROM verdicts WHERE run_id=? '
        f'AND rule_id IN ({placeholders}) ORDER BY recorded_at_utc DESC, verdict_id LIMIT ?',
        (run_id, *EVASION_RULES, limit),
    ).fetchall()
    items = []
    for r in rows:
        doc = dict(json.loads(r['finding_json']), recorded_at_utc=r['recorded_at_utc'])
        if doc.get('threat'):
            doc['threat'] = enrich_threat(doc['threat'])
        items.append(doc)
    return items


def _query_sources(conn, run_id, now):
    health_rows = {}
    if run_id is not None:
        for row in conn.execute(
            'SELECT source_id, last_receipt_id, health_json FROM source_health WHERE run_id=?',
            (run_id,),
        ).fetchall():
            health_rows[row['source_id']] = (row['last_receipt_id'], json.loads(row['health_json']))
    items = []
    plant_sample = None
    plant_hb = None
    for source in SOURCES:
        row = None
        health_entry = health_rows.get(source)
        if health_entry is not None:
            last_receipt_id, health_doc = health_entry
            if source == 'plant-model':
                plant_hb = health_doc.get('heartbeat')
            obs_receipt = health_doc.get('last_observation_receipt_id')
            if obs_receipt is None and 'last_observation_receipt_id' not in health_doc:
                obs_receipt = last_receipt_id
            if obs_receipt:
                row = conn.execute(
                    "SELECT n.event_json,n.first_receipt_id,r.received_at_utc "
                    "FROM normalized_events n JOIN raw_events r ON r.receipt_id=n.first_receipt_id "
                    "WHERE n.first_receipt_id=? AND json_extract(n.event_json,'$.event_type') IN ('plant_feedback','sensor_observation')",
                    (obs_receipt,),
                ).fetchone()
        if row is None and run_id is not None:
            row = conn.execute(
                "SELECT n.event_json,n.first_receipt_id,r.received_at_utc "
                "FROM normalized_events n JOIN raw_events r ON r.receipt_id=n.first_receipt_id "
                "WHERE n.run_id=? AND n.source_id=? AND json_extract(n.event_json,'$.event_type') IN ('plant_feedback','sensor_observation') "
                "ORDER BY julianday(n.source_timestamp_utc) DESC LIMIT 1",
                (run_id, source),
            ).fetchone()
        if row is None:
            items.append({'source_id': source, 'state': 'unavailable', 'age_seconds': None, 'sample': None})
            continue
        event = json.loads(row['event_json'])
        if source == 'plant-model':
            plant_sample = event
        signed_age = (now - utc_time(event['source_timestamp_utc'])).total_seconds()
        age = max(0, signed_age)
        quality = event['payload'].get('quality', 'not_applicable')
        state = (
            'clock_skew' if signed_age < -1
            else 'unavailable' if age >= 10
            else 'stale' if age >= 3
            else 'unreliable' if quality in ('bad', 'uncertain')
            else 'fresh'
        )
        items.append({
            'source_id': source,
            'state': state,
            'age_seconds': round(age, 3),
            'sample': event,
            'receipt_id': row['first_receipt_id'],
            'received_at_utc': row['received_at_utc'],
        })
    if plant_hb is None and run_id is not None:
        hb_row = conn.execute(
            "SELECT first_receipt_id, event_json FROM normalized_events "
            "WHERE run_id=? AND source_id='plant-model' AND json_extract(event_json,'$.event_type')='source_heartbeat' "
            "ORDER BY julianday(source_timestamp_utc) DESC, json_extract(event_json,'$.source_seq') DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        if hb_row is not None:
            hb_event = json.loads(hb_row['event_json'])
            plant_hb = {
                'status': hb_event['payload']['status'],
                'reason': hb_event['payload'].get('reason'),
                'source_timestamp_utc': hb_event['source_timestamp_utc'],
                'source_seq': hb_event['source_seq'],
                'sim_step': hb_event['sim_step'],
                'receipt_id': hb_row['first_receipt_id'],
            }
    simulation_paused = False
    pause_reason = None
    if plant_hb and plant_hb.get('status') == 'paused':
        if plant_sample is None:
            simulation_paused = True
        else:
            hb_time = utc_time(plant_hb['source_timestamp_utc'])
            obs_time = utc_time(plant_sample['source_timestamp_utc'])
            if hb_time > obs_time or (hb_time == obs_time and plant_hb.get('source_seq', 0) >= plant_sample.get('source_seq', 0)):
                simulation_paused = True
        if simulation_paused:
            pause_reason = plant_hb.get('reason')
    return items, simulation_paused, pause_reason


def create_app(path=None):
    app = Flask(__name__, static_folder=None)
    app.config['DATABASE'] = Path(path or os.environ.get('MVP_DATABASE', ROOT / 'doseproof.db')).resolve()

    @app.before_request
    def read_only():
        if request.method not in ('GET', 'HEAD'):
            return jsonify(error='read_only_api'), 405

    @app.after_request
    def headers(response):
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'"
        return response

    @app.errorhandler(sqlite3.Error)
    def unavailable(_error):
        return jsonify(error='evidence_database_unavailable', meaning='No evidence conclusion can be drawn'), 503

    @app.errorhandler(400)
    def invalid(error):
        return jsonify(error='invalid_query', reason=error.description), 400

    def filters(allowed=('run_id', 'limit')):
        if set(request.args) - set(allowed) or any(len(request.args.getlist(k)) != 1 for k in request.args):
            abort(400, 'Unknown or repeated query parameter')
        for k, value in request.args.items():
            if not value.strip() or len(value) > 200:
                abort(400, f'Invalid {k}')
        try:
            limit = int(request.args.get('limit', '50'))
        except ValueError:
            abort(400, 'limit must be an integer')
        if not 1 <= limit <= 200:
            abort(400, 'limit must be 1–200')
        return request.args.get('run_id'), limit

    def selected_run(conn, run_id):
        if run_id:
            return run_id
        row = conn.execute('SELECT n.run_id FROM normalized_events n JOIN raw_events r ON r.receipt_id=n.first_receipt_id ORDER BY r.received_at_utc DESC LIMIT 1').fetchone()
        return row['run_id'] if row else None

    @app.get('/')
    def dashboard():
        return send_from_directory(ROOT / 'dashboard', 'index.html')

    @app.get('/assets/<name>')
    def asset(name):
        if name not in ('app.js', 'style.css'):
            abort(404)
        return send_from_directory(ROOT / 'dashboard', name)

    @app.get('/api/health')
    def health():
        filters(())
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            counts = _query_counts(conn)
        return jsonify(service='read-only evidence API', database='readable', counts=counts,
                       meaning='Service health is not plant health or approval', server_time_utc=datetime.now(timezone.utc).isoformat())

    @app.get('/api/runs')
    def runs():
        _, limit = filters(('limit',))
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            items = _query_runs(conn, limit)
        return jsonify(items=items)

    @app.get('/api/events')
    def events():
        run_id, limit = filters(('run_id', 'source_id', 'change_id', 'event_type', 'limit'))
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            run_id = selected_run(conn, run_id)
            items = _query_events(
                conn,
                run_id,
                limit,
                source_id=request.args.get('source_id'),
                change_id=request.args.get('change_id'),
                event_type=request.args.get('event_type'),
            )
        return jsonify(run_id=run_id, items=items)

    @app.get('/api/receipts/<receipt_id>')
    def receipt(receipt_id):
        filters(())
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            row = conn.execute('SELECT * FROM raw_events WHERE receipt_id=?', (receipt_id,)).fetchone()
            if not row:
                abort(404)
            errors = [dict(r) for r in conn.execute('SELECT error_id,stage,code,message FROM validation_errors WHERE receipt_id=?', (receipt_id,))]
        return jsonify(receipt_id=receipt_id, received_at_utc=row['received_at_utc'], content_type=row['content_type'],
                       body_sha256=row['body_sha256'], body_encoding='base64', original_body_base64=base64.b64encode(row['body']).decode(),
                       normalized_id=row['normalized_id'], validation_errors=errors)

    @app.get('/api/errors')
    def errors():
        _, limit = filters(('limit',))
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            rows = conn.execute('SELECT * FROM validation_errors ORDER BY recorded_at_utc DESC LIMIT ?', (limit,)).fetchall()
        return jsonify(items=[dict(r) for r in rows], scope='All retained receipts; some invalid records have no trustworthy run identity')

    @app.get('/api/findings')
    def findings():
        run_id, limit = filters()
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            run_id = selected_run(conn, run_id)
            items = _query_findings(conn, run_id, limit)
        return jsonify(run_id=run_id, items=items,
                       scope='Same-step sensor/model consistency. Action and fault findings are available under /api/changes; autonomous checks under /api/assurance.')

    @app.get('/api/changes')
    def changes():
        run_id, limit = filters()
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            run_id = selected_run(conn, run_id)
            items = _query_changes(conn, run_id, limit)
        return jsonify(run_id=run_id, items=items,
                       observation_scope='Same-run observations after the anchor step. They retain their original identities and do not establish causation.')

    @app.get('/api/assurance')
    def assurance():
        run_id, limit = filters()
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            run_id = selected_run(conn, run_id)
            items = _query_assurance(conn, run_id, limit)
        return jsonify(run_id=run_id, items=items,
                       scope='Independent autonomous fault and delayed water-response checks; separate from labelled lab changes and approval verdicts.')

    @app.get('/api/sources')
    def sources():
        run_id, _limit = filters()
        now = datetime.now(timezone.utc)
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            run_id = selected_run(conn, run_id)
            items, simulation_paused, pause_reason = _query_sources(conn, run_id, now)
        return jsonify(run_id=run_id, checked_at_utc=now.isoformat(), items=items,
                       simulation_paused=simulation_paused, pause_reason=pause_reason,
                       policy='Freshness uses original source UTC time: stale at 3 seconds, unavailable at 10; simulation pause is reported via source_heartbeat; proposal for team review')

    @app.get('/api/summary')
    def summary():
        run_id, limit = filters(('run_id', 'source_id', 'change_id', 'event_type', 'limit'))
        now = datetime.now(timezone.utc)
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            counts = _query_counts(conn)
            runs_items = _query_runs(conn, 50)
            run_id = selected_run(conn, run_id)
            source_items, simulation_paused, pause_reason = _query_sources(conn, run_id, now)
            findings_items = _query_findings(conn, run_id, limit) if run_id else []
            changes_items = _query_changes(conn, run_id, limit) if run_id else []
            assurance_items = _query_assurance(conn, run_id, limit) if run_id else []
            evasions_items = _query_evasions(conn, run_id, limit) if run_id else []
            events_items = _query_events(
                conn,
                run_id,
                limit,
                source_id=request.args.get('source_id'),
                change_id=request.args.get('change_id'),
                event_type=request.args.get('event_type'),
            ) if run_id else []
            chart_events = _query_chart_events(conn, run_id, 180) if run_id else []
            err_rows = conn.execute('SELECT * FROM validation_errors ORDER BY recorded_at_utc DESC LIMIT ?', (min(limit, 50),)).fetchall()
            errors_items = [dict(r) for r in err_rows]
            soc = build_soc_summary(
                conn, run_id, source_items, findings_items, changes_items,
                assurance_items, evasions_items, errors_items,
            )
        return jsonify(
            run_id=run_id,
            server_time_utc=now.isoformat(),
            health={
                'service': 'read-only evidence API',
                'database': 'readable',
                'counts': counts,
                'meaning': 'Service health is not plant health or approval',
            },
            runs=runs_items,
            sources=source_items,
            simulation_paused=simulation_paused,
            pause_reason=pause_reason,
            findings=findings_items,
            changes=changes_items,
            assurance=assurance_items,
            evasions=evasions_items,
            soc=soc,
            errors=errors_items,
            events=events_items,
            chart_events=chart_events,
        )

    @app.get('/api/report')
    def report():
        run_id, limit = filters(('run_id', 'format', 'limit'))
        fmt = (request.args.get('format') or 'json').lower()
        if fmt not in ('json', 'md'):
            abort(400, 'format must be json or md')
        now = datetime.now(timezone.utc)
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            run_id = selected_run(conn, run_id)
            source_items, _paused, _reason = _query_sources(conn, run_id, now)
            findings_items = _query_findings(conn, run_id, limit) if run_id else []
            changes_items = _query_changes(conn, run_id, limit) if run_id else []
            assurance_items = _query_assurance(conn, run_id, limit) if run_id else []
            evasions_items = _query_evasions(conn, run_id, limit) if run_id else []
            err_rows = conn.execute('SELECT * FROM validation_errors ORDER BY recorded_at_utc DESC LIMIT ?', (min(limit, 50),)).fetchall()
            errors_items = [dict(r) for r in err_rows]
            soc = build_soc_summary(
                conn, run_id, source_items, findings_items, changes_items,
                assurance_items, evasions_items, errors_items,
            )
            doc = build_incident_report(conn, run_id, soc, findings_items, changes_items, assurance_items, errors_items)
        if fmt == 'md':
            md = render_markdown_report(doc)
            return Response(
                md,
                mimetype='text/markdown; charset=utf-8',
                headers={'Content-Disposition': f'attachment; filename="doseproof-report-{run_id or "latest"}.md"'},
            )
        return jsonify(doc)

    return app


def main():
    server = make_server('127.0.0.1', int(os.environ.get('MVP_API_PORT', '5002')), create_app(), threaded=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
