"""Real headless Chromium browser E2E checks for the 4-tab SOC Dashboard and Operator Desk."""
import asyncio
import threading
import time

import pytest
from werkzeug.serving import make_server

from monitor.api_app import create_app as api_app
from monitor.collector_app import create_app as collector_app
from plant.app import Plant
from plant.config import ServiceSettings
from plant.desk_users import USERS, set_password
from plant.desk_web import create_desk_app
from tests.support import free_port

sync_playwright = pytest.importorskip('playwright.sync_api').sync_playwright


def _start_wsgi(app, port):
    server = make_server('127.0.0.1', port, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _stop_wsgi(server, thread):
    server.shutdown()
    server.server_close()
    thread.join(timeout=4)


def test_evidence_dashboard_renders_live_charts_assurance_pause_and_mobile_layout(tmp_path):
    db = tmp_path / 'ui.db'
    collector = collector_app(db)
    api = api_app(db)
    api_port = free_port()
    api_server, api_thread = _start_wsgi(api, api_port)

    client = collector.test_client()
    controller_port = free_port()
    settings = ServiceSettings('127.0.0.1', 0, controller_port, 0, 'http://127.0.0.1:9/none', tmp_path / 'evidence')
    plant = Plant('run-browser-e2e', settings=settings)
    loop = asyncio.new_event_loop()
    ctrl_task = loop.create_task(plant.controller.serve())
    ctrl_thread = threading.Thread(target=loop.run_forever, daemon=True)
    ctrl_thread.start()
    time.sleep(0.35)
    try:
        plant.tick()
        req = plant.desk.create_request(USERS['emmanuel'], 20.0)
        plant.desk.approve(USERS['thabani'], req.request_id)
        plant.desk.execute(USERS['tranos'], req.request_id)
        for _ in range(8):
            plant.tick()
        raw_lines = plant.publisher.jsonl_path.read_text(encoding='utf-8').splitlines()
        for line in raw_lines:
            res = client.post('/intake/events', data=line.encode('utf-8'), content_type='application/json')
            assert res.status_code == 201, res.json

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={'width': 1440, 'height': 900})
                console_errors = []
                page_errors = []
                api_calls = []
                page.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
                page.on('pageerror', lambda e: page_errors.append(str(e)))
                page.on('request', lambda r: api_calls.append(r.url) if '/api/' in r.url else None)

                page.goto(f'http://127.0.0.1:{api_port}/', wait_until='networkidle')
                page.wait_for_function("() => document.querySelectorAll('#chart-residual svg').length === 1")
                page.wait_for_function("() => document.querySelectorAll('#changes details.change-card').length === 1")
                page.wait_for_function("() => document.querySelectorAll('#assurance details.change-card').length === 1")

                # Verify single-request /api/summary polling is used
                assert any('/api/summary' in url for url in api_calls)
                assert not any('/api/runs' in url for url in api_calls)

                # Verify zero full-page vertical scroll across all 4 tabs on 1440x900 desktop
                for tab in ('overview', 'threats', 'assurance', 'logs'):
                    page.click(f'#tab-btn-{tab}')
                    page.wait_for_timeout(80)
                    v_overflow = page.evaluate('() => document.documentElement.scrollHeight - window.innerHeight')
                    assert v_overflow <= 2, f'Desktop vertical page scroll on tab {tab}: {v_overflow}px'

                # Verify Tab 03 Assurance & MITRE Matrix
                page.click('#tab-btn-assurance')
                for chart_id in ('chart-residual', 'chart-delta', 'chart-flow', 'chart-delivery'):
                    assert page.locator(f'#{chart_id} svg').count() == 1
                assert 'PASS' in page.locator('#changes').inner_text()
                assert 'PASS' in page.locator('#assurance').inner_text()
                assert 'T0848' in page.locator('#mitre-matrix').inner_text()

                # Verify Tab 04 Event Logs filtering + Immutable Raw Receipt Drawer
                page.click('#tab-btn-logs')
                page.select_option('#filter-type', 'command')
                page.wait_for_function("() => document.querySelectorAll('#events tr').length === 1 && document.querySelector('#events').innerText.includes('command')")
                page.click('#filter-clear')
                page.wait_for_function("() => document.querySelectorAll('#events tr').length > 3")

                page.locator('#events button.link-btn').first.click()
                page.wait_for_function("() => document.querySelector('#receipt').textContent.includes('original_body_base64')")
                assert 'SHA-256' in page.locator('#receipt-summary').inner_text()

                # Emit pause heartbeat and verify SIMULATION PAUSED posture banner
                time.sleep(0.02)
                plant._control_run(USERS['tranos'], 'pause', plant.run_id)
                hb_line = plant.publisher.jsonl_path.read_text(encoding='utf-8').splitlines()[-1]
                assert client.post('/intake/events', data=hb_line.encode('utf-8'), content_type='application/json').status_code == 201
                page.wait_for_function("() => document.querySelector('#global-status').textContent === 'SIMULATION PAUSED'", timeout=6000)

                # Verify mobile layout has zero horizontal overflow across tabs
                page.set_viewport_size({'width': 390, 'height': 844})
                for tab in ('overview', 'threats', 'assurance', 'logs'):
                    page.click(f'#tab-btn-{tab}')
                    page.wait_for_timeout(120)
                    overflow = page.evaluate('() => document.documentElement.scrollWidth - window.innerWidth')
                    assert overflow <= 0, f'Mobile horizontal overflow on tab {tab}: {overflow}px'

                assert console_errors == [], f'Console errors: {console_errors}'
                assert page_errors == [], f'Page errors: {page_errors}'
            finally:
                browser.close()
    finally:
        loop.call_soon_threadsafe(ctrl_task.cancel)
        loop.call_soon_threadsafe(loop.stop)
        ctrl_thread.join(timeout=3)
        loop.close()
        plant.publisher.close()
        for pub in plant.replay_publishers:
            pub.close()
        _stop_wsgi(api_server, api_thread)
        collector.extensions['close_store']()


