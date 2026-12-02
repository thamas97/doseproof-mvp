"""Operator desk & live threat scenario console (Layer 1) on 127.0.0.1:5000.

Educational simulation only. Security controls preserved:
  * named login checked against salted hashes (plant/desk_users.py)
  * random session secret per start (never committed)
  * CSRF token on every authenticated desk form post
  * session cookie HttpOnly + SameSite=Strict; bound to loopback only

When MVP_DEMO_MODE=1 is explicitly enabled on loopback for a live presentation,
the Operator Desk also serves the 1-click Live Threat Scenario Console at /scenarios
and loopback JSON control routes (/api/scenarios/status, /api/scenarios/run) so the
presenter can execute and reset all 4 defense-evasion scenarios cleanly without
breaking the authenticated two-person approval workflow.
"""

from __future__ import annotations

import os
import secrets
from typing import Callable

from flask import Flask, abort, jsonify, redirect, render_template_string, request, session, url_for

from plant.desk import Desk, DeskError
from plant.desk_users import USERS, authenticate

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>DoseProof Operator Desk · Plant Control</title>
<style>
 :root{--bg:#080d14;--surface:#0f1722;--card:#141e2c;--border:#233144;--text:#e6edf5;--muted:#8b9db3;
  --accent:#38bdf8;--ok:#10b981;--warn:#f59e0b;--crit:#ef4444;--mono:"JetBrains Mono","Cascadia Code",ui-monospace,monospace;}
 *{box-sizing:border-box}
 body{font-family:"Inter","Segoe UI",system-ui,sans-serif;margin:0;padding:20px 24px 36px;background:var(--bg);color:var(--text);line-height:1.45}
 .wrap{max-width:1180px;margin:0 auto}
 .topbar{display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;padding:12px 16px;
  background:var(--surface);border:1px solid var(--border);border-radius:8px;margin-bottom:16px}
 .brand{display:flex;align-items:center;gap:10px;font-weight:700;letter-spacing:.03em}
 .brand-tag{font-family:var(--mono);font-size:11px;padding:2px 7px;border-radius:4px;background:#1a2636;color:var(--accent);border:1px solid var(--border)}
 .nav-links{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
 .nav-link{color:var(--text);text-decoration:none;font-size:13px;padding:6px 11px;border-radius:6px;border:1px solid var(--border);background:var(--card)}
 .nav-link:hover{border-color:var(--accent);color:var(--accent)}
 .nav-link.active{background:#122538;border-color:var(--accent);color:var(--accent)}
 .banner{background:#1b170b;border:1px solid #594314;color:#f5d58c;padding:8px 14px;margin-bottom:16px;border-radius:6px;font-size:13px}
 .panel{background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:16px 18px;margin-bottom:16px}
 h2,h3{margin:0 0 10px;font-size:16px;letter-spacing:-.01em}
 .steps{display:flex;gap:10px;flex-wrap:wrap;margin:12px 0 16px}
 .step{flex:1 1 220px;background:var(--card);border:1px solid var(--border);border-radius:6px;padding:10px 12px;font-size:13px;color:var(--muted)}
 .step b{color:var(--text)}
 .step.active{background:#0e2521;border-color:var(--ok);color:#d1fae5}
 table{border-collapse:collapse;width:100%;margin:10px 0;font-size:13px}
 td,th{border:1px solid var(--border);padding:8px 10px;text-align:left}
 th{background:#121b28;color:var(--muted);font-weight:600;font-size:12px;text-transform:uppercase;letter-spacing:.04em}
 td{font-family:var(--mono);font-size:12.5px}
 .msg{padding:10px 14px;margin:0 0 14px;border-radius:6px;font-size:13px;border:1px solid var(--border)}
 .ok{background:#0b231d;border-color:#155e49;color:#a7f3d0}
 .err{background:#2a1115;border-color:#7f1d1d;color:#fecaca}
 form.inline{display:inline}
 button{padding:7px 13px;cursor:pointer;border-radius:6px;border:1px solid var(--border);background:#1a2636;color:var(--text);font-size:13px;font-weight:500}
 button:hover{border-color:var(--accent);background:#203044}
 button.primary{background:#0369a1;border-color:#0284c7;color:#fff}
 button.primary:hover{background:#0284c7}
 button.danger{background:#7f1d1d;border-color:#dc2626;color:#fee2e2}
 button.danger:hover{background:#991b1b}
 button.success{background:#065f46;border-color:#10b981;color:#ecfdf5}
 button.success:hover{background:#047857}
 input,select{background:var(--card);color:var(--text);border:1px solid var(--border);border-radius:6px;padding:6px 10px;font-size:13px}
 .muted{color:var(--muted);font-size:12.5px}
 .mono{font-family:var(--mono)}
 .btn-row{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0}
 .scenario-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:12px;margin-top:12px}
 .sc-card{background:var(--card);border:1px solid var(--border);border-radius:8px;padding:14px;display:flex;flex-direction:column;justify-content:space-between;gap:10px}
 .sc-card.active-threat{border-color:var(--crit);background:#1c1116}
 .sc-head{display:flex;justify-content:space-between;align-items:center;gap:8px}
 .badge{font-family:var(--mono);font-size:11px;padding:2px 7px;border-radius:4px;font-weight:700}
 .b-crit{background:#450a0a;color:#fca5a5;border:1px solid #991b1b}
 .b-ok{background:#064e3b;color:#6ee7b7;border:1px solid #047857}
 .b-info{background:#0c2a42;color:#7dd3fc;border:1px solid #0369a1}
 .contrast{font-size:12px;border-top:1px solid var(--border);padding-top:8px;display:flex;flex-direction:column;gap:4px}
 .contrast span b{font-weight:600}
 .fuxa-note{color:#fbbf24}
 .dp-note{color:#34d399}
 .kpi-strip{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:10px;margin:10px 0}
 .kpi{background:var(--card);border:1px solid var(--border);border-radius:6px;padding:10px 12px}
 .kpi .k{font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
 .kpi .v{font-family:var(--mono);font-size:18px;font-weight:700;margin-top:2px}
</style></head><body><div class="wrap">
<div class="topbar">
  <div class="brand">
    <span>DOSEPROOF // PLANT OPERATOR DESK</span>
    <span class="brand-tag">LAYER 1 · PORT 5000</span>
  </div>
  <div class="nav-links">
    <a class="nav-link {{ 'active' if nav == 'desk' else '' }}" href="{{ url_for('index') }}">Operator Desk</a>
    {% if demo_mode %}
    <a class="nav-link {{ 'active' if nav == 'scenarios' else '' }}" href="{{ url_for('scenarios_page') }}">Live Threat Console</a>
    {% endif %}
    <a class="nav-link" href="http://127.0.0.1:1881" target="_blank" rel="noopener">FUXA SCADA (:1881)</a>
    <a class="nav-link" href="http://127.0.0.1:5002" target="_blank" rel="noopener">DoseProof SOC (:5002)</a>
  </div>
</div>
<div class="banner"><b>Educational OT Security Simulation.</b> Operates the modeled water plant &amp; Modbus observer (127.0.0.1:1502). DoseProof SOC (:5002) remains strictly passive and read-only.</div>
{% if user %}
 <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px">
  <span>Signed in as <b>{{ user.display_name }}</b> <span class="badge b-info">{{ user.role }}</span></span>
  <form class="inline" method="post" action="{{ url_for('logout') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><button>Sign out</button></form>
 </div>
{% endif %}
{% if message %}<div class="msg {{ 'err' if error else 'ok' }}">{{ message }}</div>{% endif %}
{{ body|safe }}
</div></body></html>"""

LOGIN = """<div class="panel" style="max-width:460px">
<h2>Operator desk sign-in</h2>
<p class="muted">Select an operator role for two-person change control (Emmanuel requests · Thabani approves · Tranos executes).</p>
<form method="post"><input type="hidden" name="csrf" value="{{ csrf }}">
<p><label>User<br><select name="user_id" style="width:100%;margin-top:4px">{% for u in users %}<option value="{{ u.user_id }}">{{ u.display_name }} ({{ u.role }})</option>{% endfor %}</select></label></p>
<p><label>Password<br><input type="password" name="password" autocomplete="current-password" style="width:100%;margin-top:4px"></label></p>
<button class="primary">Sign in</button></form>
{% if demo_mode %}
<hr style="border:0;border-top:1px solid var(--border);margin:16px 0">
<p class="muted">Presenting live? Open the 1-click <a href="{{ url_for('scenarios_page') }}" style="color:var(--accent)">Live Threat Console</a> to execute and reset all 4 defense-evasion scenarios directly.</p>
{% endif %}
</div>"""

HOME = """<div class="steps" aria-label="Two-person approval workflow">
 <div class="step {{ 'active' if user.role == 'requester' else '' }}"><b>1. Ask</b> · Emmanuel requests a new chlorine rate.</div>
 <div class="step {{ 'active' if user.role == 'approver' else '' }}"><b>2. Approve</b> · Thabani checks and approves the matching request.</div>
 <div class="step {{ 'active' if user.role == 'operator' else '' }}"><b>3. Send</b> · Tranos (or Emmanuel) sends the approved setting to the pump controller.</div>
</div>
<div class="panel">
<h3>Plant now (step {{ s.sim_step }})</h3>
{% if run %}<p class="mono muted">{{ run[0] }} · {{ 'Paused' if run[1] else 'Running' }}{% if sc and sc.active_threat %} · <span class="badge b-crit">ACTIVE: {{ sc.active_threat }}</span>{% endif %}</p>{% endif %}
{% if run and user.role == 'operator' %}
<form method="post" action="{{ url_for('control_run') }}" class="btn-row">
 <input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="run_id" value="{{ run[0] }}">
 <button name="action" value="pause">Pause</button><button name="action" value="resume">Resume</button>
 <button name="action" value="reset">Reset to new paused run</button>
 {% if lab_mode %}
 <button name="action" value="stop-pump">Lab: stop pump</button>
 <button name="action" value="suppress-a">Lab: suppress Sensor A</button>
 {% endif %}
</form>
{% endif %}
<table><tr>
 <th title="How much water is flowing through the pipe every second">Flow L/s</th>
 <th title="The chlorine rate an operator asked for">Requested feed mg/s</th>
 <th title="The setting the pump controller agreed to use">Accepted feed mg/s</th>
 <th title="How much chlorine the pump is really putting into the water (0 if stopped)">Actual delivery mg/s</th>
 <th title="Whether the dosing pump is running or stopped">Pump</th>
 <th title="Chlorine level in the modeled water (changes after a 4-second delay)">Modeled residual mg/L</th>
</tr>
<tr><td>{{ '%.2f'|format(s.flow_l_s) }}</td><td>{{ '%.2f'|format(s.requested_feed_mg_s) }}</td><td>{{ '%.2f'|format(s.accepted_feed_mg_s) }}</td>
<td>{{ '%.2f'|format(s.actual_delivery_mg_s) }}</td><td>{{ 'running' if s.pump_running else 'stopped' }}</td><td>{{ '%.4f'|format(s.modeled_residual_mg_l) }}</td></tr></table>
<p class="muted">Accepted feed is what the controller promised; actual delivery is what really comes out of the pump; water chlorine changes after a 4-second delay.</p>
</div>
{% if user.role == 'operator' and has_scenarios and (lab_mode or demo_mode) %}
<div class="panel">
  <div class="sc-head">
    <h3>Live 4-Threat Defense Evasion Controls</h3>
    <form class="inline" method="post" action="{{ url_for('run_scenario_form') }}">
      <input type="hidden" name="csrf" value="{{ csrf }}">
      <button class="success" name="scenario" value="BASELINE">Reset to Green Baseline</button>
    </form>
  </div>
  <div class="btn-row">
    <form class="inline" method="post" action="{{ url_for('run_scenario_form') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><button class="danger" name="scenario" value="THREAT-01">Run THREAT-01 · Insider + Silence A</button></form>
    <form class="inline" method="post" action="{{ url_for('run_scenario_form') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><button class="danger" name="scenario" value="THREAT-02">Run THREAT-02 · Silent 50% Delivery Cut</button></form>
    <form class="inline" method="post" action="{{ url_for('run_scenario_form') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><button class="danger" name="scenario" value="THREAT-03">Run THREAT-03 · Spoof A (5.00 mg/L Good)</button></form>
    <form class="inline" method="post" action="{{ url_for('run_scenario_form') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><button class="danger" name="scenario" value="THREAT-04">Run THREAT-04 · Silent PLC Write (24 mg/s)</button></form>
  </div>
</div>
{% endif %}
{% if user.role == 'operator' %}
<div class="panel">
{% if lab_mode %}
<h3>Lab only · Unapproved change</h3>
<form method="post" action="{{ url_for('execute_lab') }}"><input type="hidden" name="csrf" value="{{ csrf }}">
 <label>Feed (mg/s) <input name="requested_feed_mg_s" size="6" value="20" required></label>
 <label>Reason <input name="reason" maxlength="1000" required></label>
 <button>Execute labelled lab-unapproved change</button>
</form>
{% else %}<p class="muted">Lab-unapproved path is disabled.</p>{% endif %}
</div>
{% endif %}
{% if user.role == 'requester' %}
<div class="panel">
<h3>New dose request</h3>
<form method="post" action="{{ url_for('create_request') }}"><input type="hidden" name="csrf" value="{{ csrf }}">
 Equipment <b>dosing-pump-1</b>, chemical <b>sodium-hypochlorite</b>, feed
 <input name="requested_feed_mg_s" size="6" value="20"> mg/s <button class="primary">Submit request</button></form>
</div>
{% endif %}
<div class="panel">
<h3>Requests</h3>
<table><tr><th>Request</th><th>Requested by</th><th>Feed mg/s</th><th>Status</th><th>Approval</th><th>Command / acknowledgement</th><th>Action</th></tr>
{% for r in reqs %}<tr>
<td>{{ r.request_id }}<br><span class="muted">{{ r.change_id }}</span></td><td>{{ r.actor_id }}</td><td>{{ r.requested_feed_mg_s }}</td><td><b>{{ r.status }}</b></td>
<td>{% if r.approval %}{{ r.approval.approver_id }}<br><span class="muted">until {{ r.approval.expires_at_utc }}</span>{% endif %}</td>
<td>{% if r.command %}{{ r.command.command_id }} by {{ r.command.actor_id }}{% endif %}
    {% if r.acknowledgement %}<br>ack: accepted={{ r.acknowledgement.accepted }}, accepted feed {{ r.acknowledgement.accepted_feed_mg_s }}{% endif %}</td>
<td>{% if r.status == 'requested' and user.role == 'approver' %}
  <form class="inline" method="post" action="{{ url_for('approve', request_id=r.request_id) }}"><input type="hidden" name="csrf" value="{{ csrf }}"><button class="primary">Approve</button></form>
{% elif r.status == 'approved' and user.role in ('requester','operator') %}
  <form class="inline" method="post" action="{{ url_for('execute', request_id=r.request_id) }}"><input type="hidden" name="csrf" value="{{ csrf }}"><button class="primary">Execute</button></form>
{% endif %}</td></tr>{% else %}<tr><td colspan="7" class="muted">No requests yet.</td></tr>{% endfor %}
</table></div>"""

SCENARIOS_CONSOLE = """<div class="panel">
  <div class="sc-head">
    <div>
      <h2>Live 4-Threat Defense Evasion Console</h2>
      <p class="muted" style="margin:2px 0 0">Executes live attacks directly on the running plant model &amp; Modbus observer (:1502). Watch FUXA (:1881) fail to catch the evasion while DoseProof SOC (:5002) exposes it in real time.</p>
    </div>
    <form method="post" action="{{ url_for('scenarios_run_demo') }}">
      <button class="success" name="scenario" value="BASELINE">Reset to Green Baseline</button>
    </form>
  </div>
  <div class="kpi-strip">
    <div class="kpi"><div class="k">Active Run</div><div class="v" style="font-size:13px">{{ sc.run_id }}</div></div>
    <div class="kpi"><div class="k">Active Threat</div><div class="v" style="color:{{ '#ef4444' if sc.active_threat else '#10b981' }}">{{ sc.active_threat or 'BASELINE' }}</div></div>
    <div class="kpi"><div class="k">Accepted Feed</div><div class="v">{{ '%.2f'|format(sc.plant_state.accepted_feed_mg_s) }} mg/s</div></div>
    <div class="kpi"><div class="k">Actual Delivery</div><div class="v">{{ '%.2f'|format(sc.plant_state.actual_delivery_mg_s) }} mg/s</div></div>
    <div class="kpi"><div class="k">Modeled Residual</div><div class="v">{{ '%.3f'|format(sc.plant_state.modeled_residual_mg_l) }} mg/L</div></div>
    <div class="kpi"><div class="k">Sensor A Mode</div><div class="v" style="font-size:14px">{{ 'SUPPRESSED' if sc.plant_state.sensor_a_suppressed else ('SPOOF %.2f' % sc.plant_state.sensor_a_spoof_mg_l if sc.plant_state.sensor_a_spoof_mg_l is not none else 'LIVE') }}</div></div>
  </div>
  {% if sc.message %}<p class="mono muted" style="margin:6px 0 0">{{ sc.message }}</p>{% endif %}
</div>
<div class="scenario-grid">
  {% for item in sc.catalog if item.id != 'BASELINE' %}
  <div class="sc-card {{ 'active-threat' if sc.active_threat == item.id else '' }}">
    <div>
      <div class="sc-head">
        <span class="badge {{ 'b-crit' if sc.active_threat == item.id else 'b-info' }}">{{ item.id }}</span>
        <span class="mono muted" style="font-size:11px">{{ item.mitre_ics|join(' · ') }}</span>
      </div>
      <h3 style="margin-top:8px;font-size:15px">{{ item.title }}</h3>
      <p class="muted" style="margin:0 0 8px">{{ item.short }}</p>
      <div class="contrast">
        <span class="fuxa-note"><b>FUXA (:1881):</b> {{ item.fuxa_effect }}</span>
        <span class="dp-note"><b>DoseProof (:5002):</b> {{ item.doseproof_effect }}</span>
      </div>
    </div>
    <form method="post" action="{{ url_for('scenarios_run_demo') }}">
      <button class="danger" style="width:100%" name="scenario" value="{{ item.id }}">Execute {{ item.id }} Live</button>
    </form>
  </div>
  {% endfor %}
</div>"""


def create_desk_app(
    desk: Desk,
    plant_state: Callable[[], object],
    *,
    control=None,
    run_state=None,
    run_scenario=None,
    scenario_status=None,
) -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=secrets.token_hex(32),  # new random key every start; never stored
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
    )

    def demo_mode_enabled() -> bool:
        return os.environ.get("MVP_DEMO_MODE") == "1"

    def is_loopback() -> bool:
        return request.remote_addr in ("127.0.0.1", "::1", None)

    def csrf_token() -> str:
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return session["csrf"]

    @app.before_request
    def check_csrf():
        if request.method == "POST":
            # Allow loopback presenter scenario trigger ONLY when MVP_DEMO_MODE=1 is explicitly enabled.
            if request.path in ("/api/scenarios/run", "/scenarios/run") and demo_mode_enabled() and is_loopback():
                return
            sent = request.form.get("csrf", "")
            if not sent or not secrets.compare_digest(sent, session.get("csrf", "")):
                abort(400, "Missing or invalid form token.")

    def current_user():
        return USERS.get(session.get("user_id", ""))

    def render(body_template: str, message=None, error=False, nav="desk", **ctx):
        demo = demo_mode_enabled() and run_scenario is not None
        body = render_template_string(
            body_template,
            csrf=csrf_token(),
            user=current_user(),
            demo_mode=demo,
            has_scenarios=run_scenario is not None,
            **ctx,
        )
        return render_template_string(
            PAGE,
            body=body,
            user=current_user(),
            csrf=csrf_token(),
            message=message,
            error=error,
            nav=nav,
            demo_mode=demo,
        )

    def home_page(message=None, error=False):
        with desk._lock:
            reqs = sorted(desk.requests.values(), key=lambda r: r.created_at, reverse=True)
        sc = scenario_status() if scenario_status else None
        return render(
            HOME,
            message,
            error,
            nav="desk",
            s=plant_state(),
            reqs=reqs,
            run=run_state() if run_state else None,
            lab_mode=desk.lab_mode,
            sc=sc,
        )

    @app.route("/", methods=["GET"])
    def index():
        if not current_user():
            return redirect(url_for("login"))
        return home_page(session.pop("flash", None), session.pop("flash_error", False))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            user = authenticate(request.form.get("user_id", ""), request.form.get("password", ""))
            if user is None:
                return render(LOGIN, "Sign-in failed.", True, users=USERS.values()), 401
            session.clear()
            session["user_id"] = user.user_id
            return redirect(url_for("index"))
        return render(LOGIN, users=USERS.values())

    @app.route("/logout", methods=["POST"])
    def logout():
        session.clear()
        return redirect(url_for("login"))

    def act(action):
        user = current_user()
        if user is None:
            return redirect(url_for("login"))
        try:
            session["flash"] = action(user)
            session["flash_error"] = False
        except DeskError as exc:
            session["flash"] = str(exc)
            session["flash_error"] = True
        return redirect(url_for("index"))

    @app.route("/requests", methods=["POST"])
    def create_request():
        return act(lambda u: f"Request {desk.create_request(u, request.form.get('requested_feed_mg_s')).request_id} recorded.")

    @app.route("/requests/<request_id>/approve", methods=["POST"])
    def approve(request_id):
        return act(lambda u: f"Request {desk.approve(u, request_id).request_id} approved.")

    @app.route("/requests/<request_id>/execute", methods=["POST"])
    def execute(request_id):
        return act(lambda u: f"Command sent; status: {desk.execute(u, request_id).status}.")

    @app.post('/simulation/control')
    def control_run():
        if control is None:
            abort(404)
        return act(lambda u: control(u, request.form.get('action', ''), request.form.get('run_id')))

    @app.post('/simulation/lab-unapproved')
    def execute_lab():
        return act(lambda u: f"Lab command {desk.execute_lab(u, request.form.get('requested_feed_mg_s'), request.form.get('reason', ''))} recorded.")

    @app.post('/simulation/scenario')
    def run_scenario_form():
        if run_scenario is None:
            abort(404)
        def _do(user):
            if user.role != 'operator':
                raise DeskError('Only the operator can execute live threat scenarios.')
            if not (desk.lab_mode or demo_mode_enabled()):
                raise DeskError('Enable local lab or demo mode before executing threat scenarios.')
            res = run_scenario(request.form.get('scenario', ''), actor_id=user.user_id)
            return f"{res['scenario']} ({res['run_id']}): {res['message']}"
        return act(_do)

    @app.get('/scenarios')
    def scenarios_page():
        if run_scenario is None or scenario_status is None or not demo_mode_enabled() or not is_loopback():
            abort(404)
        return render(
            SCENARIOS_CONSOLE,
            session.pop("sc_flash", None),
            session.pop("sc_error", False),
            nav="scenarios",
            sc=scenario_status(),
        )

    @app.post('/scenarios/run')
    def scenarios_run_demo():
        if run_scenario is None or not demo_mode_enabled() or not is_loopback():
            abort(404)
        try:
            res = run_scenario(request.form.get('scenario', ''), actor_id='tranos')
            session["sc_flash"] = f"{res['scenario']} executed on run {res['run_id']}: {res['message']}"
            session["sc_error"] = False
        except DeskError as exc:
            session["sc_flash"] = str(exc)
            session["sc_error"] = True
        return redirect(url_for("scenarios_page"))

    @app.get('/api/scenarios/status')
    def api_scenarios_status():
        if scenario_status is None or not (demo_mode_enabled() or current_user()) or not is_loopback():
            abort(404)
        return jsonify(scenario_status())

    @app.post('/api/scenarios/run')
    def api_scenarios_run():
        if run_scenario is None or not demo_mode_enabled() or not is_loopback():
            abort(404)
        payload = request.get_json(silent=True) or {}
        scenario_id = payload.get('scenario') or request.form.get('scenario') or ''
        try:
            result = run_scenario(scenario_id, actor_id='tranos')
        except DeskError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(result)

    return app
