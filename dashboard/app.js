/* DoseProof SOC/SIEM Console — Strict CSP, Read-Only (:5002 GET-only).
 * All DOM updates use safe DOM APIs (textContent / createElement / createElementNS).
 */
(function () {
  'use strict';

  const POLL_MS = 1500;
  const SVG_NS = 'http://www.w3.org/2000/svg';
  const DISP_STORAGE_KEY = 'doseproof_soc_dispositions_v2';

  const state = {
    activeTab: 'overview',
    polling: true,
    pollTimer: null,
    pinnedRunId: '',
    currentRunId: '',
    lastData: null,
    queueFilter: 'ALL',
    selectedCaseKey: null,
    lastCaseRunId: null,
    filterSource: '',
    filterType: '',
    filterSearch: '',
    selectedReceiptId: null,
    dispositions: loadDispositions(),
  };

  function $(id) {
    return document.getElementById(id);
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function svgEl(tag, attrs) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        node.setAttribute(k, String(v));
      }
    }
    return node;
  }

  function clear(node) {
    while (node && node.firstChild) node.removeChild(node.firstChild);
  }

  function loadDispositions() {
    try {
      const raw = window.sessionStorage.getItem(DISP_STORAGE_KEY);
      return raw ? JSON.parse(raw) : {};
    } catch (_err) {
      return {};
    }
  }

  function saveDispositions() {
    try {
      window.sessionStorage.setItem(DISP_STORAGE_KEY, JSON.stringify(state.dispositions));
    } catch (_err) {
      // Ignore storage quota errors in private sessions.
    }
  }

  function shortTime(iso) {
    if (!iso) return '—';
    const str = String(iso);
    const t = str.indexOf('T');
    return t >= 0 ? str.slice(t + 1, t + 9) + 'Z' : str;
  }

  function fmtNum(v, digits) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
    return Number(v).toFixed(digits);
  }

  // ==================== TAB NAVIGATION ====================
  function setActiveTab(tabName) {
    const valid = ['overview', 'threats', 'assurance', 'logs'];
    if (!valid.includes(tabName)) return;
    state.activeTab = tabName;
    document.querySelectorAll('#soc-tabs .tab-btn').forEach((btn) => {
      const active = btn.dataset.tab === tabName;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    document.querySelectorAll('.tab-panel').forEach((panel) => {
      const active = panel.dataset.tabPanel === tabName;
      panel.classList.toggle('active', active);
      panel.hidden = !active;
    });
  }

  // ==================== BUILD CASE LIST ====================
  function buildIncidentCases(data) {
    const cases = [];
    const runId = data.run_id || 'no-run';
    const soc = data.soc || {};
    const scenarios = soc.scenarios || [];

    for (const sc of scenarios) {
      if (sc.status === 'DETECTED' || sc.status === 'UNVERIFIED') {
        const key = `${runId}::${sc.code}`;
        cases.push({
          key,
          kind: 'THREAT',
          code: sc.code,
          evasionCode: sc.evasion_detected ? sc.evasion_code : null,
          title: `${sc.code} · ${sc.title}`,
          severity: sc.severity || 'CRITICAL',
          status: sc.status,
          reason: sc.reason,
          recordedAt: sc.recorded_at_utc,
          escalationTarget: sc.escalation_target,
          slaMinutes: sc.sla_minutes,
          mitreIcs: sc.mitre_ics || [],
          mitreEvasion: sc.mitre_evasion || [],
          fuxaBlindSpot: sc.fuxa_blind_spot,
          doseproofMoat: sc.doseproof_moat,
          whatNotProved: sc.what_it_does_not_prove,
          recommendedActions: sc.recommended_actions || [],
          evasionVerdict: sc.evasion_verdict,
          primaryVerdict: sc.primary_verdict,
          receipts: sc.supporting_records || [],
        });
      }
      if (sc.evasion_detected && sc.evasion_verdict) {
        const ev = sc.evasion_verdict;
        const key = `${runId}::${sc.evasion_code}`;
        cases.push({
          key,
          kind: 'EVASION',
          code: sc.evasion_code,
          pairsWith: sc.code,
          title: `${sc.evasion_code} · ${sc.evasion_title}`,
          severity: 'EVASION',
          status: ev.status || 'FAIL',
          reason: ev.reason,
          recordedAt: ev.recorded_at_utc,
          escalationTarget: sc.escalation_target,
          slaMinutes: sc.sla_minutes,
          mitreIcs: sc.mitre_evasion || [],
          mitreEvasion: sc.mitre_ics || [],
          fuxaBlindSpot: sc.fuxa_blind_spot,
          doseproofMoat: sc.doseproof_moat,
          whatNotProved: ev.scope || sc.what_it_does_not_prove,
          recommendedActions: sc.recommended_actions || [],
          evasionVerdict: ev,
          primaryVerdict: sc.primary_verdict,
          receipts: ev.supporting_records || sc.supporting_records || [],
        });
      }
    }
    return cases;
  }

  function getDisposition(caseKey) {
    return state.dispositions[caseKey] || {
      status: 'NEW',
      investigator: '',
      owner: '',
      notes: '',
      history: [],
    };
  }

  // ==================== HEADER & POSTURE ====================
  function renderHeader(data) {
    const soc = data.soc || {};
    const statusEl = $('global-status');
    const syncEl = $('sync-meta');
    const counts = (data.health && data.health.counts) || {};

    $('stat-raw').textContent = String(counts.raw_events || 0);
    $('stat-norm').textContent = String(counts.normalized_events || 0);
    $('stat-verdicts').textContent = String(counts.verdicts || 0);
    $('stat-errors').textContent = String(counts.validation_errors || 0);

    const activeCodes = soc.active_threat_codes || [];
    statusEl.className = 'posture-badge';
    if (data.simulation_paused) {
      statusEl.textContent = 'SIMULATION PAUSED';
      statusEl.classList.add('tone-warn');
    } else if (activeCodes.length > 0) {
      const label = activeCodes.join(' · ');
      const evCount = soc.active_evasion_count || 0;
      statusEl.textContent = evCount > 0
        ? `CRITICAL · ${label} + ${evCount} EVASION${evCount > 1 ? 'S' : ''}`
        : `CRITICAL · ${label} DETECTED`;
      statusEl.classList.add('tone-crit');
    } else if (data.run_id && (data.sources || []).some((s) => s.sample)) {
      statusEl.textContent = 'BASELINE CLEAR · 0 THREATS';
      statusEl.classList.add('tone-ok');
    } else {
      statusEl.textContent = 'WAITING FOR EVIDENCE';
      statusEl.classList.add('tone-muted');
    }

    const plantSrc = (data.sources || []).find((s) => s.source_id === 'plant-model');
    const stepText = plantSrc && plantSrc.sample ? `Step ${plantSrc.sample.sim_step}` : 'No steps';
    syncEl.textContent = `${stepText} · Sync ${shortTime(data.server_time_utc)}`;

    // Run selector
    const sel = $('run-select');
    const runs = data.runs || [];
    const desired = data.run_id || '';
    const existingOpts = Array.from(sel.options).map((o) => o.value);
    const nextOpts = runs.length ? runs.map((r) => r.run_id) : [''];
    if (existingOpts.join('|') !== nextOpts.join('|')) {
      clear(sel);
      if (!runs.length) {
        const opt = el('option', '', 'Waiting for captured events');
        opt.value = '';
        sel.appendChild(opt);
      } else {
        for (const r of runs) {
          const opt = el('option', '', `${r.run_id} (${r.event_count})`);
          opt.value = r.run_id;
          sel.appendChild(opt);
        }
      }
    }
    if (desired && Array.from(sel.options).some((o) => o.value === desired)) {
      sel.value = desired;
    }

    const qsRun = desired ? `run_id=${encodeURIComponent(desired)}&` : '';
    $('link-report-md').href = `/api/report?${qsRun}format=md`;
    $('link-report-json').href = `/api/report?${qsRun}format=json`;

    // Tab badges
    const threatCount = (soc.active_threat_count || 0) + (soc.active_evasion_count || 0);
    const tBadge = $('tab-threat-count');
    tBadge.hidden = threatCount === 0;
    tBadge.textContent = String(threatCount);

    const errCount = (data.errors || []).length;
    const eBadge = $('tab-error-count');
    eBadge.hidden = errCount === 0;
    eBadge.textContent = String(errCount);
  }

  // ==================== TAB 01: LIVE OVERVIEW ====================
  function renderThreatTiles(data) {
    const container = $('threat-tiles');
    clear(container);
    const scenarios = (data.soc && data.soc.scenarios) || [];
    const runId = data.run_id || 'no-run';

    for (const sc of scenarios) {
      const tile = el('button', 'threat-tile');
      tile.type = 'button';
      if (sc.status === 'DETECTED') tile.classList.add('is-crit');
      else if (sc.status === 'UNVERIFIED') tile.classList.add('is-warn');
      else if (sc.status === 'MONITORING') tile.classList.add('is-wait');

      const top = el('div', 'tile-top');
      top.appendChild(el('span', 'tile-code', sc.code));

      const pill = el('span', 'sev-pill');
      if (sc.status === 'DETECTED') {
        pill.classList.add('tone-crit');
        pill.textContent = sc.evasion_detected ? `CRITICAL + ${sc.evasion_code}` : 'CRITICAL · FAIL';
      } else if (sc.status === 'UNVERIFIED') {
        pill.classList.add('tone-warn');
        pill.textContent = 'HIGH · UNVERIFIED';
      } else if (sc.status === 'CLEAR') {
        pill.classList.add('tone-ok');
        pill.textContent = 'PASS · CLEAR';
      } else {
        pill.classList.add('tone-muted');
        pill.textContent = 'MONITORING';
      }
      top.appendChild(pill);

      const title = el('div', 'tile-title', sc.short_title || sc.title);
      const foot = el('div', 'tile-foot');
      const primaryTech = (sc.mitre_ics && sc.mitre_ics[0]) ? sc.mitre_ics[0].id : 'ICS';
      foot.appendChild(el('span', '', `MITRE ${primaryTech}`));
      foot.appendChild(el('span', '', sc.status === 'DETECTED' || sc.status === 'UNVERIFIED' ? 'Inspect ->' : 'Watching'));

      tile.appendChild(top);
      tile.appendChild(title);
      tile.appendChild(foot);
      tile.addEventListener('click', () => {
        if (sc.status === 'DETECTED' || sc.status === 'UNVERIFIED') {
          state.selectedCaseKey = `${runId}::${sc.code}`;
          if (state.lastData) renderEscalationTab(state.lastData, true);
        }
        setActiveTab('threats');
      });
      container.appendChild(tile);
    }
  }

  function renderMoatPanel(data) {
    const cmp = (data.soc && data.soc.fuxa_vs_doseproof) || {};
    const scadaPill = $('scada-posture-pill');
    const dpPill = $('dp-posture-pill');
    const headline = $('moat-headline');
    const tbody = $('moat-rows');
    const chips = $('fuxa-alarm-chips');

    scadaPill.className = `mini-pill tone-${cmp.scada_tone || 'muted'}`;
    scadaPill.textContent = `FUXA (:1881): ${cmp.scada_posture || 'WAITING'}`;

    dpPill.className = `mini-pill tone-${cmp.doseproof_tone || 'muted'}`;
    dpPill.textContent = `DOSEPROOF (:5002): ${cmp.doseproof_posture || 'STANDBY'}`;

    headline.textContent = cmp.moat_headline || 'Waiting for captured events.';
    headline.classList.toggle('is-alert', cmp.doseproof_tone === 'crit');

    clear(tbody);
    for (const row of cmp.rows || []) {
      const tr = el('tr', row.divergence ? 'row-diverge' : '');
      tr.appendChild(el('td', '', row.metric));
      tr.appendChild(el('td', '', row.fuxa_view));
      tr.appendChild(el('td', '', row.doseproof_view));
      tbody.appendChild(tr);
    }

    clear(chips);
    const alarms = cmp.fuxa_active_alarms || [];
    if (!alarms.length) {
      const hasThreat = (data.soc && data.soc.active_threat_count > 0);
      const chip = el('span', hasThreat ? 'sev-pill tone-warn' : 'sev-pill tone-ok',
        hasThreat ? '0 ACTIVE FUXA ALARMS — DEFENSE EVADED' : '0 ACTIVE ALARMS (BASELINE NORMAL)');
      chips.appendChild(chip);
    } else {
      for (const a of alarms) {
        const chip = el('span', a.misleading ? 'sev-pill tone-warn' : 'sev-pill tone-crit',
          `${a.name}${a.misleading ? ' (FALSE PANIC — SPOOFED)' : ''}`);
        chips.appendChild(chip);
      }
    }
  }

  function renderAlertStream(data, cases) {
    const container = $('alert-items');
    clear(container);
    $('alert-stream-count').textContent = `${cases.length} active`;

    if (!cases.length) {
      const hasData = Boolean(data.run_id && (data.sources || []).some((s) => s.sample));
      container.appendChild(el(
        'div',
        'empty-state',
        hasData ? 'All four threat checks and defense-evasion monitors are CLEAR on this run.' : 'Waiting for captured events.',
      ));
      return;
    }

    for (const item of cases) {
      const card = el('div', 'alert-item');
      if (item.kind === 'EVASION') card.classList.add('is-evasion');
      else if (item.status === 'UNVERIFIED') card.classList.add('is-warn');

      const top = el('div', 'alert-row-top');
      const badges = el('div', 'alert-badges');
      badges.appendChild(el('span', item.kind === 'EVASION' ? 'sev-pill tone-warn' : 'sev-pill tone-crit', item.code));
      if (item.mitreIcs && item.mitreIcs[0]) {
        badges.appendChild(el('span', 'sev-pill tone-info', item.mitreIcs[0].id));
      }
      const disp = getDisposition(item.key);
      if (disp.status && disp.status !== 'NEW') {
        badges.appendChild(el('span', 'sev-pill tone-ok', `DISPOSITION: ${disp.status}`));
      }
      top.appendChild(badges);
      top.appendChild(el('span', 'mono-meta', shortTime(item.recordedAt)));

      const msg = el('p', 'alert-msg', item.reason);
      const foot = el('div', 'alert-foot');
      foot.appendChild(el('span', '', `Route: ${item.escalationTarget || 'OT Security'} · SLA ${item.slaMinutes || 5}m`));

      const btns = el('div', 'alert-badges');
      const triageBtn = el('button', 'link-btn', 'Triage ->');
      triageBtn.type = 'button';
      triageBtn.addEventListener('click', () => {
        state.selectedCaseKey = item.key;
        renderEscalationTab(data, true);
        setActiveTab('threats');
      });
      btns.appendChild(triageBtn);

      if (item.receipts && item.receipts[0] && item.receipts[0].receipt_id) {
        const rid = item.receipts[0].receipt_id;
        const proofBtn = el('button', 'link-btn', 'Receipt');
        proofBtn.type = 'button';
        proofBtn.addEventListener('click', () => openReceipt(rid, true));
        btns.appendChild(proofBtn);
      }
      foot.appendChild(btns);

      card.appendChild(top);
      card.appendChild(msg);
      card.appendChild(foot);
      container.appendChild(card);
    }
  }

  function renderLiveReadoutsAndSources(data) {
    const srcMap = {};
    for (const s of data.sources || []) srcMap[s.source_id] = s;
    const p = srcMap['plant-model'] && srcMap['plant-model'].sample ? srcMap['plant-model'].sample.payload : null;
    const sa = srcMap['sensor-a'] && srcMap['sensor-a'].sample ? srcMap['sensor-a'].sample.payload : null;
    const sb = srcMap['sensor-b'] && srcMap['sensor-b'].sample ? srcMap['sensor-b'].sample.payload : null;
    const step = srcMap['plant-model'] && srcMap['plant-model'].sample ? srcMap['plant-model'].sample.sim_step : null;

    $('kpi-flow').textContent = p ? `${fmtNum(p.flow_l_s, 1)} L/s` : '—';
    $('kpi-accepted').textContent = p ? `${fmtNum(p.accepted_feed_mg_s, 1)} mg/s` : '—';
    $('kpi-delivery').textContent = p ? `${fmtNum(p.actual_delivery_mg_s, 1)} mg/s` : '—';
    $('kpi-model').textContent = p ? `${fmtNum(p.modeled_residual_mg_l, 3)}` : '—';
    $('kpi-sa').textContent = sa ? `${fmtNum(sa.value, 3)}` : '—';
    $('kpi-sb').textContent = sb ? `${fmtNum(sb.value, 3)}` : '—';
    $('health-step').textContent = step !== null ? `Step ${step}` : 'Step —';

    const list = $('source-health');
    clear(list);
    for (const s of data.sources || []) {
      const row = el('div', 'src-row');
      row.appendChild(el('span', 'src-name', s.source_id));
      let reading = 'No sample';
      if (s.sample) {
        const pl = s.sample.payload;
        if (s.source_id === 'plant-model') {
          reading = `step ${s.sample.sim_step} · ${pl.pump_running ? 'RUN' : 'STOP'} · ${fmtNum(pl.actual_delivery_mg_s, 1)} mg/s`;
        } else {
          reading = `step ${s.sample.sim_step} · ${fmtNum(pl.value, 3)} mg/L · q=${pl.quality}`;
        }
      }
      row.appendChild(el('span', 'src-val', reading));
      const badge = el('span', 'sev-pill');
      if (s.state === 'fresh') badge.classList.add('tone-ok');
      else if (s.state === 'stale' || s.state === 'unreliable') badge.classList.add('tone-warn');
      else badge.classList.add('tone-crit');
      badge.textContent = s.age_seconds !== null && s.age_seconds !== undefined
        ? `${s.state.toUpperCase()} (${s.age_seconds.toFixed(1)}s)`
        : s.state.toUpperCase();
      row.appendChild(badge);
      list.appendChild(row);
    }
  }

  // ==================== SVG TELEMETRY CHARTS ====================
  function buildSeries(chartEvents) {
    const steps = new Map();
    for (const row of chartEvents || []) {
      const ev = row.event;
      if (!ev || ev.sim_step === undefined || ev.sim_step === null) continue;
      const step = Number(ev.sim_step);
      if (!steps.has(step)) steps.set(step, { step });
      const rec = steps.get(step);
      if (ev.event_type === 'plant_feedback') {
        rec.model = Number(ev.payload.modeled_residual_mg_l);
        rec.flow = Number(ev.payload.flow_l_s);
        rec.accepted = ev.payload.accepted_feed_mg_s !== undefined ? Number(ev.payload.accepted_feed_mg_s) : null;
        rec.delivery = Number(ev.payload.actual_delivery_mg_s);
      } else if (ev.event_type === 'sensor_observation') {
        if (ev.source_id === 'sensor-a') rec.sa = Number(ev.payload.value);
        if (ev.source_id === 'sensor-b') rec.sb = Number(ev.payload.value);
      }
    }
    return Array.from(steps.values()).sort((a, b) => a.step - b.step).slice(-60);
  }

  function renderLineChart(containerId, series, lines, opts) {
    const host = $(containerId);
    if (!host) return;
    clear(host);
    const W = 520;
    const H = 148;
    const padL = 40;
    const padR = 14;
    const padT = 16;
    const padB = 22;
    const svg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: 'none', role: 'img', 'aria-label': opts.title || containerId });

    svg.appendChild(svgEl('rect', { x: 0, y: 0, width: W, height: H, fill: '#080d14', rx: 4 }));

    const vals = [];
    for (const pt of series) {
      for (const ln of lines) {
        const v = ln.get(pt);
        if (v !== null && v !== undefined && Number.isFinite(v)) vals.push(v);
      }
    }
    if (!series.length || !vals.length) {
      const txt = svgEl('text', { x: W / 2, y: H / 2, fill: '#6c8099', 'font-size': 11, 'font-family': 'monospace', 'text-anchor': 'middle' });
      txt.textContent = 'Waiting for saved telemetry samples…';
      svg.appendChild(txt);
      host.appendChild(svg);
      return;
    }

    let minY = opts.minY !== undefined ? Math.min(opts.minY, ...vals) : Math.min(...vals);
    let maxY = opts.maxY !== undefined ? Math.max(opts.maxY, ...vals) : Math.max(...vals);
    if (Math.abs(maxY - minY) < 0.02) {
      minY -= 0.05;
      maxY += 0.05;
    }
    const spanY = maxY - minY;
    minY -= spanY * 0.08;
    maxY += spanY * 0.08;

    const minX = series[0].step;
    const maxX = Math.max(series[series.length - 1].step, minX + 1);
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    const xOf = (s) => padL + ((s - minX) / (maxX - minX)) * plotW;
    const yOf = (v) => padT + plotH - ((v - minY) / (maxY - minY)) * plotH;

    // Subtle horizontal grid ticks (3 lines)
    for (let i = 0; i <= 2; i++) {
      const frac = i / 2;
      const v = minY + frac * (maxY - minY);
      const y = yOf(v);
      svg.appendChild(svgEl('line', { x1: padL, y1: y, x2: W - padR, y2: y, stroke: '#192434', 'stroke-width': 1 }));
      const lbl = svgEl('text', { x: padL - 5, y: y + 3, fill: '#6c8099', 'font-size': 9.5, 'font-family': 'monospace', 'text-anchor': 'end' });
      lbl.textContent = v.toFixed(opts.digits !== undefined ? opts.digits : 2);
      svg.appendChild(lbl);
    }

    // Optional tolerance band (for delta chart)
    if (opts.band) {
      const yTop = yOf(opts.band);
      const yBot = yOf(-opts.band);
      svg.appendChild(svgEl('rect', { x: padL, y: Math.min(yTop, yBot), width: plotW, height: Math.abs(yBot - yTop), fill: 'rgba(16,185,129,0.12)' }));
    }

    // Draw series paths (preserve gaps when samples are missing — never invent zeros!)
    for (const ln of lines) {
      let d = '';
      let penUp = true;
      for (const pt of series) {
        const v = ln.get(pt);
        if (v === null || v === undefined || !Number.isFinite(v)) {
          penUp = true;
          continue;
        }
        const x = xOf(pt.step).toFixed(1);
        const y = yOf(v).toFixed(1);
        d += penUp ? `M${x},${y}` : ` L${x},${y}`;
        penUp = false;
      }
      if (d) {
        const attrs = { d, fill: 'none', stroke: ln.color, 'stroke-width': ln.width || 1.8 };
        if (ln.dash) attrs['stroke-dasharray'] = ln.dash;
        svg.appendChild(svgEl('path', attrs));
      }
    }

    // Legend top-left
    let lx = padL + 4;
    for (const ln of lines) {
      svg.appendChild(svgEl('rect', { x: lx, y: 5, width: 10, height: 3, fill: ln.color }));
      const t = svgEl('text', { x: lx + 14, y: 9.5, fill: '#9fb0c5', 'font-size': 9.5, 'font-family': 'monospace' });
      t.textContent = ln.label;
      svg.appendChild(t);
      lx += 18 + ln.label.length * 6.2;
    }

    // X-axis endpoints
    const xStart = svgEl('text', { x: padL, y: H - 6, fill: '#6c8099', 'font-size': 9.5, 'font-family': 'monospace' });
    xStart.textContent = `step ${minX}`;
    svg.appendChild(xStart);
    const xEnd = svgEl('text', { x: W - padR, y: H - 6, fill: '#6c8099', 'font-size': 9.5, 'font-family': 'monospace', 'text-anchor': 'end' });
    xEnd.textContent = `step ${series[series.length - 1].step}`;
    svg.appendChild(xEnd);

    host.appendChild(svg);
  }

  function renderAllCharts(data) {
    const series = buildSeries(data.chart_events || []);
    renderLineChart('chart-residual', series, [
      { label: 'Model', color: '#38bdf8', width: 2.0, get: (p) => p.model },
      { label: 'Sensor A', color: '#f59e0b', width: 1.7, get: (p) => p.sa },
      { label: 'Sensor B', color: '#10b981', width: 1.5, dash: '4,2', get: (p) => p.sb },
    ], { title: 'Chlorine residual mg/L', minY: 0, digits: 2 });

    renderLineChart('chart-delta', series, [
      { label: 'A-Model', color: '#f59e0b', width: 1.8, get: (p) => (p.sa !== undefined && p.model !== undefined ? p.sa - p.model : null) },
      { label: 'B-Model', color: '#10b981', width: 1.6, get: (p) => (p.sb !== undefined && p.model !== undefined ? p.sb - p.model : null) },
    ], { title: 'Sensor deviation mg/L', minY: -0.05, maxY: 0.05, band: 0.01, digits: 2 });

    renderLineChart('chart-delivery', series, [
      { label: 'Accepted', color: '#f59e0b', width: 1.8, dash: '5,3', get: (p) => p.accepted },
      { label: 'Delivery', color: '#38bdf8', width: 2.0, get: (p) => p.delivery },
    ], { title: 'Feed & Delivery mg/s', minY: 0, digits: 1 });

    renderLineChart('chart-flow', series, [
      { label: 'Flow L/s', color: '#10b981', width: 2.0, get: (p) => p.flow },
    ], { title: 'Water Flow L/s', minY: 0, maxY: 12, digits: 1 });
  }

  // ==================== TAB 02: TRIAGE & ESCALATION ====================
  function renderEscalationTab(data, resetFeedback) {
    const cases = buildIncidentCases(data);
    const runId = data.run_id || 'no-run';
    if (state.lastCaseRunId !== runId) {
      state.lastCaseRunId = runId;
      state.selectedCaseKey = cases.length ? cases[0].key : null;
      resetFeedback = true;
    }

    if (resetFeedback) {
      $('disp-feedback').textContent = '';
    }

    // Counters across all cases in current run
    let openCnt = 0;
    let escCnt = 0;
    let resCnt = 0;
    for (const c of cases) {
      const d = getDisposition(c.key);
      if (d.status === 'ESCALATED') escCnt++;
      else if (d.status === 'RESOLVED' || d.status === 'CONTAINED') resCnt++;
      else openCnt++;
    }
    $('count-open').textContent = String(openCnt);
    $('count-escalated').textContent = String(escCnt);
    $('count-resolved').textContent = String(resCnt);

    const filtered = cases.filter((c) => {
      if (state.queueFilter === 'ALL') return true;
      if (state.queueFilter === 'EVASION') return c.kind === 'EVASION';
      if (state.queueFilter === 'CRITICAL') return c.severity === 'CRITICAL';
      if (state.queueFilter === 'UNVERIFIED') return c.status === 'UNVERIFIED';
      return true;
    });

    if (!filtered.some((c) => c.key === state.selectedCaseKey)) {
      state.selectedCaseKey = filtered.length ? filtered[0].key : (cases.length ? cases[0].key : null);
    }

    const qEl = $('escalation-queue');
    clear(qEl);
    if (!filtered.length) {
      qEl.appendChild(el('div', 'empty-state', cases.length ? 'No cases match this filter.' : 'No active threats or defense evasions in this run.'));
    } else {
      for (const c of filtered) {
        const btn = el('button', 'q-item');
        btn.type = 'button';
        if (c.kind === 'EVASION') btn.classList.add('is-evasion');
        if (c.key === state.selectedCaseKey) btn.classList.add('selected');

        const top = el('div', 'alert-row-top');
        const left = el('div', 'alert-badges');
        left.appendChild(el('span', c.kind === 'EVASION' ? 'sev-pill tone-warn' : 'sev-pill tone-crit', c.code));
        const d = getDisposition(c.key);
        if (d.status !== 'NEW') left.appendChild(el('span', 'sev-pill tone-ok', d.status));
        top.appendChild(left);
        top.appendChild(el('span', 'mono-meta', shortTime(c.recordedAt)));

        btn.appendChild(top);
        btn.appendChild(el('strong', '', c.title));
        btn.appendChild(el('span', 'mono-meta', (c.reason || '').slice(0, 110)));
        btn.addEventListener('click', () => {
          state.selectedCaseKey = c.key;
          renderEscalationTab(data, true);
        });
        qEl.appendChild(btn);
      }
    }

    const active = cases.find((c) => c.key === state.selectedCaseKey) || null;
    const summaryEl = $('escalation-summary');
    clear(summaryEl);

    if (!active) {
      $('case-title').textContent = 'Clean Baseline — No Active Incident Selected';
      summaryEl.appendChild(el('div', 'empty-state', 'Run any of the 4 live threat scenarios on the Operator Desk (:5000) to inspect primary detection, paired defense evasion, MITRE ATT&CK ICS links, and immutable evidence receipts.'));
      $('disp-timeline').textContent = 'No disposition recorded.';
      return;
    }

    const disp = getDisposition(active.key);
    $('case-title').textContent = active.title;

    // Top banner with badges + disposition + MITRE links
    const banner = el('div', 'case-banner');
    const bRow = el('div', 'alert-row-top');
    const bBadges = el('div', 'alert-badges');
    bBadges.appendChild(el('span', active.kind === 'EVASION' ? 'sev-pill tone-warn' : 'sev-pill tone-crit', `${active.code} · ${active.severity}`));
    if (active.evasionCode) bBadges.appendChild(el('span', 'sev-pill tone-warn', `PAIRED: ${active.evasionCode}`));
    bBadges.appendChild(el('span', disp.status === 'ESCALATED' ? 'sev-pill tone-ok' : 'sev-pill tone-muted', `DISPOSITION: ${disp.status}`));
    bRow.appendChild(bBadges);
    bRow.appendChild(el('span', 'mono-meta', `SLA ${active.slaMinutes || 5}m · ${active.escalationTarget || 'OT Security'}`));
    banner.appendChild(bRow);
    banner.appendChild(el('p', 'alert-msg', active.reason));

    const mitreWrap = el('div', 'mitre-links');
    for (const m of active.mitreIcs || []) {
      const a = el('a', 'mitre-chip', m.classic_id ? `${m.id} (classic ${m.classic_id}) · ${m.name}` : `${m.id} · ${m.name}`);
      a.href = m.url;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      mitreWrap.appendChild(a);
    }
    banner.appendChild(mitreWrap);
    summaryEl.appendChild(banner);

    // Side-by-side: Why FUXA Missed vs How DoseProof Proved It
    const two = el('div', 'case-two-col');
    const leftBox = el('div', 'case-box');
    leftBox.appendChild(el('h3', 'txt-amber', 'Why SCADA / FUXA (:1881) Missed or Was Misled'));
    leftBox.appendChild(el('div', '', active.fuxaBlindSpot || 'SCADA monitors tag thresholds without independent correlation.'));
    const rightBox = el('div', 'case-box');
    rightBox.appendChild(el('h3', 'txt-ok', 'How DoseProof (:5002) Independently Exposed It'));
    rightBox.appendChild(el('div', '', active.doseproofMoat || 'Correlated from immutable receipts in the append-only SQLite vault.'));
    two.appendChild(leftBox);
    two.appendChild(rightBox);
    summaryEl.appendChild(two);

    // Paired defense evasion box (if viewing a primary threat that has a paired evasion)
    if (active.kind === 'THREAT' && active.evasionVerdict) {
      const evBox = el('div', 'case-box');
      evBox.appendChild(el('h3', 'txt-amber', `Paired Defense Evasion Alert · ${active.evasionCode} (${active.evasionVerdict.rule_id})`));
      evBox.appendChild(el('div', '', active.evasionVerdict.reason));
      summaryEl.appendChild(evBox);
    }

    // Advisory fixes + boundary note + clickable proof receipts
    const bot = el('div', 'case-two-col');
    const fixBox = el('div', 'case-box');
    fixBox.appendChild(el('h3', '', 'Immediate Containment Recommendations (Advisory Only)'));
    const ul = el('ol', 'rec-list');
    for (const rec of active.recommendedActions || []) ul.appendChild(el('li', '', rec));
    fixBox.appendChild(ul);

    const proofBox = el('div', 'case-box');
    proofBox.appendChild(el('h3', '', 'Boundary & Immutable Evidence Receipts'));
    proofBox.appendChild(el('div', 'mono-meta', active.whatNotProved || 'Simulation evidence only; not a drinking-water safety certificate.'));
    const recBtns = el('div', 'mitre-links');
    for (const r of (active.receipts || []).slice(0, 6)) {
      if (!r.receipt_id) continue;
      const b = el('button', 'link-btn', `Proof: ${r.source_id || 'receipt'} (${String(r.receipt_id).slice(0, 10)}…)`);
      b.type = 'button';
      b.addEventListener('click', () => openReceipt(r.receipt_id, true));
      recBtns.appendChild(b);
    }
    proofBox.appendChild(recBtns);
    bot.appendChild(fixBox);
    bot.appendChild(proofBox);
    summaryEl.appendChild(bot);

    // Sync disposition form fields only when user is not actively typing inside them
    const focused = document.activeElement;
    if (focused !== $('disp-investigator') && focused !== $('disp-notes') && focused !== $('disp-owner') && focused !== $('disp-status')) {
      $('disp-status').value = disp.status || 'NEW';
      if (disp.investigator) $('disp-investigator').value = disp.investigator;
      $('disp-owner').value = disp.owner || active.escalationTarget || '';
      if (resetFeedback) $('disp-notes').value = disp.notes || '';
    }

    // Timeline
    const tl = $('disp-timeline');
    clear(tl);
    if (!disp.history || !disp.history.length) {
      tl.textContent = 'No investigator actions recorded yet for this case.';
    } else {
      for (const h of disp.history.slice().reverse()) {
        tl.appendChild(el('div', '', `[${shortTime(h.at)}] ${h.status} · ${h.investigator || 'Analyst'} -> ${h.owner || 'OT Security'}${h.notes ? ' — ' + h.notes : ''}`));
      }
    }
  }

  function recordDisposition(overrideStatus) {
    if (!state.lastData || !state.selectedCaseKey) return;
    const cases = buildIncidentCases(state.lastData);
    const active = cases.find((c) => c.key === state.selectedCaseKey);
    if (!active) return;

    const statusVal = overrideStatus || $('disp-status').value || 'ACKNOWLEDGED';
    const investigator = ($('disp-investigator').value || '').trim() || 'SOC Analyst';
    const owner = ($('disp-owner').value || '').trim() || active.escalationTarget || 'OT Security';
    const notes = ($('disp-notes').value || '').trim();

    const prev = getDisposition(active.key);
    const entry = {
      at: new Date().toISOString(),
      status: statusVal,
      investigator,
      owner,
      notes,
    };
    state.dispositions[active.key] = {
      status: statusVal,
      investigator,
      owner,
      notes,
      history: [...(prev.history || []), entry],
    };
    saveDispositions();
    $('disp-status').value = statusVal;
    $('disp-feedback').textContent = `Saved ${statusVal} at ${shortTime(entry.at)}`;
    renderAlertStream(state.lastData, cases);
    renderEscalationTab(state.lastData, false);
  }

  function exportCaseBrief() {
    if (!state.lastData) return;
    const runId = state.lastData.run_id || 'latest';
    window.open(`/api/report?run_id=${encodeURIComponent(runId)}&format=json`, '_blank', 'noopener');
  }

  // ==================== TAB 03: ASSURANCE & MITRE ====================
  function renderVerdictCards(containerId, items, emptyText) {
    const host = $(containerId);
    clear(host);
    if (!items || !items.length) {
      host.appendChild(el('div', 'empty-state', emptyText));
      return;
    }
    for (const item of items) {
      const det = el('details', 'change-card');
      det.open = item.status !== 'PASS';
      const sum = el('summary');
      const left = el('span', '', `${item.rule_id}${item.change_id ? ' · ' + item.change_id : ''}`);
      const pill = el('span', 'sev-pill');
      if (item.status === 'PASS') pill.classList.add('tone-ok');
      else if (item.status === 'FAIL') pill.classList.add('tone-crit');
      else pill.classList.add('tone-warn');
      pill.textContent = item.status || 'UNKNOWN';
      sum.appendChild(left);
      sum.appendChild(pill);
      det.appendChild(sum);

      const body = el('div', 'change-body');
      body.appendChild(el('div', '', item.reason || ''));
      if (item.scope) body.appendChild(el('div', 'mono-meta', item.scope));
      const btns = el('div', 'mitre-links');
      for (const r of (item.supporting_records || []).slice(0, 4)) {
        if (!r.receipt_id) continue;
        const b = el('button', 'link-btn', `Proof: ${r.source_id || 'row'}`);
        b.type = 'button';
        b.addEventListener('click', () => openReceipt(r.receipt_id, true));
        btns.appendChild(b);
      }
      if (btns.childNodes.length) body.appendChild(btns);
      det.appendChild(body);
      host.appendChild(det);
    }
  }

  function renderMitreMatrix(data) {
    const host = $('mitre-matrix');
    clear(host);
    const soc = data.soc || {};

    for (const sc of soc.scenarios || []) {
      const row = el('div', 'mitre-row');
      const top = el('div', 'alert-row-top');
      top.appendChild(el('strong', '', `${sc.code} · ${sc.title}`));
      top.appendChild(el('span', sc.status === 'DETECTED' ? 'sev-pill tone-crit' : sc.status === 'CLEAR' ? 'sev-pill tone-ok' : 'sev-pill tone-muted', sc.status));
      row.appendChild(top);
      const links = el('div', 'mitre-links');
      for (const m of sc.mitre_ics || []) {
        const a = el('a', 'mitre-chip', m.classic_id ? `${m.id} (${m.classic_id})` : m.id);
        a.href = m.url;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        a.title = m.name;
        links.appendChild(a);
      }
      row.appendChild(links);
      host.appendChild(row);
    }

    for (const ctrl of soc.mitre_coverage || []) {
      const row = el('div', 'mitre-row');
      const top = el('div', 'alert-row-top');
      const a = el('a', 'mitre-chip', `${ctrl.id} · ${ctrl.name}`);
      a.href = ctrl.url;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      top.appendChild(a);
      top.appendChild(el('span', 'sev-pill tone-info', 'CONTROL'));
      row.appendChild(top);
      row.appendChild(el('div', 'mono-meta', ctrl.control));
      host.appendChild(row);
    }

    for (const oos of soc.mitre_out_of_scope || []) {
      const row = el('div', 'mitre-row');
      const top = el('div', 'alert-row-top');
      top.appendChild(el('span', 'mono-meta', `${oos.id} · ${oos.name}`));
      top.appendChild(el('span', 'sev-pill tone-muted', 'OUT OF SCOPE'));
      row.appendChild(top);
      row.appendChild(el('div', 'mono-meta', oos.note));
      host.appendChild(row);
    }
  }

  function renderAssuranceTab(data) {
    const changes = data.changes || [];
    const assurance = [...(data.assurance || []), ...(data.evasions || [])];
    $('changes-count').textContent = `${changes.length} chain${changes.length === 1 ? '' : 's'}`;
    $('assurance-count').textContent = `${assurance.length} verdict${assurance.length === 1 ? '' : 's'}`;
    renderVerdictCards('changes', changes, 'No operator change chains captured in this run.');
    renderVerdictCards('assurance', assurance, 'No autonomous fault or defense-evasion verdicts in this run.');
    renderMitreMatrix(data);
  }

  // ==================== TAB 04: LOGS & RECEIPTS ====================
  function summarizeEvent(ev) {
    const p = ev.payload || {};
    if (ev.event_type === 'plant_feedback') {
      return `flow=${fmtNum(p.flow_l_s, 1)} acc=${fmtNum(p.accepted_feed_mg_s, 1)} del=${fmtNum(p.actual_delivery_mg_s, 1)} res=${fmtNum(p.modeled_residual_mg_l, 3)} pump=${p.pump_running ? 'ON' : 'OFF'}`;
    }
    if (ev.event_type === 'sensor_observation') {
      return `value=${fmtNum(p.value, 3)} mg/L quality=${p.quality}`;
    }
    if (ev.event_type === 'command') {
      return `feed=${fmtNum(p.requested_feed_mg_s, 1)} mg/s actor=${p.actor_id} approval=${p.approval_id || 'NULL'}`;
    }
    if (ev.event_type === 'acknowledgement') {
      return `accepted=${p.accepted} feed=${fmtNum(p.accepted_feed_mg_s, 1)} mg/s`;
    }
    if (ev.event_type === 'dose_request') {
      return `req=${fmtNum(p.requested_feed_mg_s, 1)} mg/s by ${p.actor_id}`;
    }
    if (ev.event_type === 'dose_approval') {
      return `approved=${fmtNum(p.approved_feed_mg_s, 1)} mg/s by ${p.approver_id}`;
    }
    if (ev.event_type === 'lab_action') {
      return `action=${p.action} by ${p.actor_id}`;
    }
    if (ev.event_type === 'source_heartbeat') {
      return `status=${p.status} (${p.reason || ''})`;
    }
    return JSON.stringify(p).slice(0, 80);
  }

  function renderLogsTab(data) {
    const tbody = $('events');
    clear(tbody);
    const search = state.filterSearch.trim().toLowerCase();
    const events = (data.events || []).filter((row) => {
      const ev = row.event || {};
      if (state.filterSource && ev.source_id !== state.filterSource) return false;
      if (state.filterType && ev.event_type !== state.filterType) return false;
      if (search) {
        const hay = `${ev.sim_step} ${ev.source_id} ${ev.event_type} ${ev.change_id || ''} ${row.receipt_id} ${summarizeEvent(ev)}`.toLowerCase();
        if (!hay.includes(search)) return false;
      }
      return true;
    });

    if (!events.length) {
      const tr = el('tr');
      const td = el('td', 'mono-meta', 'No matching captured events.');
      td.colSpan = 7;
      tr.appendChild(td);
      tbody.appendChild(tr);
    } else {
      for (const row of events) {
        const ev = row.event || {};
        const tr = el('tr');
        tr.appendChild(el('td', '', ev.sim_step !== undefined ? String(ev.sim_step) : '—'));
        tr.appendChild(el('td', '', ev.source_id || '—'));
        tr.appendChild(el('td', '', ev.event_type || '—'));
        tr.appendChild(el('td', '', ev.change_id || '—'));
        tr.appendChild(el('td', '', shortTime(ev.source_timestamp_utc)));
        tr.appendChild(el('td', '', summarizeEvent(ev)));
        const tdBtn = el('td');
        const btn = el('button', 'link-btn', 'Original');
        btn.type = 'button';
        btn.addEventListener('click', () => openReceipt(row.receipt_id, false));
        tdBtn.appendChild(btn);
        tr.appendChild(tdBtn);
        tbody.appendChild(tr);
      }
    }

    const errHost = $('errors');
    clear(errHost);
    const errors = data.errors || [];
    $('errors-count').textContent = `${errors.length} record${errors.length === 1 ? '' : 's'}`;
    if (!errors.length) {
      errHost.appendChild(el('div', 'empty-state', 'No validation or identity-conflict errors recorded.'));
    } else {
      for (const err of errors) {
        const div = el('div', 'err-item');
        div.appendChild(el('span', '', `[${err.code}] ${err.message} (${shortTime(err.recorded_at_utc)})`));
        if (err.receipt_id) {
          const btn = el('button', 'link-btn', 'Receipt');
          btn.type = 'button';
          btn.addEventListener('click', () => openReceipt(err.receipt_id, false));
          div.appendChild(btn);
        }
        errHost.appendChild(div);
      }
    }
  }

  async function openReceipt(receiptId, switchToLogs) {
    if (!receiptId) return;
    state.selectedReceiptId = receiptId;
    if (switchToLogs) setActiveTab('logs');
    $('receipt-id-label').textContent = receiptId;
    $('receipt-summary').textContent = 'Loading immutable raw receipt from read-only vault…';
    try {
      const res = await fetch(`/api/receipts/${encodeURIComponent(receiptId)}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const doc = await res.json();
      let decoded = '';
      try {
        decoded = atob(doc.original_body_base64 || '');
      } catch (_e) {
        decoded = '[binary payload]';
      }
      const sum = $('receipt-summary');
      clear(sum);
      sum.appendChild(el('div', '', `Receipt ID: ${doc.receipt_id}`));
      sum.appendChild(el('div', '', `Received UTC: ${doc.received_at_utc}`));
      sum.appendChild(el('div', '', `SHA-256: ${doc.body_sha256}`));
      if (doc.validation_errors && doc.validation_errors.length) {
        sum.appendChild(el('div', 'txt-crit', `Validation Errors: ${doc.validation_errors.map((e) => e.code).join(', ')}`));
      }
      const pretty = {
        receipt_id: doc.receipt_id,
        received_at_utc: doc.received_at_utc,
        body_sha256: doc.body_sha256,
        original_body_base64: doc.original_body_base64,
        decoded_wire_body: safeJsonParse(decoded),
        validation_errors: doc.validation_errors || [],
      };
      $('receipt').textContent = JSON.stringify(pretty, null, 2);
    } catch (err) {
      $('receipt-summary').textContent = `Could not load receipt: ${err.message}`;
    }
  }

  function safeJsonParse(text) {
    try {
      return JSON.parse(text);
    } catch (_e) {
      return text;
    }
  }

  // ==================== POLLING & RENDER CYCLE ====================
  async function refresh() {
    const params = new URLSearchParams();
    params.set('limit', '60');
    if (state.pinnedRunId) params.set('run_id', state.pinnedRunId);
    if (state.filterSource) params.set('source_id', state.filterSource);
    if (state.filterType) params.set('event_type', state.filterType);

    try {
      const res = await fetch(`/api/summary?${params.toString()}`, { cache: 'no-store' });
      if (!res.ok) throw new Error(`API HTTP ${res.status}`);
      const data = await res.json();
      state.lastData = data;
      state.currentRunId = data.run_id || '';
      const cases = buildIncidentCases(data);

      renderHeader(data);
      renderThreatTiles(data);
      renderMoatPanel(data);
      renderAlertStream(data, cases);
      renderLiveReadoutsAndSources(data);
      renderAllCharts(data);
      renderEscalationTab(data, false);
      renderAssuranceTab(data);
      renderLogsTab(data);
    } catch (err) {
      const st = $('global-status');
      st.className = 'posture-badge tone-crit';
      st.textContent = 'EVIDENCE API OFFLINE';
      $('sync-meta').textContent = err.message;
    }
  }

  function schedulePoll() {
    if (state.pollTimer) window.clearTimeout(state.pollTimer);
    if (!state.polling) return;
    state.pollTimer = window.setTimeout(async () => {
      await refresh();
      schedulePoll();
    }, POLL_MS);
  }

  // ==================== EVENT BINDING ====================
  function bindEvents() {
    document.querySelectorAll('#soc-tabs .tab-btn').forEach((btn) => {
      btn.addEventListener('click', () => setActiveTab(btn.dataset.tab));
    });

    window.addEventListener('keydown', (evt) => {
      const tag = (evt.target && evt.target.tagName) || '';
      if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return;
      if (evt.key === '1') setActiveTab('overview');
      else if (evt.key === '2') setActiveTab('threats');
      else if (evt.key === '3') setActiveTab('assurance');
      else if (evt.key === '4') setActiveTab('logs');
    });

    $('run-select').addEventListener('change', (evt) => {
      const chosen = evt.target.value;
      const latest = state.lastData && state.lastData.runs && state.lastData.runs[0] ? state.lastData.runs[0].run_id : '';
      state.pinnedRunId = (chosen && chosen !== latest) ? chosen : '';
      refresh();
    });

    $('poll-toggle').addEventListener('click', () => {
      state.polling = !state.polling;
      $('poll-toggle').textContent = state.polling ? 'Live: ON' : 'Live: PAUSED';
      if (state.polling) {
        refresh().then(schedulePoll);
      } else if (state.pollTimer) {
        window.clearTimeout(state.pollTimer);
      }
    });

    document.querySelectorAll('#queue-filters .pill').forEach((pill) => {
      pill.addEventListener('click', () => {
        state.queueFilter = pill.dataset.qfilter || 'ALL';
        document.querySelectorAll('#queue-filters .pill').forEach((p) => p.classList.toggle('active', p === pill));
        if (state.lastData) renderEscalationTab(state.lastData, false);
      });
    });

    $('btn-save-disp').addEventListener('click', () => recordDisposition(null));
    $('btn-escalate-now').addEventListener('click', () => recordDisposition('ESCALATED'));
    $('btn-export-brief').addEventListener('click', exportCaseBrief);

    $('filter-source').addEventListener('change', (e) => {
      state.filterSource = e.target.value;
      refresh();
    });
    $('filter-type').addEventListener('change', (e) => {
      state.filterType = e.target.value;
      refresh();
    });
    $('filter-search').addEventListener('input', (e) => {
      state.filterSearch = e.target.value;
      if (state.lastData) renderLogsTab(state.lastData);
    });
    $('filter-clear').addEventListener('click', () => {
      state.filterSource = '';
      state.filterType = '';
      state.filterSearch = '';
      $('filter-source').value = '';
      $('filter-type').value = '';
      $('filter-search').value = '';
      refresh();
    });
  }

  document.addEventListener('DOMContentLoaded', () => {
    bindEvents();
    refresh().then(schedulePoll);
  });
})();