def test_operator_desk_browser_login_two_person_approval_and_pause(tmp_path, monkeypatch):
    users_file = tmp_path / '.env.desk-users.json'
    set_password('emmanuel', 'emmanuel-test-pw', users_file)
    set_password('thabani', 'thabani-test-pw', users_file)
    set_password('tranos', 'tranos-test-pw', users_file)
    monkeypatch.setenv('MVP_DESK_USERS_FILE', str(users_file))

    controller_port = free_port()
    desk_port = free_port()
    settings = ServiceSettings('127.0.0.1', 0, controller_port, desk_port, 'http://127.0.0.1:9/none', tmp_path / 'evidence')
    plant = Plant('run-desk-ui', settings=settings)
    desk_app = create_desk_app(
        plant.desk,
        plant.model.state,
        control=plant._control_run,
        run_state=lambda: (plant.run_id, plant.paused),
        run_scenario=plant.run_scenario,
        scenario_status=plant.scenario_status,
    )
    desk_server, desk_thread = _start_wsgi(desk_app, desk_port)
    loop = asyncio.new_event_loop()
    ctrl_task = loop.create_task(plant.controller.serve())
    ctrl_thread = threading.Thread(target=loop.run_forever, daemon=True)
    ctrl_thread.start()
    time.sleep(0.35)
    try:
        base = f'http://127.0.0.1:{desk_port}'
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={'width': 1280, 'height': 900})
                page_errors = []
                page.on('pageerror', lambda e: page_errors.append(str(e)))

                # 1. Emmanuel logs in and requests 20 mg/s
                page.goto(base + '/login', wait_until='networkidle')
                page.select_option('select[name="user_id"]', 'emmanuel')
                page.fill('input[name="password"]', 'emmanuel-test-pw')
                page.click('button')
                page.wait_for_url(base + '/')
                assert '1. Ask' in page.content() and '2. Approve' in page.content() and '3. Send' in page.content()
                page.fill('input[name="requested_feed_mg_s"]', '20')
                page.click('form[action="/requests"] button')
                page.wait_for_load_state('networkidle')
                assert 'requested' in page.content()

                # 2. Switch to Thabani and approve
                page.click('form[action="/logout"] button')
                page.select_option('select[name="user_id"]', 'thabani')
                page.fill('input[name="password"]', 'thabani-test-pw')
                page.click('button')
                page.wait_for_url(base + '/')
                page.locator('form[action$="/approve"] button').first.click()
                page.wait_for_load_state('networkidle')
                assert 'approved' in page.content()

                # 3. Switch to Tranos, execute change, and test Pause
                page.click('form[action="/logout"] button')
                page.select_option('select[name="user_id"]', 'tranos')
                page.fill('input[name="password"]', 'tranos-test-pw')
                page.click('button')
                page.wait_for_url(base + '/')
                page.locator('form[action$="/execute"] button').first.click()
                page.wait_for_load_state('networkidle')
                assert 'acknowledged' in page.content()
                assert plant.model.accepted_feed_mg_s == 20.0

                page.locator('button[name="action"][value="pause"]').click()
                page.wait_for_load_state('networkidle')
                assert plant.paused is True
                assert page_errors == []
            finally:
                browser.close()
    finally:
        loop.call_soon_threadsafe(ctrl_task.cancel)
        loop.call_soon_threadsafe(loop.stop)
        ctrl_thread.join(timeout=3)
        loop.close()
        plant.publisher.close()
        for pub in plant.replay_publishers:
            pub.close()
        _stop_wsgi(desk_server, desk_thread)


