const $ = id => document.getElementById(id);
let busy = false;
const ns = 'http://www.w3.org/2000/svg';
const text = (tag, value, cls) => { const e = document.createElement(tag); e.textContent = value == null ? '' : String(value); if (cls) e.className = cls; return e; };
const el = (tag, cls) => { const e = document.createElement(tag); if (cls) e.className = cls; return e; };
async function get(path) {
  const r = await fetch(path, {cache:'no-store', signal:AbortSignal.timeout(8000)});
  const data = await r.json();
  if (!r.ok) throw new Error(data.error || data.reason || 'Evidence API unavailable');
  return data;
}
function link(id, label) {
  const b = text('button', label, 'link');
  b.addEventListener('click', async () => {
    try {
      const r = await get('/api/receipts/' + encodeURIComponent(id));
      const bytes = Uint8Array.from(atob(r.original_body_base64), c => c.charCodeAt(0));
      $('receipt').textContent = JSON.stringify({...r, original_body_utf8_preview: new TextDecoder('utf-8', {fatal:false}).decode(bytes)}, null, 2);
    } catch (e) { $('receipt').textContent = e.message; }
  });
  return b;
}
function keepSelect(select, items, placeholder, selected) {
  select.replaceChildren();
  select.append(new Option(placeholder, ''));
  for (const item of items) select.append(item);
  if ([...select.options].some(option => option.value === selected)) select.value = selected;
}
function icon(kind) {
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  const path = document.createElementNS(ns, 'path');
  const d = {
    receipt: 'M6 3h9l3 3v15H6zM9 8h6M9 12h6M9 16h4',
    check: 'M5 12l4 4L19 6',
    alert: 'M12 4l8 14H4zM12 10v4M12 16.5v.5',
    pump: 'M5 15c2-6 12-6 14 0M8 15v4h8v-4',
    sensor: 'M12 4v16M5 8h14M5 16h14',
    source: 'M4 12h16M12 4v16',
  }[kind] || 'M4 12h16';
  path.setAttribute('d', d);
  svg.append(path);
  return svg;
}
function kpi(label, value, detail, color, kind) {
  const card = el('article', 'kpi');
  const bubble = el('div', 'kpi-icon');
  bubble.style.background = color;
  bubble.append(icon(kind));
  card.append(bubble, text('p', label), text('strong', value), text('small', detail));
  return card;
}
function empty(node, message) {
  node.replaceChildren(text('p', message, 'empty'));
}
function svgEl(name, attrs) {
  const node = document.createElementNS(ns, name);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  return node;
}
function chartFrame(steps, height) {
  const width = 640;
  const pad = {l: 42, r: 12, t: 16, b: 28};
  const svg = svgEl('svg', {viewBox: `0 0 ${width} ${height}`, role: 'img'});
  return {svg, width, height, pad, innerW: width - pad.l - pad.r, innerH: height - pad.t - pad.b};
}
function yScale(values, pad, innerH, includeZero = false) {
  let min = Math.min(...values);
  let max = Math.max(...values);
  if (includeZero) min = Math.min(0, min);
  if (max === min) { min -= 1; max += 1; }
  const span = max - min || 1;
  const lo = includeZero ? min : min - span * 0.08;
  const hi = max + span * 0.08;
  return value => pad.t + (1 - (value - lo) / (hi - lo)) * innerH;
}
function drawDelivery(steps) {
  const host = $('delivery-chart');
  const bars = steps.filter(step => typeof step.actual_delivery_mg_s === 'number');
  if (!bars.length) { empty(host, 'No saved plant feedback for this run.'); return; }
  const frame = chartFrame(bars, 220);
  const y = yScale(bars.map(step => step.actual_delivery_mg_s), frame.pad, frame.innerH, true);
  const mean = bars.reduce((sum, step) => sum + step.actual_delivery_mg_s, 0) / bars.length;
  const gap = frame.innerW / bars.length;
  bars.forEach((step, index) => {
    const x = frame.pad.l + index * gap + gap * 0.18;
    const y0 = y(0);
    const y1 = y(step.actual_delivery_mg_s);
    frame.svg.append(svgEl('rect', {
      x, y: Math.min(y0, y1), width: gap * 0.64, height: Math.max(1, Math.abs(y0 - y1)), rx: 3, fill: '#2f8cff',
    }));
  });
  const yMean = y(mean);
  frame.svg.append(svgEl('line', {
    x1: frame.pad.l, x2: frame.width - frame.pad.r, y1: yMean, y2: yMean,
    stroke: '#d7ecff', 'stroke-dasharray': '5 4', 'stroke-width': 1.5,
  }));
  const caption = text('p', `Dashed line: average of these ${bars.length} steps, ${mean.toFixed(2)} mg/s. It is not a target.`, 'muted');
  host.replaceChildren(frame.svg, caption);
}
function drawTrend(steps) {
  const host = $('trend-chart');
  const keys = [
    ['sensor_a_mg_l', 'Sensor A', '#3ec6e0'],
    ['sensor_b_mg_l', 'Sensor B', '#c084fc'],
    ['modeled_residual_mg_l', 'Modeled residual', '#3ddc97'],
  ];
  const present = keys.filter(([key]) => steps.some(step => typeof step[key] === 'number'));
  if (!present.length) { empty(host, 'No saved sensor or residual values for this run.'); return; }
  const frame = chartFrame(steps, 240);
  const values = steps.flatMap(step => present.map(([key]) => step[key]).filter(value => typeof value === 'number'));
  const y = yScale(values, frame.pad, frame.innerH);
  const minStep = steps[0].sim_step;
  const maxStep = steps[steps.length - 1].sim_step;
  const x = step => frame.pad.l + (maxStep === minStep ? frame.innerW / 2 : (step - minStep) / (maxStep - minStep) * frame.innerW);
  for (const [key, , color] of present) {
    let pen = false;
    let d = '';
    for (const step of steps) {
      if (typeof step[key] !== 'number') { pen = false; continue; }
      d += `${pen ? 'L' : 'M'}${x(step.sim_step).toFixed(1)} ${y(step[key]).toFixed(1)} `;
      pen = true;
    }
    if (d) frame.svg.append(svgEl('path', {d, fill: 'none', stroke: color, 'stroke-width': 2}));
  }
  const legend = el('div', 'evidence-links');
  const latest = [...steps].reverse();
  for (const [key, name, color] of present) {
    const found = latest.find(step => typeof step[key] === 'number');
    const item = text('span', `${name} ${found ? found[key].toFixed(3) : '—'} mg/L`);
    item.style.color = color;
    legend.append(item);
  }
  const caption = text('p', 'Lines break where a sample was not saved. A missing sensor is not drawn as zero.', 'sr-only');
  host.replaceChildren(frame.svg, legend, caption);
}
function renderSources(sources) {
  const host = $('sources');
  host.replaceChildren();
  const table = document.createElement('table');
  const head = document.createElement('tr');
  for (const name of ['Source', 'State', 'Step', 'Saved value']) head.append(text('th', name));
  const thead = document.createElement('thead');
  thead.append(head);
  table.append(thead);
  const body = document.createElement('tbody');
  for (const source of sources.items) {
    const event = source.sample;
    const payload = event && event.payload;
    const row = document.createElement('tr');
    const name = document.createElement('td');
    name.append(text('span', '', 'dot ' + source.state), text('span', source.source_id));
    row.append(name);
    const state = document.createElement('td');
    state.append(text('span', source.state, 'badge ' + source.state));
    row.append(state);
    row.append(text('td', event ? event.sim_step : '—'));
    let reading = 'No saved sample';
    if (payload && source.source_id === 'plant-model') reading = `${Number(payload.actual_delivery_mg_s).toFixed(2)} mg/s · pump ${payload.pump_running ? 'running' : 'stopped'}`;
    else if (payload && typeof payload.value === 'number') reading = `${payload.value.toFixed(3)} mg/L · ${payload.quality || 'quality not recorded'}`;
    row.append(text('td', reading));
    body.append(row);
  }
  table.append(body);
  host.append(table);
}
function stage(title, value, detail) {
  const card = el('div', 'stage');
  card.append(text('b', title), text('strong', value), text('p', detail, 'muted'));
  return card;
}
function renderFlow(summary, sources) {
  const host = $('flow');
  const request = summary.latest_request;
  const approval = summary.latest_approval;
  const ack = summary.latest_acknowledgement;
  const plant = summary.latest_plant;
  const byId = Object.fromEntries(sources.items.map(item => [item.source_id, item]));
  const sensorText = item => item && item.sample && typeof item.sample.payload.value === 'number'
    ? `${item.sample.payload.value.toFixed(3)} mg/L` : 'No saved sample';
  host.replaceChildren(
    stage('Request', request ? `${Number(request.requested_feed_mg_s).toFixed(2)} mg/s` : 'None saved', request ? `Step ${request.sim_step}` : 'No dose request in this run'),
    stage('Approval', approval ? `${Number(approval.approved_feed_mg_s).toFixed(2)} mg/s` : 'None saved', approval ? approval.approver_id || 'Saved approval' : 'No approval in this run'),
    stage('Accepted', ack && ack.accepted ? `${Number(ack.accepted_feed_mg_s).toFixed(2)} mg/s` : 'None saved', ack ? `Accepted ${ack.accepted}` : 'No acknowledgement in this run'),
    stage('Delivered', plant ? `${Number(plant.actual_delivery_mg_s).toFixed(2)} mg/s` : 'None saved', plant ? `Pump ${plant.pump_running ? 'running' : 'stopped'}` : 'No plant feedback in this run'),
    stage('Sensor A', sensorText(byId['sensor-a']), byId['sensor-a'] ? byId['sensor-a'].state : 'No source row'),
    stage('Sensor B', sensorText(byId['sensor-b']), byId['sensor-b'] ? byId['sensor-b'].state : 'No source row'),
  );
  const counts = summary.database_counts;
  $('path-note').textContent = `Saved path in this database: ${counts.raw_events} receipts, ${counts.normalized_events} normalized, ${counts.verdicts} checks. The plant outbox is on the plant machine and is not counted here.`;
}
function severity(finding) {
  if (finding.status === 'FAIL') return 'High';
  if (finding.status === 'UNVERIFIED') return 'Medium';
  if (finding.status === 'PENDING') return 'Low';
  return 'Notice';
}
function attackLine(parent, techniques) {
  const line = el('p', 'muted');
  techniques.forEach((tech, index) => {
    if (index) line.append(text('span', ' · '));
    const link = document.createElement('a');
    link.href = tech.url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = tech.id + (tech.classic_id ? ' (was ' + tech.classic_id + ')' : '');
    line.append(link);
  });
  parent.append(line);
}
function renderThreatBoard(payload) {
  const scenarios = payload.scenarios || [];
  $('kpis').replaceChildren();
  const colors = {FAIL:'#8a2b3b', PASS:'#0f6e56', PENDING:'#1d4e89', UNVERIFIED:'#8a4b16', NOT_SEEN:'#1d3b5a'};
  window.__prevStatus = window.__prevStatus || {};
  window.__detected = window.__detected || {};
  for (const item of scenarios) {
    const card = kpi(item.id, item.status === 'MONITORING' ? 'Monitoring' : item.status, item.title, colors[item.status] || '#1d3b5a', item.status === 'PASS' ? 'check' : 'alert');
    if (window.__prevStatus[item.id] && window.__prevStatus[item.id] !== item.status) card.classList.add('just-flipped');
    if (item.status === 'FAIL' && window.__armedAt && window.__armedAt[item.id] && !window.__detected[item.id]) {
      window.__detected[item.id] = {
        clock: new Date().toLocaleTimeString(),
        step: item.sim_step,
        seconds: ((Date.now() - window.__armedAt[item.id]) / 1000).toFixed(1),
      };
    }
    window.__prevStatus[item.id] = item.status;
    if (item.id !== 'CONTROL') $('kpis').append(card);
  }
  for (const item of payload.evasions || []) {
    if (item.status === 'FAIL' && window.__armedAt && window.__armedAt[item.id] && !window.__detected[item.id]) {
      window.__detected[item.id] = {
        clock: new Date().toLocaleTimeString(),
        step: item.sim_step,
        seconds: ((Date.now() - window.__armedAt[item.id]) / 1000).toFixed(1),
      };
    }
  }
  const dot = $('threat-dot');
  const failed = scenarios.some(item => item.status === 'FAIL') || (payload.evasions || []).some(item => item.status === 'FAIL');
  if (dot) dot.hidden = !(failed && window.__tab !== 'threats');
  const links = $('report-links');
  links.replaceChildren(text('span', 'Incident report:', 'muted'));
  for (const [label, path] of [['JSON', '/api/report.json'], ['Markdown', '/api/report.md'], ['Print view', '/api/report.html']]) {
    const a = document.createElement('a');
    a.href = path + (payload.run_id ? '?run_id=' + encodeURIComponent(payload.run_id) : '');
    a.textContent = label;
    links.append(a);
  }
  const coverage = $('coverage');
  coverage.replaceChildren();
  for (const item of payload.coverage || []) {
    const p = el('p');
    const a = document.createElement('a');
    a.href = item.url; a.target = '_blank'; a.rel = 'noopener noreferrer'; a.textContent = item.id + ' ' + item.name;
    p.append(a, text('span', ' ' + item.note));
    coverage.append(p);
  }
  const outside = $('out-of-scope');
  outside.replaceChildren();
  for (const item of payload.out_of_scope || []) {
    const p = el('p');
    const a = document.createElement('a');
    a.href = item.url; a.target = '_blank'; a.rel = 'noopener noreferrer'; a.textContent = item.id + ' ' + item.name;
    p.append(a, text('span', ' ' + item.note));
    outside.append(p);
  }
}
function renderAlerts(scenarios, evasions) {
  const host = $('alerts');
  const items = [...(evasions || []), ...(scenarios || [])].filter(item => item.status === 'FAIL');
  $('alert-count').textContent = items.length ? String(items.length) : 'None';
  host.className = items.length > 1 ? 'pair' : '';
  host.replaceChildren();
  if (!items.length) {
    host.append(text('p', 'No failing check in this run. The plant can still be running. A quiet timeline is not a safety certificate.', 'muted'));
    return;
  }
  items.forEach((item, index) => {
    const box = el('article', 'alert');
    const row = el('div', 'evidence-links');
    row.append(text('span', item.id, 'badge'), text('span', item.status, 'badge ' + item.status), text('span', item.severity, 'badge sev-' + (item.severity === 'high' ? 'High' : item.severity === 'medium' ? 'Medium' : 'Low')));
    box.append(row, text('p', item.title), text('p', item.what_happened));
    if (item.honesty) box.append(text('p', 'What this does not prove: ' + item.honesty, 'muted'));
    const mark = (window.__detected || {})[item.id];
    if (mark) box.append(text('p', `Detected at ${mark.clock} / step ${mark.step}. ${mark.seconds} seconds after the attacker step.`, 'detected'));
    const details = el('details', 'finding-open');
    if (index < 2) details.open = true;
    details.append(text('summary', 'Immediate fix'));
    const list = document.createElement('ol');
    for (const step of item.immediate_fix || []) list.append(text('li', step));
    details.append(text('p', 'Recommendations only. DoseProof will not send these to the plant.', 'muted'), list);
    attackLine(details, item.attack || []);
    box.append(details);
    host.append(box);
  });
}
function renderTimeline(scenarios, evasions) {
  const host = $('timeline');
  if (!host) return;
  const items = [...(evasions || []), ...(scenarios || [])].filter(item => item.status === 'FAIL');
  host.replaceChildren();
  if (!items.length) {
    host.append(text('p', 'No alert yet. The plant is publishing its own samples.', 'muted'));
    return;
  }
  for (const item of items) {
    const row = el('div', 'tick');
    row.append(text('span', item.id, 'badge ' + item.status), text('strong', item.title), text('span', item.sim_step == null ? '' : 'step ' + item.sim_step, 'muted'));
    host.append(row);
  }
}
function renderFeed(events) {
  const host = $('feed');
  if (!host || !events) return;
  host.replaceChildren();
  const rows = (events.items || []).slice(-6).reverse();
  if (!rows.length) {
    host.append(text('p', 'Waiting for the first saved sample.', 'muted'));
    return;
  }
  for (const row of rows) {
    const event = row.event;
    const line = el('p', 'feed-line');
    line.append(text('strong', event.source_id), text('span', ' ' + event.event_type + ' · step ' + event.sim_step, 'muted'));
    host.append(line);
  }
}
function renderScenarioTable(scenarios) {
  const host = $('findings');
  host.replaceChildren();
  const table = document.createElement('table');
  const head = document.createElement('tr');
  for (const name of ['Scenario', 'Status', 'Severity', 'Confidence', 'What happened']) head.append(text('th', name));
  const thead = document.createElement('thead');
  thead.append(head);
  table.append(thead);
  const body = document.createElement('tbody');
  for (const item of scenarios) {
    const row = document.createElement('tr');
    const name = document.createElement('td');
    name.append(text('strong', item.id), text('div', item.title));
    row.append(name);
    const status = document.createElement('td');
    status.append(text('span', item.status, 'badge ' + item.status));
    row.append(status, text('td', item.severity), text('td', item.confidence || '—'));
    const why = document.createElement('td');
    why.append(text('p', item.what_happened, 'finding-reason'));
    const details = el('details', 'finding-open');
    details.append(text('summary', 'Immediate fix and evidence'));
    const list = document.createElement('ol');
    for (const step of item.immediate_fix || []) list.append(text('li', step));
    details.append(list);
    const links = el('div', 'evidence-links');
    for (const record of item.evidence || []) {
      if (record.receipt_id) links.append(link(record.receipt_id, (record.source_id || 'evidence') + ' evidence'));
    }
    details.append(links);
    why.append(details);
    row.append(why);
    body.append(row);
  }
  table.append(body);
  host.append(table);
}
function renderDonut(scenarios) {
  const counts = {PASS:0, FAIL:0, PENDING:0, UNVERIFIED:0};
  for (const item of scenarios) if (counts[item.status] !== undefined) counts[item.status] += 1;
  const host = $('donut');
  const order = [['PASS', '#3ddc97'], ['FAIL', '#ff7b72'], ['PENDING', '#7eb6ff'], ['UNVERIFIED', '#f5c451']];
  const total = order.reduce((sum, [name]) => sum + (counts[name] || 0), 0);
  if (!total) { empty(host, 'No saved checks for this view yet.'); return; }
  const svg = svgEl('svg', {viewBox: '0 0 120 120', width: '140', height: '140', role: 'img'});
  const radius = 42;
  const circ = 2 * Math.PI * radius;
  let offset = 0;
  svg.append(svgEl('circle', {cx: 60, cy: 60, r: radius, fill: 'none', stroke: '#17324a', 'stroke-width': 14}));
  for (const [name, color] of order) {
    const count = counts[name] || 0;
    if (!count) continue;
    const dash = circ * count / total;
    svg.append(svgEl('circle', {
      cx: 60, cy: 60, r: radius, fill: 'none', stroke: color, 'stroke-width': 14,
      'stroke-dasharray': `${dash} ${circ - dash}`, 'stroke-dashoffset': String(-offset),
      transform: 'rotate(-90 60 60)',
    }));
    offset += dash;
  }
  const list = el('ul', 'legend');
  for (const [name, color] of order) {
    const item = document.createElement('li');
    item.append(text('span', '', 'dot'), text('span', `${name} ${counts[name] || 0}`));
    item.querySelector('.dot').style.background = color;
    list.append(item);
  }
  const caption = text('p', `Saved checks: ${order.map(([name]) => `${name} ${counts[name] || 0}`).join(', ')}.`, 'sr-only');
  const wrap = el('div', 'donut-wrap');
  wrap.append(svg, list);
  host.replaceChildren(wrap, caption);
}
function renderFindings(items) {
  const host = $('findings');
  host.replaceChildren();
  if (!items.length) {
    host.append(text('p', 'No saved finding yet. Waiting for a complete same-step observation set.'));
    return;
  }
  const table = document.createElement('table');
  const head = document.createElement('tr');
  for (const name of ['Rule', 'Status', 'Urgency', 'Confidence', 'Why']) head.append(text('th', name));
  const thead = document.createElement('thead');
  thead.append(head);
  table.append(thead);
  const body = document.createElement('tbody');
  for (const finding of items) {
    const row = document.createElement('tr');
    const rule = document.createElement('td');
    rule.append(text('strong', finding.rule_id));
    if (finding.sim_step != null) rule.append(text('small', ' Step ' + finding.sim_step));
    row.append(rule);
    const status = document.createElement('td');
    status.append(text('span', finding.status, 'badge ' + finding.status));
    row.append(status, text('td', finding.urgency || '—'), text('td', finding.confidence || '—'));
    const why = document.createElement('td');
    why.append(text('p', finding.reason, 'finding-reason'));
    const links = el('div', 'evidence-links');
    for (const record of finding.supporting_records || []) {
      if (record.receipt_id) links.append(link(record.receipt_id, (record.source_id || 'evidence') + ' evidence'));
    }
    why.append(links);
    row.append(why);
    body.append(row);
  }
  table.append(body);
  host.append(table);
}
function renderStrip(summary, sources) {
  const host = $('strip');
  const plant = summary.latest_plant;
  const cards = [];
  if (plant && typeof plant.flow_l_s === 'number') cards.push(['Flow', plant.flow_l_s.toFixed(2) + ' L/s', 'Latest plant feedback']);
  if (plant && typeof plant.actual_delivery_mg_s === 'number') cards.push(['Delivery', plant.actual_delivery_mg_s.toFixed(2) + ' mg/s', plant.pump_running ? 'Pump running' : 'Pump stopped']);
  if (plant && typeof plant.modeled_residual_mg_l === 'number') cards.push(['Modeled residual', plant.modeled_residual_mg_l.toFixed(3) + ' mg/L', 'Latest plant feedback']);
  const a = sources.items.find(item => item.source_id === 'sensor-a' && item.sample);
  const b = sources.items.find(item => item.source_id === 'sensor-b' && item.sample);
  if (a && b && typeof a.sample.payload.value === 'number' && typeof b.sample.payload.value === 'number') {
    cards.push(['|A − B|', Math.abs(a.sample.payload.value - b.sample.payload.value).toFixed(3) + ' mg/L', 'Latest saved samples, not a safety margin']);
  }
  host.replaceChildren();
  if (!cards.length) {
    host.append(text('p', 'No latest plant or paired sensor values are saved yet.', 'muted'));
    return;
  }
  for (const [label, value, detail] of cards) {
    const card = el('div');
    card.append(text('span', label, 'muted'), text('strong', value), text('small', detail, 'muted'));
    host.append(card);
  }
}
function renderKpis(summary, sources) {
  const counts = summary.database_counts;
  const fresh = sources.items.filter(item => item.state === 'fresh').length;
  const plant = summary.latest_plant;
  const pump = !plant ? 'No sample' : plant.pump_running ? 'Running' : 'Stopped';
  const pumpDetail = plant ? `Step ${plant.sim_step}` : 'No plant feedback in this run';
  $('kpis').replaceChildren(
    kpi('Receipts', counts.raw_events, 'All runs, including rejected input', '#1d4e89', 'receipt'),
    kpi('Normalized', counts.normalized_events, 'Valid saved envelopes', '#0f6e6a', 'check'),
    kpi('Validation issues', counts.validation_errors, 'Retained and not trusted', '#8a4b16', 'alert'),
    kpi('Checks', counts.verdicts, 'Saved explanations, all runs', '#5b3f8c', 'check'),
    kpi('Sources fresh', `${fresh}/${sources.items.length}`, 'From original sample time', '#1d6b4a', 'source'),
    kpi('Pump', pump, pumpDetail, '#1d4e89', 'pump'),
  );
}
function rank(finding) { return {FAIL:0, UNVERIFIED:1, PENDING:2, PASS:3}[finding.status] ?? 9; }
async function refresh() {
  if (busy) return;
  busy = true;
  try {
    const runs = await get('/api/runs?limit=30');
    const oldRun = $('run').value;
    const oldChange = $('change').value;
    keepSelect($('run'), runs.items.map(item => new Option(item.run_id, item.run_id)), runs.items.length ? 'Latest captured run' : 'Waiting for captured events', oldRun);
    const query = $('run').value ? 'run_id=' + encodeURIComponent($('run').value) + '&' : '';
    const changes = await get('/api/changes?' + query + 'limit=50');
    keepSelect($('change'), changes.items.map(item => new Option(item.change_id + ' (' + item.event_count + ')', item.change_id)), 'All saved events', oldChange);
    const changeQuery = $('change').value ? 'change_id=' + encodeURIComponent($('change').value) + '&' : '';
    const [health, sources, summary, series, events, errors, threats] = await Promise.all([
      get('/api/health'),
      get('/api/sources?' + query + 'limit=50'),
      get('/api/summary?' + query + changeQuery),
      get('/api/series?' + query + 'limit=80'),
      get('/api/events?' + query + changeQuery + 'limit=40'),
      get('/api/errors?limit=10'),
      get('/api/threats?' + query),
    ]);
    $('demo-note').hidden = !health.public_demo;
    $('demo-note').textContent = health.public_demo
      ? 'Public classroom demo. Saved evidence on a free host is wiped when the service sleeps or redeploys. The operator desk lists the shared demo sign-ins. This page still cannot send a treatment command.'
      : '';
    $('connection').textContent = `${health.counts.normalized_events} saved events · ${health.counts.validation_errors} issues · ${health.counts.verdicts} checks · updated ${new Date().toLocaleTimeString()}`;
    renderThreatBoard(threats);
    renderSources(sources);
    renderFlow(summary, sources);
    drawDelivery(series.steps || []);
    drawTrend(series.steps || []);
    renderAlerts(threats.scenarios || [], threats.evasions || []);
    renderTimeline(threats.scenarios || [], threats.evasions || []);
    renderFeed(events);
    renderDonut(threats.scenarios || []);
    renderScenarioTable(threats.scenarios || []);
    renderStrip(summary, sources);
    $('trail-note').textContent = $('change').value
      ? 'This table is one change. Sensor rows are omitted because their change id stays null. The charts stay run-wide for the same reason.'
      : 'Sensor observations keep a null change id. Choosing a change shows that action\'s own records. Proximity in time does not assign a sensor to a command.';
    $('events').replaceChildren();
    for (const row of [...events.items].reverse()) {
      const event = row.event;
      const tr = document.createElement('tr');
      const source = document.createElement('td');
      source.append(text('strong', event.source_id), text('small', event.event_type));
      tr.append(source);
      for (const value of [event.sim_step, event.change_id || '—', event.source_timestamp_utc, row.received_at_utc]) tr.append(text('td', value));
      const proof = document.createElement('td');
      proof.append(link(row.receipt_id, 'Original'));
      tr.append(proof);
      $('events').append(tr);
    }
    $('errors').replaceChildren();
    if (!errors.items.length) $('errors').append(text('p', 'No recorded validation or identity issues.', 'muted'));
    for (const error of errors.items) {
      const div = text('div', error.code + ': ' + error.message + ' ', 'issue');
      div.append(link(error.receipt_id, 'Retained original'));
      $('errors').append(div);
    }
  } catch (e) {
    $('connection').textContent = 'Evidence unavailable';
    $('alerts').textContent = 'Evidence API unavailable. Existing values may be old; displayed ages are no longer updating. ' + e.message;
  } finally { busy = false; }
}
const TAB_IDS = ['overview', 'threats', 'assurance', 'logs'];
function showTab(name) {
  if (!TAB_IDS.includes(name)) name = 'overview';
  window.__tab = name;
  for (const id of TAB_IDS) {
    const panel = $('panel-' + id);
    if (panel) panel.classList.toggle('active', id === name);
    const link = document.querySelector('.tabs a[data-tab="' + id + '"]');
    if (link) link.classList.toggle('active', id === name);
  }
  if (name === 'threats' && $('threat-dot')) $('threat-dot').hidden = true;
  if (location.hash !== '#' + name) history.replaceState(null, '', '#' + name);
}
function renderAttacker(status) {
  const host = $('attacker-controls');
  if (!host) return;
  host.replaceChildren();
  const locked = status && status.active_threat;
  const buttons = [
    ['THREAT-01', 'THREAT-01 Command'],
    ['THREAT-02', 'THREAT-02 Delivery'],
    ['THREAT-03', 'THREAT-03 Spoof'],
    ['THREAT-04', 'THREAT-04 Silent setting'],
  ];
  for (const [scenario, label] of buttons) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.disabled = Boolean(locked);
    button.addEventListener('click', () => runAttacker(scenario));
    host.append(button);
  }
  const reset = document.createElement('button');
  reset.type = 'button';
  reset.className = 'danger';
  reset.textContent = 'Attacker leaves';
  reset.addEventListener('click', () => runAttacker('cleanup'));
  host.append(reset);
  if (status && status.demo_message) host.append(text('p', status.demo_message, 'muted'));
  if (locked) host.append(text('p', locked + ' is in the plant. One scenario at a time. Attacker leaves returns a clean baseline.', 'muted'));
}
async function runAttacker(scenario) {
  const ids = scenario === 'cleanup' || scenario === 'reset' ? [] : [scenario, 'EVASION-' + scenario.slice(-2)];
  for (const id of ids) {
    window.__armedAt = window.__armedAt || {};
    window.__detected = window.__detected || {};
    delete window.__detected[id];
    window.__armedAt[id] = Date.now();
  }
  const response = await fetch('/operator/attacker/run', {
    method: 'POST', credentials: 'same-origin',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({scenario}),
  });
  const body = await response.json();
  if (!response.ok) {
    const note = $('attacker-note');
    if (note) note.textContent = body.error || 'Attacker step was refused.';
    return;
  }
  if (scenario === 'cleanup' || scenario === 'reset') {
    window.__armedAt = {};
    window.__detected = {};
  }
  refresh();
  refreshAttacker();
}
function renderPresenter() {}
document.querySelectorAll('.tabs a').forEach(link => {
  link.addEventListener('click', event => {
    event.preventDefault();
    showTab(link.dataset.tab);
  });
});
window.addEventListener('hashchange', () => showTab(location.hash.slice(1)));
showTab(location.hash.slice(1) || 'overview');
$('run').addEventListener('change', () => { $('change').value = ''; refresh(); });
$('change').addEventListener('change', refresh);
async function refreshAttacker() {
  try {
    const response = await fetch('/operator/attacker/status', {cache: 'no-store'});
    renderAttacker(await response.json());
  } catch (e) {
    renderAttacker({active_threat: null, demo_message: 'Attacker status unavailable.'});
  }
}
refresh();
refreshAttacker();
setInterval(refresh, 800);
setInterval(refreshAttacker, 800);
