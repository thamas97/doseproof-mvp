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

from flask import Flask, abort, jsonify, request, send_from_directory
from werkzeug.serving import make_server

from monitor.storage import open_read_only
from monitor.validation import utc_time

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ('plant-model', 'sensor-a', 'sensor-b')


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
            counts = {table: conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in
                      ('raw_events', 'normalized_events', 'validation_errors', 'verdicts')}
        return jsonify(service='read-only evidence API', database='readable', counts=counts,
                       meaning='Service health is not plant health or approval',
                       public_demo=os.environ.get('MVP_PUBLIC_DEMO') == '1',
                       server_time_utc=datetime.now(timezone.utc).isoformat())

    @app.get('/api/runs')
    def runs():
        _, limit = filters(('limit',))
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            rows = conn.execute('SELECT n.run_id, count(*) AS event_count, max(r.received_at_utc) AS last_received_at_utc FROM normalized_events n JOIN raw_events r ON r.receipt_id=n.first_receipt_id GROUP BY n.run_id ORDER BY last_received_at_utc DESC LIMIT ?', (limit,)).fetchall()
        return jsonify(items=[dict(r) for r in rows])

    @app.get('/api/events')
    def events():
        run_id, limit = filters(('run_id', 'source_id', 'change_id', 'limit'))
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            run_id = selected_run(conn, run_id)
            clauses, values = ['n.run_id=?'], [run_id]
            for name in ('source_id', 'change_id'):
                if name in request.args:
                    clauses.append(f'n.{name}=?'); values.append(request.args[name])
            rows = conn.execute('SELECT n.normalized_id,n.first_receipt_id,n.event_json,r.received_at_utc FROM normalized_events n JOIN raw_events r ON r.receipt_id=n.first_receipt_id WHERE ' + ' AND '.join(clauses) + ' ORDER BY r.received_at_utc DESC LIMIT ?', (*values, limit)).fetchall()
        return jsonify(run_id=run_id, items=[{'normalized_id':r['normalized_id'], 'receipt_id':r['first_receipt_id'],
                       'received_at_utc':r['received_at_utc'], 'event':json.loads(r['event_json'])} for r in rows])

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
        run_id, limit = filters(('run_id', 'limit', 'change_id'))
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            run_id = selected_run(conn, run_id)
            clauses, values = ['run_id=?'], [run_id]
            if 'change_id' in request.args:
                clauses.append("json_extract(finding_json,'$.change_id')=?")
                values.append(request.args['change_id'])
            rows = conn.execute(
                'SELECT recorded_at_utc,finding_json FROM verdicts WHERE ' + ' AND '.join(clauses) +
                ' ORDER BY recorded_at_utc DESC LIMIT ?',
                (*values, limit),
            ).fetchall()
        return jsonify(run_id=run_id, items=[dict(json.loads(r['finding_json']), recorded_at_utc=r['recorded_at_utc']) for r in rows],
                       scope='Saved checks for this run. A PASS is one named check. It is not a drinking-water safety certificate or a human acceptance record.')

    @app.get('/api/changes')
    def changes():
        run_id, limit = filters()
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            run_id = selected_run(conn, run_id)
            rows = conn.execute(
                '''SELECT change_id, min(source_timestamp_utc) AS first_source_time, count(*) AS event_count
                   FROM normalized_events WHERE run_id=? AND change_id IS NOT NULL
                   GROUP BY change_id ORDER BY first_source_time DESC LIMIT ?''',
                (run_id, limit),
            ).fetchall()
        return jsonify(run_id=run_id, items=[dict(row) for row in rows],
                       meaning='Action change ids only. Sensor observations keep a null change id.')

    def _database_counts(conn):
        return {table: conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in
                ('raw_events', 'normalized_events', 'validation_errors', 'verdicts')}

    def _latest_of_type(conn, run_id, event_type):
        row = conn.execute(
            '''SELECT n.event_json, n.first_receipt_id FROM normalized_events n
               WHERE n.run_id=? AND json_extract(n.event_json,'$.event_type')=?
               ORDER BY json_extract(n.event_json,'$.source_timestamp_utc') DESC,
                        CAST(json_extract(n.event_json,'$.sim_step') AS INTEGER) DESC LIMIT 1''',
            (run_id, event_type),
        ).fetchone()
        if row is None:
            return None
        event = json.loads(row['event_json'])
        return event, row['first_receipt_id']

    @app.get('/api/series')
    def series():
        """Plant and sensor values by simulation step. Missing samples are omitted."""
        run_id, limit = filters()
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            run_id = selected_run(conn, run_id)
            if run_id is None:
                return jsonify(run_id=None, steps=[], meaning='No captured run yet. Missing samples are not plotted as zero.')
            max_step = conn.execute(
                '''SELECT MAX(CAST(json_extract(event_json,'$.sim_step') AS INTEGER))
                   FROM normalized_events WHERE run_id=?
                   AND json_extract(event_json,'$.event_type') IN ('plant_feedback','sensor_observation')''',
                (run_id,),
            ).fetchone()[0]
            if max_step is None:
                return jsonify(run_id=run_id, steps=[], meaning='No plant or sensor observations are saved for this run.')
            rows = conn.execute(
                '''SELECT event_json FROM normalized_events
                   WHERE run_id=? AND json_extract(event_json,'$.event_type') IN ('plant_feedback','sensor_observation')
                   AND CAST(json_extract(event_json,'$.sim_step') AS INTEGER) >= ?
                   ORDER BY json_extract(event_json,'$.source_timestamp_utc')''',
                (run_id, max_step - limit + 1),
            ).fetchall()
        grouped = {}
        for row in rows:
            event = json.loads(row['event_json'])
            slot = grouped.setdefault(event['sim_step'], {})
            payload = event['payload']
            if event['event_type'] == 'plant_feedback':
                slot['plant'] = payload
            elif event['source_id'] in ('sensor-a', 'sensor-b') and isinstance(payload.get('value'), (int, float)):
                slot[event['source_id']] = payload['value']
        steps = []
        for step in sorted(grouped):
            slot = grouped[step]
            item = {'sim_step': step}
            plant = slot.get('plant')
            if plant:
                for key in ('flow_l_s', 'pump_running', 'actual_delivery_mg_s', 'modeled_residual_mg_l'):
                    if key in plant:
                        item[key] = plant[key]
            if 'sensor-a' in slot:
                item['sensor_a_mg_l'] = slot['sensor-a']
            if 'sensor-b' in slot:
                item['sensor_b_mg_l'] = slot['sensor-b']
            steps.append(item)
        return jsonify(run_id=run_id, steps=steps,
                       meaning='One point per saved sample. A missing sensor is omitted, not drawn as zero. '
                               'If a step has more than one sample from the same source, the latest source time is kept. '
                               'Change id is not applied: ordinary sensor and plant rows have a null change id.')

    @app.get('/api/summary')
    def summary():
        """Run counts and latest saved values. No previous-day comparison is stored."""
        run_id, _limit = filters(('run_id', 'change_id', 'limit'))
        empty_verdicts = {'PASS': 0, 'FAIL': 0, 'PENDING': 0, 'UNVERIFIED': 0}
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            database_counts = _database_counts(conn)
            run_id = selected_run(conn, run_id)
            change_id = request.args.get('change_id')
            if run_id is None:
                return jsonify(run_id=None, change_id=change_id, database_counts=database_counts,
                               run_event_count=0, verdict_counts=empty_verdicts, latest_by_rule=[],
                               latest_plant=None, latest_request=None, latest_approval=None,
                               latest_acknowledgement=None,
                               meaning='No captured run yet. Counts of zero are empty tables, not measured plant performance.')
            verdict_clauses, verdict_values = ['run_id=?'], [run_id]
            if change_id:
                verdict_clauses.append("json_extract(finding_json,'$.change_id')=?")
                verdict_values.append(change_id)
            where = ' AND '.join(verdict_clauses)
            verdict_counts = dict(empty_verdicts)
            for row in conn.execute(f'SELECT status, count(*) AS n FROM verdicts WHERE {where} GROUP BY status', verdict_values):
                verdict_counts[row['status']] = row['n']
            latest_rows = conn.execute(
                f'''SELECT finding_json, recorded_at_utc FROM (
                        SELECT finding_json, recorded_at_utc, rule_id,
                               ROW_NUMBER() OVER (PARTITION BY rule_id ORDER BY recorded_at_utc DESC) AS rn
                        FROM verdicts WHERE {where}
                    ) WHERE rn=1 ORDER BY recorded_at_utc DESC''',
                verdict_values,
            ).fetchall()
            latest_by_rule = [dict(json.loads(row['finding_json']), recorded_at_utc=row['recorded_at_utc']) for row in latest_rows]
            run_event_count = conn.execute('SELECT count(*) FROM normalized_events WHERE run_id=?', (run_id,)).fetchone()[0]

            def brief(event_type, fields):
                found = _latest_of_type(conn, run_id, event_type)
                if found is None:
                    return None
                event, receipt_id = found
                payload = event['payload']
                item = {'sim_step': event['sim_step'], 'receipt_id': receipt_id, 'source_timestamp_utc': event['source_timestamp_utc']}
                for name in fields:
                    if name in payload:
                        item[name] = payload[name]
                return item

            latest_plant = brief('plant_feedback', ('flow_l_s', 'pump_running', 'accepted_feed_mg_s', 'actual_delivery_mg_s', 'modeled_residual_mg_l', 'equipment_id'))
            latest_request = brief('dose_request', ('requested_feed_mg_s', 'actor_id', 'request_id', 'equipment_id'))
            latest_approval = brief('dose_approval', ('approved_feed_mg_s', 'approver_id', 'approval_id', 'request_id'))
            latest_ack = brief('acknowledgement', ('accepted', 'accepted_feed_mg_s', 'command_id'))
        return jsonify(
            run_id=run_id, change_id=change_id, database_counts=database_counts, run_event_count=run_event_count,
            verdict_counts=verdict_counts, latest_by_rule=latest_by_rule, latest_plant=latest_plant,
            latest_request=latest_request, latest_approval=latest_approval, latest_acknowledgement=latest_ack,
            meaning='Latest saved value of each kind. No earlier day is stored, so this response has no delta versus yesterday. '
                    'Verdict counts follow the change filter when one is set. Plant and sensor latest values stay run-wide '
                    'because those records keep a null change id.',
        )

    @app.get('/operator')
    @app.get('/operator/')
    def operator_pointer():
        filters(())
        page = """<!doctype html>
<html lang="en"><meta charset="utf-8"><title>Operator desk</title>
<body style="font-family:sans-serif;max-width:40rem;margin:2rem">
<h1>Operator desk</h1>
<p>This evidence API does not send treatment commands.</p>
<p>On a local laptop the desk is the plant service at <a href="http://127.0.0.1:5000/">http://127.0.0.1:5000/</a>.</p>
<p>The public classroom server mounts that same desk at this address. If you are looking at the public server and still see this note, the desk process did not start.</p>
</body></html>"""
        return page, 200, {'Content-Type': 'text/html; charset=utf-8'}

    def load_findings(conn, run_id):
        if run_id is None:
            return []
        rows = conn.execute(
            '''SELECT finding_json, recorded_at_utc FROM (
                   SELECT finding_json, recorded_at_utc, rule_id,
                          ROW_NUMBER() OVER (PARTITION BY rule_id ORDER BY recorded_at_utc DESC) AS rn
                   FROM verdicts WHERE run_id=?
               ) WHERE rn=1''',
            (run_id,),
        ).fetchall()
        return [dict(json.loads(row['finding_json']), recorded_at_utc=row['recorded_at_utc']) for row in rows]

    def incident_body():
        from monitor.incident_report import build_incident
        run_id, _limit = filters(('run_id', 'limit'))
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            run_id = selected_run(conn, run_id)
            findings = load_findings(conn, run_id)
        return build_incident(run_id, findings)

    @app.get('/api/threats')
    def threats():
        report = incident_body()
        return jsonify(run_id=report['run_id'], scenarios=report['findings'], evasions=report['evasions'],
                       coverage=report['coverage'],
                       out_of_scope=report['out_of_scope'], disclaimer=report['disclaimer'],
                       meaning='Scenario status is the newest saved verdict for each named rule. Not seen means that rule has no row in this run.')

    @app.get('/api/report.json')
    def report_json():
        body = incident_body()
        return app.response_class(json.dumps(body, indent=2), mimetype='application/json',
                                  headers={'Content-Disposition': 'attachment; filename=doseproof-incident.json'})

    @app.get('/api/report.md')
    def report_md():
        from monitor.incident_report import render_markdown
        body = incident_body()
        return app.response_class(render_markdown(body), mimetype='text/markdown; charset=utf-8',
                                  headers={'Content-Disposition': 'attachment; filename=doseproof-incident.md'})

    @app.get('/api/report.html')
    def report_html():
        from monitor.incident_report import render_html
        return render_html(incident_body())

    @app.get('/api/sources')
    def sources():
        run_id, _limit = filters()
        now = datetime.now(timezone.utc)
        items = []
        with closing(open_read_only(app.config['DATABASE'])) as conn:
            run_id = selected_run(conn, run_id)
            for source in SOURCES:
                row = conn.execute("SELECT n.event_json,n.first_receipt_id,r.received_at_utc FROM normalized_events n JOIN raw_events r ON r.receipt_id=n.first_receipt_id WHERE n.run_id=? AND n.source_id=? AND json_extract(n.event_json,'$.event_type') IN ('plant_feedback','sensor_observation') ORDER BY julianday(n.source_timestamp_utc) DESC LIMIT 1", (run_id, source)).fetchone()
                if row is None:
                    items.append({'source_id':source, 'state':'unavailable', 'age_seconds':None, 'sample':None})
                    continue
                event = json.loads(row['event_json'])
                signed_age = (now - utc_time(event['source_timestamp_utc'])).total_seconds()
                age = max(0, signed_age)
                quality = event['payload'].get('quality', 'not_applicable')
                state = 'clock_skew' if signed_age < -1 else 'unavailable' if age >= 10 else 'stale' if age >= 3 else 'unreliable' if quality in ('bad', 'uncertain') else 'fresh'
                items.append({'source_id':source, 'state':state, 'age_seconds':round(age, 3),
                              'sample':event, 'receipt_id':row['first_receipt_id'], 'received_at_utc':row['received_at_utc']})
        return jsonify(run_id=run_id, checked_at_utc=now.isoformat(), items=items,
                       policy='Freshness uses original source UTC time: stale at 3 seconds, unavailable at 10; proposal for team review')

    return app


def main():
    server = make_server('127.0.0.1', int(os.environ.get('MVP_API_PORT', '5002')), create_app(), threaded=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