def test_dashboard_escalation_and_disposition_workflow(tmp_path):
    """Exercise Threat 4 live detection + FUXA-vs-DoseProof Moat + Investigator Escalation UI in Chromium."""
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location('run_demo_scenarios', root / 'scripts' / 'run-demo-scenarios.py')
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)

    db = tmp_path / 'escalation-ui.db'
    collector = collector_app(db)
    api = api_app(db)
    c_port, a_port = free_port(), free_port()
    c_server, c_thread = _start_wsgi(collector, c_port)
    a_server, a_thread = _start_wsgi(api, a_port)
    try:
        demo.execute_choice(demo.CollectorClient(f'http://127.0.0.1:{c_port}/intake/events'), '4', delay=0.0)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={'width': 1440, 'height': 900})
                errs = []
                page.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
                page.on('pageerror', lambda e: errs.append(str(e)))

                page.goto(f'http://127.0.0.1:{a_port}/', wait_until='networkidle')
                page.wait_for_function("() => document.querySelector('#global-status').textContent.includes('THREAT-04')")
                assert 'EVASION-04' in page.locator('#alert-items').inner_text()
                assert 'EVASION EXPOSED' in page.locator('#dp-posture-pill').inner_text()

                # Jump to Tab 02 Threats, Evasion & Escalation
                page.click('#tab-btn-threats')
                page.wait_for_timeout(100)
                assert 'THREAT-04' in page.locator('#escalation-summary').inner_text()
                assert 'T0872' in page.locator('#escalation-summary').inner_text()

                # Fill investigator details and trigger 1-click escalation
                page.fill('#disp-investigator', 'Katekiso')
                page.fill('#disp-notes', 'Escalated concealed 15->26 mg/s change to Plant Manager.')
                page.click('#btn-escalate-now')

                page.wait_for_function("() => document.querySelector('#count-escalated').textContent === '1'")
                assert 'DISPOSITION: ESCALATED' in page.locator('#escalation-summary').inner_text()
                assert 'Katekiso' in page.locator('#disp-timeline').inner_text()

                # Switch back to Tab 01 and verify disposition badge synced into live alert stream
                page.click('#tab-btn-overview')
                assert 'DISPOSITION: ESCALATED' in page.locator('#alert-items').inner_text()

                # Verify mobile layout has zero horizontal overflow
                page.set_viewport_size({'width': 390, 'height': 844})
                page.wait_for_timeout(150)
                overflow = page.evaluate('() => document.documentElement.scrollWidth - window.innerWidth')
                assert overflow <= 0, f'Mobile overflow: {overflow}px'
                assert errs == [], f'Browser errors: {errs}'
            finally:
                browser.close()
    finally:
        _stop_wsgi(c_server, c_thread)
        _stop_wsgi(a_server, a_thread)
        collector.extensions['close_store']()
