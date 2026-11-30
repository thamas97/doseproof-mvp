/* DoseProof Read-Only Evidence Operations Dashboard (Layer 8)
   Vanilla JS only — strict CSP safe, textContent/SVG DOM construction only, zero fake data.
   Polls single atomic /api/summary endpoint every 2 seconds.
   Investigator disposition & escalation notes remain local to the browser session and never alter SQLite evidence. */

const $ = (id) => document.getElementById(id);
const SVG_NS = "http://www.w3.org/2000/svg";
const DISP_STORAGE_KEY = "doseproof_investigator_dispositions_v1";

let busy = false;
let selectedReceiptId = null;
let selectedIncidentId = null;
let changesSnapshot = "";
let assuranceSnapshot = "";
let currentIncidents = new Map();
let lastSummaryData = null;

const ACTION_LABEL = {
  dose_request: "Request",
  dose_approval: "Approval",
  command: "Command",
  acknowledgement: "Controller acknowledgement",
  lab_action: "Labelled lab action",
};

const RULE_TITLE = {
  "approval-response-v1": "Approval & controller response",
  "lab-fault-response-v1": "Labelled simulation fault",
  "delayed-response-v1": "Delayed water response (4-step delay + 20%/step curve)",
  "unannounced-pump-fault-v1": "Autonomous equipment delivery check",
  "unannounced-sensor-gap-v1": "Autonomous sensor gap check",
  "concealed-change-v1": "Concealed activity check (missing audit trail)",
  "sensor-model-consistency-v1": "Sensor vs modeled water consistency",
};

function el(tag, textValue, cls) {
  const node = document.createElement(tag);
  if (textValue !== undefined && textValue !== null && textValue !== "") {
    node.textContent = String(textValue);
  }
  if (cls) node.className = cls;
  return node;
}

function svgEl(tag, attrs = {}) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    node.setAttribute(key, String(value));
  }
  return node;
}

async function apiGet(path) {
  const response = await fetch(path, {
    cache: "no-store",
    signal: AbortSignal.timeout(4000),
  });
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.reason || data.error || "Evidence API unavailable");
  }
  return data;
}

function loadDispositions() {
  try {
    return JSON.parse(sessionStorage.getItem(DISP_STORAGE_KEY) || "{}");
  } catch (_ignored) {
    return {};
  }
}

function saveDispositions(map) {
  try {
    sessionStorage.setItem(DISP_STORAGE_KEY, JSON.stringify(map));
  } catch (_ignored) {
    // Session storage unavailable; keep in-memory behavior graceful.
  }
}

function updateClock() {
  const now = new Date();
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const dd = String(now.getUTCDate()).padStart(2, "0");
  const mon = months[now.getUTCMonth()];
  const yyyy = now.getUTCFullYear();
  const hh = String(now.getUTCHours()).padStart(2, "0");
  const mm = String(now.getUTCMinutes()).padStart(2, "0");
  const ss = String(now.getUTCSeconds()).padStart(2, "0");
  $("clock-date").textContent = `${dd} ${mon} ${yyyy}`;
  $("clock-time").textContent = `${hh}:${mm}:${ss} UTC`;
}

function shortTime(iso) {
  if (!iso || typeof iso !== "string") return "--";
  const t = iso.indexOf("T");
  if (t === -1) return iso;
  return iso.slice(t + 1, t + 13) + "Z";
}

function statusFriendly(status) {
  switch (status) {
    case "PASS": return "PASS · Clues agree";
    case "FAIL": return "FAIL · Discrepancy found";
    case "PENDING": return "PENDING · Waiting for window";
    case "UNVERIFIED": return "UNVERIFIED · Missing or unreliable clue";
    default: return status || "UNKNOWN";
  }
}

function makeProofButton(receiptId, label) {
  const btn = el("button", label, "link-btn");
  btn.type = "button";
  btn.addEventListener("click", () => inspectReceipt(receiptId, true));
  return btn;
}

function makeTriageButton(incidentId, label) {
  const btn = el("button", label || "Triage / Escalate", "link-btn");
  btn.type = "button";
  btn.addEventListener("click", () => selectIncident(incidentId, true));
  return btn;
}

function kvItem(key, value) {
  const box = el("div", "", "kv-item");
  box.append(el("div", key, "kv-key"), el("div", value, "kv-val"));
  return box;
}

function summarizePayload(event) {
  if (!event || !event.payload) return "--";
  const p = event.payload;
  switch (event.event_type) {
    case "sensor_observation":
      return `${Number(p.value).toFixed(3)} ${p.unit || "mg/L"} · ${p.quality || "unknown"}`;
    case "plant_feedback": {
      const pump = p.pump_running ? "pump running" : "PUMP STOPPED";
      return `${Number(p.actual_delivery_mg_s).toFixed(2)} mg/s · ${Number(p.flow_l_s).toFixed(2)} L/s · ${Number(p.modeled_residual_mg_l).toFixed(4)} mg/L · ${pump}`;
    }
    case "dose_request":
      return `${p.actor_id} requested ${p.requested_feed_mg_s} mg/s (${p.request_id})`;
    case "dose_approval":
      return `${p.approver_id} approved ${p.approved_feed_mg_s} mg/s (${p.approval_id})`;
    case "command":
      return `${p.actor_id} sent ${p.requested_feed_mg_s} mg/s${p.lab_unapproved ? " [lab-unapproved]" : ""}`;
    case "acknowledgement":
      return `${p.accepted ? "accepted" : "rejected"} ${p.accepted_feed_mg_s} mg/s (${p.command_id})`;
    case "lab_action":
      return `${p.actor_id} · ${p.action}: ${p.reason}`;
    case "source_heartbeat":
      return `status: ${p.status}${p.reason ? ` (${p.reason})` : ""}`;
    default:
      return event.event_type;
  }
}

async function inspectReceipt(receiptId, scrollToPanel) {
  selectedReceiptId = receiptId;
  const summaryBox = $("receipt-summary");
  const rawPre = $("receipt");
  summaryBox.replaceChildren(el("p", "Loading saved receipt from SQLite…", "muted"));
  try {
    const receipt = await apiGet("/api/receipts/" + encodeURIComponent(receiptId));
    const bytes = Uint8Array.from(atob(receipt.original_body_base64), (c) => c.charCodeAt(0));
    const utf8Text = new TextDecoder("utf-8", { fatal: false }).decode(bytes);
    let parsed = null;
    try {
      parsed = JSON.parse(utf8Text);
    } catch (_ignored) {
      parsed = null;
    }

    summaryBox.replaceChildren();
    const topRow = el("div", "", "finding-headline");
    topRow.append(
      el("span", parsed ? parsed.source_id || "retained record" : "non-JSON original", "badge " + (receipt.validation_errors.length ? "FAIL" : "fresh")),
      el("span", parsed ? parsed.event_type || "unknown event" : "malformed wire bytes", "badge")
    );
    summaryBox.append(topRow);

    if (parsed) {
      summaryBox.append(el("p", summarizePayload(parsed), "finding-reason"));
    } else {
      summaryBox.append(el("p", "Original bytes could not be parsed as valid JSON and were safely retained without entering correlation.", "finding-reason"));
    }

    const grid = el("div", "", "kv-grid");
    grid.append(
      kvItem("Receipt ID", receipt.receipt_id),
      kvItem("Collector Receipt UTC", receipt.received_at_utc),
      kvItem("Original Sample UTC", parsed?.source_timestamp_utc || "Not trustworthy / absent"),
      kvItem("Simulation Step", parsed?.sim_step !== undefined ? `Step ${parsed.sim_step}` : "--"),
      kvItem("Change ID", parsed?.change_id || "null (ordinary observation)"),
      kvItem("SHA-256 Digest", receipt.body_sha256.slice(0, 24) + "…")
    );
    summaryBox.append(grid);

    if (receipt.validation_errors && receipt.validation_errors.length) {
      for (const err of receipt.validation_errors) {
        const errBox = el("div", "", "alert-item");
        errBox.append(
          el("div", `Validation error (${err.code})`, "alert-title"),
          el("div", err.message, "alert-detail")
        );
        summaryBox.append(errBox);
      }
    }

    rawPre.textContent = JSON.stringify(
      { ...receipt, original_body_utf8_preview: utf8Text },
      null,
      2
    );

    if (scrollToPanel) {
      $("panel-receipt").scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  } catch (err) {
    summaryBox.replaceChildren(el("p", `Could not load receipt: ${err.message}`, "muted"));
    rawPre.textContent = err.message;
  }
}

/* --------------------------------------------------------------------------
   Investigator Escalation & Disposition Workflow (Session-only, Read-Only API)
   -------------------------------------------------------------------------- */
function renderEscalationPanel(populateForm) {
  const box = $("escalation-summary");
  const timelineBox = $("disp-timeline");
  box.replaceChildren();
  timelineBox.replaceChildren();

  const incident = selectedIncidentId ? currentIncidents.get(selectedIncidentId) : null;
  if (!incident) {
    box.append(el("p", "No active anomaly selected. When a threat or anomaly occurs, click Triage / Escalate on any alert card to inspect routing guidance and record an investigator disposition.", "muted"));
    return;
  }

  const dispositions = loadDispositions();
  const state = dispositions[incident.id] || {
    status: "NEW",
    investigator: "",
    owner: incident.threat?.escalation_target || "Plant Operations Supervisor",
    notes: "",
    history: [],
  };

  const head = el("div", "", "finding-headline");
  if (incident.threat) {
    head.append(
      el("span", `${incident.threat.code} · ${incident.threat.severity}`, "badge threat"),
      el("span", incident.threat.name, "badge")
    );
  }
  head.append(
    el("span", incident.badge, "badge " + incident.badge),
    el("span", `DISPOSITION: ${state.status}`, "badge disp-" + state.status)
  );
  box.append(head, el("p", incident.detail, "finding-reason"));

  if (incident.threat) {
    const route = el("div", "", "escalation-route");
    route.append(
      el("div", `Escalation Target: ${incident.threat.escalation_target} (Target SLA: ${incident.threat.sla_minutes} min)`, ""),
      el("div", `Recommended Action: ${incident.threat.recommended_action}`, "muted")
    );
    box.append(route);
  }

  const grid = el("div", "", "kv-grid");
  grid.append(
    kvItem("Incident Key", incident.id),
    kvItem("Run ID", incident.runId || "--"),
    kvItem("Detection Rule", incident.ruleId || "source/validation"),
    kvItem("Supporting Receipts", String((incident.receiptIds || []).length))
  );
  box.append(grid);

  if (incident.receiptIds && incident.receiptIds.length) {
    const links = el("div", "", "evidence-links");
    incident.receiptIds.slice(0, 6).forEach((rid, idx) => {
      links.append(makeProofButton(rid, idx === 0 ? "Primary receipt proof" : `Receipt #${idx + 1}`));
    });
    box.append(links);
  }

  if (populateForm) {
    $("disp-status").value = state.status;
    $("disp-investigator").value = state.investigator || "";
    $("disp-owner").value = state.owner || incident.threat?.escalation_target || "";
    $("disp-notes").value = state.notes || "";
    $("disp-feedback").textContent = "Passive boundary preserved: triage notes stay in this investigator session and never modify immutable SQLite source receipts or send plant commands.";
  }

  if (state.history && state.history.length) {
    timelineBox.append(el("div", `Disposition Audit Trail (${state.history.length})`, "trail-heading"));
    for (const entry of state.history.slice().reverse()) {
      const who = entry.investigator ? ` by ${entry.investigator}` : "";
      const target = entry.owner ? ` → ${entry.owner}` : "";
      const note = entry.notes ? ` — "${entry.notes}"` : "";
      timelineBox.append(el("div", `${shortTime(entry.at_utc)} · ${entry.status}${who}${target}${note}`, "disp-entry"));
    }
  }
}

function selectIncident(incidentId, scrollToPanel) {
  selectedIncidentId = incidentId;
  renderEscalationPanel(true);
  if (scrollToPanel) {
    $("panel-escalation").scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
}

function recordDisposition(forcedStatus) {
  const incident = selectedIncidentId ? currentIncidents.get(selectedIncidentId) : null;
  if (!incident) {
    $("disp-feedback").textContent = "Select an alert or anomaly first before recording a disposition.";
    return;
  }
  const dispositions = loadDispositions();
  const prev = dispositions[incident.id] || { history: [] };
  const status = forcedStatus || $("disp-status").value;
  const investigator = $("disp-investigator").value.trim() || "Investigator";
  const owner = $("disp-owner").value.trim() || incident.threat?.escalation_target || "Plant Operations Supervisor";
  const notes = $("disp-notes").value.trim() || (forcedStatus === "ESCALATED" ? "Escalated immediately via 1-click workflow." : "");
  const nowUtc = new Date().toISOString();
  const next = {
    status,
    investigator,
    owner,
    notes,
    updated_at_utc: nowUtc,
    history: [...(prev.history || []), { at_utc: nowUtc, status, investigator, owner, notes }],
  };
  dispositions[incident.id] = next;
  saveDispositions(dispositions);
  $("disp-status").value = status;
  $("disp-feedback").textContent = `Saved disposition ${status} at ${shortTime(nowUtc)} (session triage record; SQLite evidence untouched).`;
  renderEscalationPanel(false);
  if (lastSummaryData) {
    const latestFinding = lastSummaryData.findings[0] || null;
    renderAlertsAndIssues(
      lastSummaryData.sources,
      latestFinding,
      lastSummaryData.changes,
      lastSummaryData.assurance,
      lastSummaryData.errors,
      lastSummaryData.simulation_paused,
      lastSummaryData.pause_reason,
      lastSummaryData.run_id
    );
  }
}

async function exportIncidentBrief() {
  const incident = selectedIncidentId ? currentIncidents.get(selectedIncidentId) : null;
  if (!incident) {
    $("disp-feedback").textContent = "Select an incident first to export its forensic evidence brief.";
    return;
  }
  $("disp-feedback").textContent = "Gathering immutable original receipts from SQLite for forensic export…";
  const dispositions = loadDispositions();
  const receipts = [];
  for (const rid of (incident.receiptIds || []).slice(0, 10)) {
    try {
      receipts.push(await apiGet("/api/receipts/" + encodeURIComponent(rid)));
    } catch (err) {
      receipts.push({ receipt_id: rid, fetch_error: err.message });
    }
  }
  const bundle = {
    export_kind: "doseproof_investigator_incident_brief",
    exported_at_utc: new Date().toISOString(),
    passive_boundary_notice: "Generated from read-only DoseProof evidence API. Original SQLite receipts are immutable and no plant control commands were sent.",
    incident,
    disposition: dispositions[incident.id] || { status: "NEW", history: [] },
    immutable_original_receipts: receipts,
  };
  const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `doseproof-incident-${(incident.threat?.code || "alert").toLowerCase()}-${Date.now()}.json`;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  $("disp-feedback").textContent = `Exported forensic brief (${receipts.length} immutable original receipt${receipts.length === 1 ? "" : "s"} included).`;
}

/* --------------------------------------------------------------------------
   Custom Vector SVG Chart Renderers (Zero external dependencies, CSP-safe)
   -------------------------------------------------------------------------- */
function renderLineChart(container, seriesList, options = {}) {
  container.replaceChildren();
  const allPoints = seriesList.flatMap((s) => s.points);
  if (!allPoints.length) {
    container.append(el("div", options.emptyText || "Waiting for saved observations…", "chart-empty"));
    return;
  }

  const W = 340;
  const H = 148;
  const pad = { top: 12, right: 12, bottom: 24, left: 42 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  const steps = allPoints.map((p) => p.step);
  const minStep = Math.min(...steps);
  const maxStep = Math.max(...steps);
  const stepSpan = Math.max(1, maxStep - minStep);

  const values = allPoints.map((p) => p.value);
  if (typeof options.refLine === "number") values.push(options.refLine);
  let yMin = options.minY !== undefined ? options.minY : Math.min(...values);
  let yMax = options.maxY !== undefined ? options.maxY : Math.max(...values);
  if (options.minY === undefined || options.maxY === undefined) {
    if (yMax - yMin < (options.minSpan || 0.04)) {
      const mid = (yMax + yMin) / 2;
      const half = (options.minSpan || 0.04) / 2;
      yMin = options.minY !== undefined ? options.minY : Math.max(0, mid - half);
      yMax = options.maxY !== undefined ? options.maxY : Math.max(yMin + (options.minSpan || 0.04), mid + half);
    } else {
      const margin = (yMax - yMin) * 0.14;
      if (options.minY === undefined) yMin = Math.max(0, yMin - margin);
      if (options.maxY === undefined) yMax = yMax + margin;
    }
  }

  const xOf = (step) => pad.left + ((step - minStep) / stepSpan) * plotW;
  const yOf = (val) => pad.top + plotH - ((val - yMin) / (yMax - yMin)) * plotH;

  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": options.ariaLabel || "Telemetry chart" });

  const defs = svgEl("defs");
  seriesList.forEach((s, idx) => {
    if (!s.area) return;
    const grad = svgEl("linearGradient", { id: `grad-${options.id}-${idx}`, x1: "0", y1: "0", x2: "0", y2: "1" });
    grad.append(
      svgEl("stop", { offset: "0%", "stop-color": s.color, "stop-opacity": "0.28" }),
      svgEl("stop", { offset: "100%", "stop-color": s.color, "stop-opacity": "0.02" })
    );
    defs.append(grad);
  });
  svg.append(defs);

  const ticks = 4;
  const decimals = options.decimals !== undefined ? options.decimals : 2;
  for (let i = 0; i <= ticks; i += 1) {
    const frac = i / ticks;
    const val = yMin + (yMax - yMin) * (1 - frac);
    const y = pad.top + plotH * frac;
    svg.append(svgEl("line", {
      x1: pad.left, y1: y.toFixed(1), x2: W - pad.right, y2: y.toFixed(1),
      stroke: "#1d3245", "stroke-width": "1",
    }));
    const lbl = svgEl("text", {
      x: pad.left - 6, y: (y + 3.5).toFixed(1),
      "text-anchor": "end", fill: "#7a95aa", "font-size": "9.5", "font-family": "monospace",
    });
    lbl.textContent = val.toFixed(decimals);
    svg.append(lbl);
  }

  if (typeof options.refLine === "number") {
    const ry = yOf(options.refLine);
    svg.append(svgEl("line", {
      x1: pad.left, y1: ry.toFixed(1), x2: W - pad.right, y2: ry.toFixed(1),
      stroke: "#f59e0b", "stroke-width": "1.2", "stroke-dasharray": "4 3",
    }));
  }

  const xTicks = minStep === maxStep ? [minStep] : [minStep, Math.round((minStep + maxStep) / 2), maxStep];
  for (const st of xTicks) {
    const tx = xOf(st);
    const lbl = svgEl("text", {
      x: tx.toFixed(1), y: H - 6,
      "text-anchor": st === minStep ? "start" : st === maxStep ? "end" : "middle",
      fill: "#7a95aa", "font-size": "9.5", "font-family": "monospace",
    });
    lbl.textContent = `s${st}`;
    svg.append(lbl);
  }

  seriesList.forEach((s, idx) => {
    if (!s.points.length) return;
    const coords = s.points.map((p) => [xOf(p.step), yOf(p.value)]);
    if (s.area && coords.length > 1) {
      const firstX = coords[0][0].toFixed(1);
      const lastX = coords[coords.length - 1][0].toFixed(1);
      const baseY = (pad.top + plotH).toFixed(1);
      const linePath = coords.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
      svg.append(svgEl("path", {
        d: `${linePath} L${lastX},${baseY} L${firstX},${baseY} Z`,
        fill: `url(#grad-${options.id}-${idx})`,
      }));
    }
    if (coords.length > 1) {
      const d = coords.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
      const pathAttrs = {
        d, fill: "none", stroke: s.color,
        "stroke-width": s.width || "1.9", "stroke-linejoin": "round", "stroke-linecap": "round",
      };
      if (s.dashed) pathAttrs["stroke-dasharray"] = "4 3";
      svg.append(svgEl("path", pathAttrs));
    }
    const [lx, ly] = coords[coords.length - 1];
    svg.append(svgEl("circle", { cx: lx.toFixed(1), cy: ly.toFixed(1), r: "3.4", fill: s.color, stroke: "#0e1b27", "stroke-width": "1.2" }));
  });

  container.append(svg);
}

function renderBarChart(container, points, options = {}) {
  container.replaceChildren();
  if (!points.length) {
    container.append(el("div", options.emptyText || "Waiting for delivery records…", "chart-empty"));
    return;
  }

  const slice = points.slice(-18);
  const W = 340;
  const H = 148;
  const pad = { top: 12, right: 12, bottom: 24, left: 42 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  const yMax = Math.max(25, ...slice.map((p) => p.value)) * 1.1;
  const yOf = (val) => pad.top + plotH - (val / yMax) * plotH;

  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": options.ariaLabel || "Delivery bar chart" });

  for (let i = 0; i <= 4; i += 1) {
    const frac = i / 4;
    const val = yMax * (1 - frac);
    const y = pad.top + plotH * frac;
    svg.append(svgEl("line", {
      x1: pad.left, y1: y.toFixed(1), x2: W - pad.right, y2: y.toFixed(1),
      stroke: "#1d3245", "stroke-width": "1",
    }));
    const lbl = svgEl("text", {
      x: pad.left - 6, y: (y + 3.5).toFixed(1),
      "text-anchor": "end", fill: "#7a95aa", "font-size": "9.5", "font-family": "monospace",
    });
    lbl.textContent = val.toFixed(0);
    svg.append(lbl);
  }

  const slotW = plotW / slice.length;
  const barW = Math.max(4, Math.min(18, slotW * 0.64));
  const centers = [];

  slice.forEach((pt, idx) => {
    const cx = pad.left + slotW * (idx + 0.5);
    const y = yOf(pt.value);
    const h = Math.max(1.5, pad.top + plotH - y);
    const color = pt.pumpRunning === false ? "#f87171" : pt.value > 17.5 ? "#f59e0b" : "#38bdf8";
    svg.append(svgEl("rect", {
      x: (cx - barW / 2).toFixed(1), y: y.toFixed(1),
      width: barW.toFixed(1), height: h.toFixed(1),
      rx: "2", fill: color, opacity: "0.86",
    }));
    centers.push([cx, y]);
  });

  if (centers.length > 1) {
    const d = centers.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
    svg.append(svgEl("path", {
      d, fill: "none", stroke: "#34d399", "stroke-width": "1.6", "stroke-linejoin": "round",
    }));
  }

  const labelIndices = slice.length === 1 ? [0] : [0, Math.floor((slice.length - 1) / 2), slice.length - 1];
  for (const idx of new Set(labelIndices)) {
    const cx = pad.left + slotW * (idx + 0.5);
    const lbl = svgEl("text", {
      x: cx.toFixed(1), y: H - 6, "text-anchor": "middle",
      fill: "#7a95aa", "font-size": "9.5", "font-family": "monospace",
    });
    lbl.textContent = `s${slice[idx].step}`;
    svg.append(lbl);
  }

  container.append(svg);
}

/* --------------------------------------------------------------------------
   Build Real Series from Saved Events
   -------------------------------------------------------------------------- */
function extractSeries(chartEvents, changes) {
  const byStep = new Map();
  for (const row of chartEvents) {
    const e = row.event;
    if (!e || typeof e.sim_step !== "number") continue;
    if (!byStep.has(e.sim_step)) byStep.set(e.sim_step, {});
    const bucket = byStep.get(e.sim_step);
    if (e.event_type === "plant_feedback" && e.source_id === "plant-model") {
      bucket.plant = e.payload;
    } else if (e.event_type === "sensor_observation" && e.source_id === "sensor-a") {
      bucket.a = e.payload;
    } else if (e.event_type === "sensor_observation" && e.source_id === "sensor-b") {
      bucket.b = e.payload;
    }
  }

  const orderedSteps = [...byStep.keys()].sort((a, b) => a - b).slice(-45);
  const sensorA = [];
  const sensorB = [];
  const modelRes = [];
  const deltaA = [];
  const deltaB = [];
  const flow = [];
  const delivery = [];

  for (const step of orderedSteps) {
    const b = byStep.get(step);
    if (b.a && typeof b.a.value === "number") sensorA.push({ step, value: b.a.value });
    if (b.b && typeof b.b.value === "number") sensorB.push({ step, value: b.b.value });
    if (b.plant) {
      modelRes.push({ step, value: b.plant.modeled_residual_mg_l });
      flow.push({ step, value: b.plant.flow_l_s });
      delivery.push({ step, value: b.plant.actual_delivery_mg_s, pumpRunning: b.plant.pump_running });
      if (b.a && typeof b.a.value === "number") {
        deltaA.push({ step, value: Math.abs(b.a.value - b.plant.modeled_residual_mg_l) });
      }
      if (b.b && typeof b.b.value === "number") {
        deltaB.push({ step, value: Math.abs(b.b.value - b.plant.modeled_residual_mg_l) });
      }
    }
  }

  const latestChangeActions = changes.length && changes[0].actions ? changes[0].actions : [];
  return { orderedSteps, sensorA, sensorB, modelRes, deltaA, deltaB, flow, delivery, latestChangeActions };
}

function makeFlowNode(label, value, cls) {
  const node = el("div", "", "flow-node");
  node.append(el("div", label, "flow-node-label"), el("div", value, cls ? `flow-node-val ${cls}` : "flow-node-val"));
  return node;
}

function renderFlowLanes(sourcesMap, finding, latestChangeActions, simulationPaused) {
  const plantSrc = sourcesMap.get("plant-model");
  const aSrc = sourcesMap.get("sensor-a");
  const bSrc = sourcesMap.get("sensor-b");

  const dosingBox = $("lane-dosing");
  dosingBox.replaceChildren();
  if (plantSrc && plantSrc.sample) {
    const p = plantSrc.sample.payload;
    const nodes = [
      makeFlowNode("Pump", simulationPaused ? "PAUSED" : (p.pump_running ? "RUNNING" : "STOPPED")),
      el("span", "→", "flow-arrow"),
      makeFlowNode("Actual Delivery", `${p.actual_delivery_mg_s.toFixed(2)} mg/s`),
      el("span", "→", "flow-arrow"),
      makeFlowNode("Flow", `${p.flow_l_s.toFixed(2)} L/s`),
      el("span", "→", "flow-arrow"),
      makeFlowNode("Modeled Water", `${p.modeled_residual_mg_l.toFixed(4)} mg/L`),
      makeProofButton(plantSrc.receipt_id, "Proof"),
    ];
    dosingBox.append(...nodes);
  } else {
    dosingBox.append(makeFlowNode("Plant Feedback", "No saved sample"));
  }

  const sensorBox = $("lane-sensors");
  sensorBox.replaceChildren();
  for (const [label, src] of [["Sensor A", aSrc], ["Sensor B", bSrc]]) {
    const chip = el("div", "", "sensor-chip");
    const info = el("div", "", "");
    if (src && src.sample) {
      const p = src.sample.payload;
      const shownState = simulationPaused ? "paused" : src.state;
      info.append(
        el("div", `${label} (${shownState})`, "flow-node-label"),
        el("div", `${p.value.toFixed(3)} mg/L · ${p.quality} · ${src.age_seconds.toFixed(1)}s`, "flow-node-val")
      );
      chip.append(info, makeProofButton(src.receipt_id, "Proof"));
    } else {
      info.append(el("div", label, "flow-node-label"), el("div", "Unavailable", "flow-node-val"));
      chip.append(info);
    }
    sensorBox.append(chip);
  }

  const findingBox = $("finding");
  findingBox.replaceChildren();
  if (!finding) {
    findingBox.append(el("p", "No saved finding yet. Waiting for a complete same-step observation set.", "muted"));
  } else {
    const head = el("div", "", "finding-headline");
    head.append(
      el("span", statusFriendly(finding.status), "badge " + finding.status),
      el("span", `Step ${finding.sim_step}`, "badge"),
      el("span", `Confidence: ${finding.confidence}`, "badge"),
      el("span", `Urgency: ${finding.urgency}`, "badge")
    );
    if (finding.threat) {
      head.append(el("span", `${finding.threat.code} · ${finding.threat.severity}`, "badge threat"));
    }
    const links = el("div", "", "evidence-links");
    for (const rec of finding.supporting_records || []) {
      links.append(makeProofButton(rec.receipt_id, `${rec.source_id} evidence`));
    }
    findingBox.append(head, el("p", finding.reason, "finding-reason"), links);
  }

  const actionsWrap = $("lane-actions-wrap");
  const actionsBox = $("lane-actions");
  actionsBox.replaceChildren();
  if (latestChangeActions.length) {
    actionsWrap.hidden = false;
    latestChangeActions.slice(-6).forEach((row, idx) => {
      if (idx > 0) actionsBox.append(el("span", "→", "flow-arrow"));
      actionsBox.append(
        makeFlowNode(`${ACTION_LABEL[row.event.event_type] || row.event.event_type} (s${row.event.sim_step})`, summarizePayload(row.event)),
        makeProofButton(row.receipt_id, "Proof")
      );
    });
  } else {
    actionsWrap.hidden = true;
  }
}

/* --------------------------------------------------------------------------
   Change & Lab Fault Assurance + Autonomous Checks
   -------------------------------------------------------------------------- */
function appendStatusHistory(container, finding) {
  const history = finding.status_history || [];
  if (history.length <= 1) return;
  container.append(el("div", `Verdict transitions (${history.length})`, "trail-heading"));
  const ul = el("ul", "", "history-trail");
  for (const item of history) {
    ul.append(el("li", `${shortTime(item.recorded_at_utc)} · ${item.status} — ${item.reason}`));
  }
  container.append(ul);
}

function incidentKeyForFinding(runId, finding, fallbackIndex) {
  return `${runId || "run"}:${finding.rule_id}:${finding.change_id || finding.missing_source || finding.sim_step || finding.equipment_id || fallbackIndex}`;
}

function renderChanges(changes, runId) {
  const snapshot = JSON.stringify(changes);
  if (snapshot === changesSnapshot) return;
  changesSnapshot = snapshot;

  const container = $("changes");
  const expanded = new Map([...container.querySelectorAll("details.change-card")].map((d) => [d.dataset.id, d.open]));
  container.replaceChildren();

  const alertFindings = changes.filter((f) => f.status === "FAIL" || f.status === "UNVERIFIED");
  $("action-alerts").textContent = alertFindings.length
    ? `Attention: ${alertFindings.map((f) => `${f.threat ? f.threat.code + " · " : ""}${f.status} (${f.change_id}) — ${f.reason}`).join(" ")}`
    : "";

  if (!changes.length) {
    container.append(el("p", "No change or lab fault findings recorded for this run yet.", "muted"));
    return;
  }

  changes.forEach((finding, index) => {
    const card = document.createElement("details");
    card.className = "change-card " + (finding.status === "FAIL" ? "is-fail" : finding.status === "PASS" ? "is-pass" : "");
    card.dataset.id = finding.change_id || `${finding.rule_id}-${index}`;
    card.open = expanded.get(card.dataset.id) ?? index === 0;

    const summary = document.createElement("summary");
    summary.append(el("span", finding.status, "badge " + finding.status));
    if (finding.threat) {
      summary.append(el("span", finding.threat.code, "badge threat"));
    }
    summary.append(
      el("span", `${finding.threat ? finding.threat.name : (RULE_TITLE[finding.rule_id] || finding.rule_id)} · ${finding.change_id}`, "change-card-title")
    );

    const body = el("div", "", "change-card-body");
    body.append(
      el("p", finding.reason, "finding-reason"),
      el("p", `${finding.scope} · Confidence: ${finding.confidence} · Urgency: ${finding.urgency}`, "fine-print")
    );

    if (finding.threat) {
      const route = el("div", "", "escalation-route");
      route.append(
        el("strong", `${finding.threat.code} (${finding.threat.severity}) → Escalate to: ${finding.threat.escalation_target} (SLA ${finding.threat.sla_minutes} min)`),
        el("span", finding.threat.recommended_action, "muted")
      );
      const actRow = el("div", "", "alert-actions");
      actRow.append(makeTriageButton(incidentKeyForFinding(runId, finding, index), "Open Escalation / Disposition"));
      route.append(actRow);
      body.append(route);
    }

    if (finding.actions && finding.actions.length) {
      body.append(el("div", "Recorded action chain", "trail-heading"));
      const ol = el("ol", "", "action-trail");
      for (const row of finding.actions) {
        const li = el("li", `${ACTION_LABEL[row.event.event_type] || row.event.event_type} · ${summarizePayload(row.event)} · step ${row.event.sim_step} `);
        li.append(makeProofButton(row.receipt_id, "Original action"));
        ol.append(li);
      }
      body.append(ol);
    }

    const conflictLinks = (finding.supporting_records || []).filter((r) => r.meaning);
    if (conflictLinks.length) {
      const links = el("div", "", "evidence-links");
      for (const rec of conflictLinks) {
        links.append(makeProofButton(rec.receipt_id, rec.meaning));
      }
      body.append(links);
    }

    appendStatusHistory(body, finding);

    if (finding.observations && finding.observations.length) {
      body.append(el("div", `Separate same-run observation window (${finding.observations.length} samples)`, "trail-heading"));
      const ul = el("ul", "", "obs-trail");
      for (const row of finding.observations) {
        const ev = row.event;
        const p = ev.payload;
        const reading = ev.event_type === "plant_feedback"
          ? `${Number(p.actual_delivery_mg_s).toFixed(2)} mg/s delivered · ${Number(p.modeled_residual_mg_l).toFixed(4)} mg/L modeled`
          : `${Number(p.value).toFixed(3)} mg/L · ${p.quality}`;
        const li = el("li", `Step ${ev.sim_step} · ${ev.source_id} · ${reading} `);
        li.append(makeProofButton(row.receipt_id, "Original sample"));
        ul.append(li);
      }
      body.append(ul);
    }

    card.append(summary, body);
    container.append(card);
  });
}

function renderAssurance(assuranceItems, runId) {
  const snapshot = JSON.stringify(assuranceItems);
  if (snapshot === assuranceSnapshot) return;
  assuranceSnapshot = snapshot;

  const container = $("assurance");
  const expanded = new Map([...container.querySelectorAll("details.change-card")].map((d) => [d.dataset.id, d.open]));
  container.replaceChildren();

  if (!assuranceItems.length) {
    container.append(el("p", "No autonomous fault, concealed-activity, or delayed-response findings for this run yet.", "muted"));
    return;
  }

  assuranceItems.forEach((finding, index) => {
    const card = document.createElement("details");
    const key = incidentKeyForFinding(runId, finding, index);
    card.className = "change-card " + (finding.status === "FAIL" ? "is-fail" : finding.status === "PASS" ? "is-pass" : "");
    card.dataset.id = key;
    card.open = expanded.get(key) ?? index === 0;

    const baseName = finding.threat ? finding.threat.name : (RULE_TITLE[finding.rule_id] || finding.rule_id);
    const label = finding.change_id ? `${baseName} · ${finding.change_id}` : baseName;
    const summary = document.createElement("summary");
    summary.append(el("span", finding.status, "badge " + finding.status));
    if (finding.threat) {
      summary.append(el("span", finding.threat.code, "badge threat"));
    }
    summary.append(el("span", label, "change-card-title"));

    const body = el("div", "", "change-card-body");
    body.append(
      el("p", finding.reason, "finding-reason"),
      el("p", `${finding.scope} · Confidence: ${finding.confidence} · Urgency: ${finding.urgency}`, "fine-print")
    );

    if (finding.threat) {
      const route = el("div", "", "escalation-route");
      route.append(
        el("strong", `${finding.threat.code} (${finding.threat.severity}) → Escalate to: ${finding.threat.escalation_target} (SLA ${finding.threat.sla_minutes} min)`),
        el("span", finding.threat.recommended_action, "muted")
      );
      const actRow = el("div", "", "alert-actions");
      actRow.append(makeTriageButton(key, "Open Escalation / Disposition"));
      route.append(actRow);
      body.append(route);
    }

    appendStatusHistory(body, finding);

    if (finding.supporting_records && finding.supporting_records.length) {
      const links = el("div", "", "evidence-links");
      for (const rec of finding.supporting_records.slice(0, 6)) {
        links.append(makeProofButton(rec.receipt_id, `${rec.source_id} evidence`));
      }
      if (finding.supporting_records.length > 6) {
        links.append(el("span", `+${finding.supporting_records.length - 6} more receipts`, "badge"));
      }
      body.append(links);
    }

    card.append(summary, body);
    container.append(card);
  });
}

/* --------------------------------------------------------------------------
   Alerts, System Health, Events Table & Top Banner
   -------------------------------------------------------------------------- */
function renderAlertsAndIssues(sources, finding, changes, assuranceItems, errors, simulationPaused, pauseReason, runId) {
  const criticalItems = [];
  const warningItems = [];
  const nextIncidents = new Map();

  const register = (item, isCritical) => {
    nextIncidents.set(item.id, item);
    if (isCritical) criticalItems.push(item);
    else warningItems.push(item);
  };

  if (simulationPaused) {
    warningItems.push({
      id: `${runId || "run"}:paused`,
      title: "SIMULATION PAUSED",
      detail: pauseReason
        ? `${pauseReason}. Retained readings below are historical from before the pause.`
        : "Operator paused the simulation. No new ticks are expected until resumed.",
      badge: "paused",
      receiptIds: [],
      triageable: false,
    });
  } else {
    for (const s of sources) {
      if (s.state === "unavailable" || s.state === "clock_skew") {
        register({
          id: `${runId || "run"}:source:${s.source_id}:${s.state}`,
          runId,
          ruleId: "source-freshness",
          title: `${s.source_id} is ${s.state.toUpperCase()}`,
          detail: s.age_seconds === null
            ? "No valid saved sample exists for this run."
            : `Last original sample is ${s.age_seconds.toFixed(1)}s old. Retained values are not fresh measurements.`,
          badge: s.state,
          receiptIds: s.receipt_id ? [s.receipt_id] : [],
          threat: {
            code: "THREAT-03",
            name: "Sensor / Telemetry Unavailability",
            severity: "HIGH",
            escalation_target: "Instrumentation Lead & Shift Operator",
            sla_minutes: 10,
            recommended_action: `Verify ${s.source_id} connectivity and physical power; do not rely on aged values.`,
          },
          triageable: true,
        }, true);
      } else if (s.state === "stale" || s.state === "unreliable") {
        register({
          id: `${runId || "run"}:source:${s.source_id}:${s.state}`,
          runId,
          ruleId: "source-freshness",
          title: `${s.source_id} is ${s.state.toUpperCase()}`,
          detail: `Original sample age is ${s.age_seconds !== null ? s.age_seconds.toFixed(1) + "s" : "--"}; quality: ${s.sample?.payload?.quality || "n/a"}.`,
          badge: s.state,
          receiptIds: s.receipt_id ? [s.receipt_id] : [],
          threat: null,
          triageable: true,
        }, false);
      }
    }
  }

  if (finding && finding.status === "FAIL") {
    register({
      id: incidentKeyForFinding(runId, finding, 0),
      runId,
      ruleId: finding.rule_id,
      title: finding.threat ? `${finding.threat.code} · ${finding.threat.name}` : `Discrepancy at step ${finding.sim_step}`,
      detail: finding.reason,
      badge: "FAIL",
      threat: finding.threat || null,
      receiptIds: (finding.supporting_records || []).map((r) => r.receipt_id).filter(Boolean),
      triageable: true,
    }, true);
  } else if (finding && (finding.status === "UNVERIFIED" || finding.status === "PENDING")) {
    register({
      id: incidentKeyForFinding(runId, finding, 0),
      runId,
      ruleId: finding.rule_id,
      title: finding.threat ? `${finding.threat.code} · ${finding.threat.name}` : `${finding.status} at step ${finding.sim_step}`,
      detail: finding.reason,
      badge: finding.status,
      threat: finding.threat || null,
      receiptIds: (finding.supporting_records || []).map((r) => r.receipt_id).filter(Boolean),
      triageable: true,
    }, false);
  }

  [...changes, ...assuranceItems].forEach((item, idx) => {
    if (item.status === "FAIL" || item.status === "UNVERIFIED" || (item.status === "PENDING" && item.threat)) {
      const id = incidentKeyForFinding(runId, item, idx);
      register({
        id,
        runId,
        ruleId: item.rule_id,
        title: item.threat
          ? `${item.threat.code} · ${item.threat.name}`
          : `${RULE_TITLE[item.rule_id] || item.rule_id}${item.change_id ? ` (${item.change_id})` : ""}`,
        detail: item.reason,
        badge: item.status,
        threat: item.threat || null,
        receiptIds: (item.supporting_records || []).map((r) => r.receipt_id).filter(Boolean),
        triageable: true,
      }, item.status === "FAIL" || item.threat?.severity === "CRITICAL");
    }
  });

  for (const err of errors) {
    const isConflict = err.code === "event_identity_conflict";
    register({
      id: `error:${err.error_id}`,
      runId,
      ruleId: err.code,
      title: isConflict ? "THREAT-03 · Record Tampering (Identity Conflict)" : `Retained error: ${err.code}`,
      detail: `${err.message} (${shortTime(err.recorded_at_utc)})`,
      badge: isConflict ? "FAIL" : "warn",
      threat: isConflict ? {
        code: "THREAT-03",
        name: "Attempted Overwrite / Conflicting Source Identity",
        severity: "CRITICAL",
        escalation_target: "OT Security & Forensic Investigator",
        sla_minutes: 5,
        recommended_action: "Original receipt was preserved and conflicting payload was isolated; inspect both raw receipts.",
      } : null,
      receiptIds: err.receipt_id ? [err.receipt_id] : [],
      triageable: true,
    }, isConflict);
  }

  currentIncidents = nextIncidents;
  const dispositions = loadDispositions();
  const triagedCount = [...currentIncidents.keys()].filter((id) => {
    const st = dispositions[id]?.status;
    return st && st !== "NEW";
  }).length;

  // Auto-select first critical/triageable incident when none is selected or run switched
  if (!selectedIncidentId || !currentIncidents.has(selectedIncidentId)) {
    const first = [...criticalItems, ...warningItems].find((x) => x.triageable);
    selectedIncidentId = first ? first.id : null;
    renderEscalationPanel(true);
  } else {
    renderEscalationPanel(false);
  }

  $("count-critical").textContent = String(criticalItems.length);
  $("count-warning").textContent = String(warningItems.length);
  $("count-escalated").textContent = String(triagedCount);
  $("panel-alerts").classList.toggle("has-critical", criticalItems.length > 0);

  const list = $("alert-items");
  list.replaceChildren();
  const combined = [...criticalItems, ...warningItems];
  if (!combined.length) {
    const okBox = el("div", "", "alert-item");
    okBox.append(
      el("div", "No active threats, discrepancies, or validation errors", "alert-title"),
      el("div", "All three sources are fresh and all approval, delayed-response, and audit-trail checks are clean.", "alert-detail")
    );
    list.append(okBox);
    return { criticalCount: 0, warningCount: 0 };
  }

  for (const item of combined.slice(0, 14)) {
    const card = el("div", "", "alert-item");
    const top = el("div", "", "alert-item-top");
    top.append(el("span", item.title, "alert-title"), el("span", item.badge, "badge " + item.badge));
    card.append(top);
    const dispState = dispositions[item.id]?.status;
    if (dispState && dispState !== "NEW") {
      card.append(el("span", `DISPOSITION: ${dispState}`, "badge disp-" + dispState));
    }
    card.append(el("div", item.detail, "alert-detail"));
    if (item.threat) {
      card.append(el("div", `Escalate → ${item.threat.escalation_target} (SLA ${item.threat.sla_minutes} min)`, "fine-print"));
    }
    const actions = el("div", "", "alert-actions");
    if (item.triageable) {
      actions.append(makeTriageButton(item.id, dispState && dispState !== "NEW" ? `Update (${dispState})` : "Triage / Escalate"));
    }
    if (item.receiptIds && item.receiptIds.length) {
      actions.append(makeProofButton(item.receiptIds[0], "Inspect original receipt"));
    }
    if (actions.childNodes.length) card.append(actions);
    list.append(card);
  }

  return { criticalCount: criticalItems.length, warningCount: warningItems.length };
}

function renderSystemHealth(health, sourcesMap, simulationPaused) {
  const container = $("sources");
  container.replaceChildren();

  const aSrc = sourcesMap.get("sensor-a");
  const bSrc = sourcesMap.get("sensor-b");
  const plantSrc = sourcesMap.get("plant-model");

  const freshSensors = [aSrc, bSrc].filter((s) => s && s.state === "fresh").length;
  const sensorTone = simulationPaused ? "is-paused" : (freshSensors === 2 ? "is-ok" : freshSensors === 1 ? "is-warn" : "is-fail");
  const ageText = (src, name) => (!src || src.age_seconds === null) ? `${name}: none` : `${name}: ${simulationPaused ? "paused" : src.state} (${src.age_seconds.toFixed(1)}s)`;

  const makeTile = (name, detail, big, sub, tone, receiptId) => {
    const tile = el("div", "", "health-tile");
    const left = el("div", "", "health-left");
    left.append(el("div", name, "health-name"), el("div", detail, "health-detail"));
    if (receiptId) left.append(makeProofButton(receiptId, "Original"));
    const right = el("div", "", "health-right");
    right.append(el("div", big, `health-big ${tone}`), el("div", sub, "health-sub"));
    tile.append(left, right);
    return tile;
  };

  const plantBig = simulationPaused
    ? "PAUSED"
    : (plantSrc && plantSrc.sample ? (plantSrc.sample.payload.pump_running ? "RUNNING" : "STOPPED") : "NO DATA");
  const plantSub = simulationPaused ? "HEARTBEAT PAUSED" : (plantSrc ? plantSrc.state.toUpperCase() : "UNAVAILABLE");
  const plantTone = simulationPaused
    ? "is-paused"
    : (!plantSrc || !plantSrc.sample || plantSrc.state !== "fresh" ? "is-warn" : (plantSrc.sample.payload.pump_running ? "is-ok" : "is-fail"));

  container.append(
    makeTile(
      "Sensors (A & B)",
      `${ageText(aSrc, "A")} · ${ageText(bSrc, "B")}`,
      simulationPaused ? "PAUSED" : `${freshSensors}/2`,
      simulationPaused ? "HELD AT PAUSE" : (freshSensors === 2 ? "FRESH" : "ATTENTION"),
      sensorTone,
      null
    ),
    makeTile(
      "Plant Model",
      plantSrc && plantSrc.sample
        ? `Step ${plantSrc.sample.sim_step} · age ${plantSrc.age_seconds.toFixed(1)}s · ${plantSrc.sample.payload.flow_l_s.toFixed(1)} L/s`
        : "No saved plant feedback yet",
      plantBig,
      plantSub,
      plantTone,
      plantSrc?.receipt_id || null
    ),
    makeTile(
      "Evidence Store (SQLite RO)",
      `${health.counts.normalized_events} normalized · ${health.counts.verdicts} checks · ${health.counts.validation_errors} errors`,
      health.database === "readable" ? "READABLE" : "OFFLINE",
      `${health.counts.raw_events} RAW RECEIPTS`,
      health.database === "readable" ? "is-ok" : "is-fail",
      null
    )
  );
}

function renderEventsTable(tableEvents) {
  const tbody = $("events");
  tbody.replaceChildren();
  if (!tableEvents.length) {
    const tr = document.createElement("tr");
    const td = el("td", "No saved events match the selected run and filters.", "muted");
    td.colSpan = 6;
    tr.append(td);
    tbody.append(tr);
    return;
  }

  for (const row of tableEvents) {
    const e = row.event;
    const tr = document.createElement("tr");

    const sourceTd = document.createElement("td");
    sourceTd.append(el("strong", e.source_id), el("small", e.event_type));
    tr.append(sourceTd);

    tr.append(el("td", `s${e.sim_step}`, "mono"));
    tr.append(el("td", summarizePayload(e), "detail-cell"));
    tr.append(el("td", shortTime(e.source_timestamp_utc), "mono"));
    tr.append(el("td", shortTime(row.received_at_utc), "mono"));

    const proofTd = document.createElement("td");
    proofTd.append(makeProofButton(row.receipt_id, "Original"));
    tr.append(proofTd);
    tbody.append(tr);
  }
}

function updateTopBanner(sources, finding, changes, assuranceItems, alertSummary, simulationPaused, pauseReason) {
  const globalEl = $("global-status");
  const banner = $("alerts");
  const concerns = sources.filter((s) => s.state !== "fresh");
  const failedAssurance = [...changes, ...assuranceItems].find((f) => f.status === "FAIL");
  const unverifiedThreat = [...changes, ...assuranceItems].find((f) => f.status === "UNVERIFIED" && f.threat);

  globalEl.className = "status-value";
  banner.className = "story-pill";

  if (finding && finding.status === "FAIL") {
    globalEl.textContent = finding.threat ? `${finding.threat.code} · FAIL` : "DISCREPANCY (FAIL)";
    globalEl.classList.add("is-fail");
    banner.classList.add("is-fail");
    banner.textContent = `${finding.threat ? finding.threat.name + " — " : ""}Step ${finding.sim_step}: ${finding.reason}`;
    return;
  }

  if (failedAssurance) {
    globalEl.textContent = failedAssurance.threat ? `${failedAssurance.threat.code} · FAIL` : "ASSURANCE FAIL";
    globalEl.classList.add("is-fail");
    banner.classList.add("is-fail");
    banner.textContent = `${failedAssurance.threat ? failedAssurance.threat.name : (RULE_TITLE[failedAssurance.rule_id] || failedAssurance.rule_id)}: ${failedAssurance.reason}`;
    return;
  }

  if (unverifiedThreat) {
    globalEl.textContent = `${unverifiedThreat.threat.code} · UNVERIFIED`;
    globalEl.classList.add("is-warn");
    banner.classList.add("is-warn");
    banner.textContent = `${unverifiedThreat.threat.name}: ${unverifiedThreat.reason}`;
    return;
  }

  if (simulationPaused) {
    globalEl.textContent = "SIMULATION PAUSED";
    globalEl.classList.add("is-paused");
    banner.classList.add("is-paused");
    banner.textContent = pauseReason
      ? `Simulation is paused (${pauseReason}). Retained values below are historical from before the pause.`
      : "Simulation is paused by the operator. Retained values below are historical from before the pause.";
    return;
  }

  if (concerns.length) {
    const hasSevere = concerns.some((s) => s.state === "unavailable" || s.state === "clock_skew");
    globalEl.textContent = hasSevere ? "SOURCE UNAVAILABLE" : "MONITORING ATTENTION";
    globalEl.classList.add(hasSevere ? "is-fail" : "is-warn");
    banner.classList.add(hasSevere ? "is-fail" : "is-warn");
    banner.textContent =
      "Monitoring attention: " +
      concerns.map((s) => `${s.source_id} is ${s.state}`).join("; ") +
      ". Retained values are not fresh measurements.";
    return;
  }

  if (finding && finding.status === "PASS") {
    globalEl.textContent = alertSummary.criticalCount ? "CHECK ALERTS" : "CONSISTENT (PASS)";
    globalEl.classList.add(alertSummary.criticalCount ? "is-fail" : "is-ok");
    if (alertSummary.warningCount || alertSummary.criticalCount) banner.classList.add("is-warn");
    banner.textContent = `All 3 sources are fresh and step ${finding.sim_step} A/B readings match modeled water within ±0.01 mg/L. Historical consistency only — not approval or water-safety proof.`;
    return;
  }

  if (finding && finding.status === "UNVERIFIED") {
    globalEl.textContent = "UNVERIFIED";
    globalEl.classList.add("is-warn");
    banner.classList.add("is-warn");
    banner.textContent = `Step ${finding.sim_step} is UNVERIFIED: ${finding.reason}`;
    return;
  }

  globalEl.textContent = "WAITING FOR EVIDENCE";
  globalEl.classList.add("is-neutral");
  banner.textContent = "Connected to read-only SQLite storage. Waiting for a complete same-step observation set.";
}

function updateChartsAndMetrics(series, sourcesMap, finding, simulationPaused) {
  const plantSrc = sourcesMap.get("plant-model");
  const aSrc = sourcesMap.get("sensor-a");
  const bSrc = sourcesMap.get("sensor-b");

  const makeLeg = (dotCls, label) => {
    const item = el("span", "", "legend-item");
    item.append(el("span", "", `dot ${dotCls}`), document.createTextNode(label));
    return item;
  };

  // 1. Chlorine Residual (mg/L)
  const latestA = aSrc?.sample?.payload?.value;
  const latestB = bSrc?.sample?.payload?.value;
  const latestModel = plantSrc?.sample?.payload?.modeled_residual_mg_l;
  const headlineRes = latestA !== undefined ? `${latestA.toFixed(3)} mg/L` : latestModel !== undefined ? `${latestModel.toFixed(3)} mg/L` : "-- mg/L";
  $("metric-residual").textContent = headlineRes;
  const resBadge = $("badge-residual");
  const resState = simulationPaused ? "paused" : (aSrc?.state === "fresh" && bSrc?.state === "fresh" ? "fresh" : (aSrc?.state || "unavailable"));
  resBadge.textContent = resState.toUpperCase();
  resBadge.className = "badge " + resState;

  $("legend-residual").replaceChildren(
    makeLeg("dot-emerald", `A: ${latestA !== undefined ? latestA.toFixed(3) : "--"}`),
    makeLeg("dot-cyan", `B: ${latestB !== undefined ? latestB.toFixed(3) : "--"}`),
    makeLeg("dot-amber", `Model: ${latestModel !== undefined ? latestModel.toFixed(3) : "--"}`)
  );

  renderLineChart(
    $("chart-residual"),
    [
      { color: "#34d399", points: series.sensorA, area: true },
      { color: "#38bdf8", points: series.sensorB },
      { color: "#f59e0b", points: series.modelRes, dashed: true, width: "1.5" },
    ],
    { id: "res", decimals: 2, minSpan: 0.1, ariaLabel: "Chlorine residual mg/L trend" }
  );
  $("foot-residual").replaceChildren(
    el("span", "Sensors sample modeled water separately"),
    el("span", series.orderedSteps.length ? `Steps s${series.orderedSteps[0]}–s${series.orderedSteps[series.orderedSteps.length - 1]}` : "Step --")
  );

  // 2. Sensor Agreement (|Sensor - Model|)
  const lastDA = series.deltaA.length ? series.deltaA[series.deltaA.length - 1].value : null;
  const lastDB = series.deltaB.length ? series.deltaB[series.deltaB.length - 1].value : null;
  const maxD = lastDA !== null && lastDB !== null ? Math.max(lastDA, lastDB) : (lastDA ?? lastDB);
  const peakD = Math.max(0.014, ...series.deltaA.map((p) => p.value), ...series.deltaB.map((p) => p.value));
  $("metric-delta").textContent = maxD !== null ? `${maxD.toFixed(4)} mg/L` : "-- mg/L";
  const deltaBadge = $("badge-delta");
  deltaBadge.textContent = finding ? finding.status : "WAITING";
  deltaBadge.className = "badge " + (finding ? finding.status : "");

  $("legend-delta").replaceChildren(
    makeLeg("dot-emerald", `|A−M|: ${lastDA !== null ? lastDA.toFixed(4) : "--"}`),
    makeLeg("dot-cyan", `|B−M|: ${lastDB !== null ? lastDB.toFixed(4) : "--"}`)
  );
  renderLineChart(
    $("chart-delta"),
    [
      { color: "#34d399", points: series.deltaA, area: true },
      { color: "#38bdf8", points: series.deltaB },
    ],
    { id: "delta", decimals: 3, minY: 0, maxY: Math.max(0.014, peakD * 1.15), refLine: 0.01, ariaLabel: "Sensor deviation from model mg/L" }
  );
  $("foot-delta-step").textContent = finding ? `Step ${finding.sim_step}` : "Step --";

  // 3. Flow Rate (L/s)
  const latestFlow = plantSrc?.sample?.payload?.flow_l_s;
  const pumpRunning = plantSrc?.sample?.payload?.pump_running;
  $("metric-flow").textContent = latestFlow !== undefined ? `${latestFlow.toFixed(2)} L/s` : "-- L/s";
  const pumpBadge = $("badge-pump");
  if (simulationPaused) {
    pumpBadge.textContent = "PAUSED";
    pumpBadge.className = "badge paused";
  } else if (pumpRunning === true) {
    pumpBadge.textContent = "PUMP RUNNING";
    pumpBadge.className = "badge running";
  } else if (pumpRunning === false) {
    pumpBadge.textContent = "PUMP STOPPED";
    pumpBadge.className = "badge stopped";
  } else {
    pumpBadge.textContent = "WAITING";
    pumpBadge.className = "badge";
  }
  $("legend-flow").replaceChildren(
    makeLeg("dot-cyan", `Flow: ${latestFlow !== undefined ? latestFlow.toFixed(2) + " L/s" : "--"}`),
    makeLeg("dot-emerald", `Equipment: ${plantSrc?.sample?.payload?.equipment_id || "dosing-pump-1"}`)
  );
  renderLineChart(
    $("chart-flow"),
    [{ color: "#38bdf8", points: series.flow, area: true }],
    { id: "flow", decimals: 1, minY: 0, minSpan: 4, ariaLabel: "Water flow rate L/s trend" }
  );
  $("foot-flow-age").textContent = plantSrc && plantSrc.age_seconds !== null
    ? `Original sample age: ${plantSrc.age_seconds.toFixed(1)}s`
    : "Original sample age: --";
  const flowLinkBox = $("foot-flow-link");
  flowLinkBox.replaceChildren();
  if (plantSrc?.receipt_id) flowLinkBox.append(makeProofButton(plantSrc.receipt_id, "Proof"));

  // 4. Chlorine Delivery (mg/s)
  const latestDel = plantSrc?.sample?.payload?.actual_delivery_mg_s;
  const latestAcc = plantSrc?.sample?.payload?.accepted_feed_mg_s;
  $("metric-delivery").textContent = latestDel !== undefined ? `${latestDel.toFixed(2)} mg/s` : "-- mg/s";
  const delBadge = $("badge-delivery");
  if (plantSrc?.sample) {
    const tampered = latestAcc > 0 && Math.abs(latestDel - latestAcc) > 0.01;
    delBadge.textContent = latestDel <= 0 ? "ZERO DELIVERY" : tampered ? "MISMATCH" : "DELIVERING";
    delBadge.className = "badge " + (latestDel > 0 && !tampered ? "fresh" : "FAIL");
  } else {
    delBadge.textContent = "WAITING";
    delBadge.className = "badge";
  }
  const accNote = $("accepted-note");
  accNote.replaceChildren();
  if (typeof latestAcc === "number") {
    accNote.append(el("span", "", "dot dot-cyan"), document.createTextNode(`Accepted: ${latestAcc.toFixed(2)} mg/s`));
  }
  renderBarChart($("chart-delivery"), series.delivery, { ariaLabel: "Actual chlorine delivery mg/s by step" });
  $("foot-delivery-step").textContent = plantSrc?.sample ? `Step ${plantSrc.sample.sim_step}` : "Step --";
}

function buildSummaryUrl() {
  const params = new URLSearchParams();
  const activeRun = $("run").value.trim();
  const srcFilter = $("filter-source").value.trim();
  const typeFilter = $("filter-type").value.trim();
  const chgFilter = $("filter-change").value.trim();
  if (activeRun) params.set("run_id", activeRun);
  if (srcFilter) params.set("source_id", srcFilter);
  if (typeFilter) params.set("event_type", typeFilter);
  if (chgFilter) params.set("change_id", chgFilter);
  params.set("limit", "60");
  return "/api/summary?" + params.toString();
}

async function refresh() {
  if (busy) return;
  busy = true;
  try {
    const data = await apiGet(buildSummaryUrl());
    lastSummaryData = data;
    const runSelect = $("run");
    const previousRun = runSelect.value;
    runSelect.replaceChildren();
    if (!data.runs.length) {
      runSelect.append(new Option("Waiting for captured events", ""));
    }
    for (const r of data.runs) {
      runSelect.append(new Option(`${r.run_id} (${r.event_count})`, r.run_id));
    }
    if (previousRun && data.runs.some((r) => r.run_id === previousRun)) {
      runSelect.value = previousRun;
    } else if (data.run_id && data.runs.some((r) => r.run_id === data.run_id)) {
      runSelect.value = data.run_id;
    }

    const sourcesMap = new Map(data.sources.map((item) => [item.source_id, item]));
    const latestFinding = data.findings[0] || null;
    const series = extractSeries(data.chart_events, data.changes);

    $("connection").textContent = `Updated ${new Date().toLocaleTimeString()}`;

    updateChartsAndMetrics(series, sourcesMap, latestFinding, data.simulation_paused);
    renderFlowLanes(sourcesMap, latestFinding, series.latestChangeActions, data.simulation_paused);
    renderChanges(data.changes, data.run_id);
    renderAssurance(data.assurance, data.run_id);
    const alertSummary = renderAlertsAndIssues(
      data.sources,
      latestFinding,
      data.changes,
      data.assurance,
      data.errors,
      data.simulation_paused,
      data.pause_reason,
      data.run_id
    );
    renderSystemHealth(data.health, sourcesMap, data.simulation_paused);
    renderEventsTable(data.events);
    updateTopBanner(
      data.sources,
      latestFinding,
      data.changes,
      data.assurance,
      alertSummary,
      data.simulation_paused,
      data.pause_reason
    );
  } catch (err) {
    $("connection").textContent = "API unavailable";
    const globalEl = $("global-status");
    globalEl.textContent = "API UNAVAILABLE";
    globalEl.className = "status-value is-fail";
    const banner = $("alerts");
    banner.className = "story-pill is-fail";
    banner.textContent = "Evidence API unavailable. Existing values may be old; displayed ages are no longer updating. " + err.message;
    $("action-alerts").textContent = "Recorded findings may be out of date while the evidence API is unavailable.";
    changesSnapshot = "";
    assuranceSnapshot = "";
    for (const badge of document.querySelectorAll(".badge")) {
      badge.textContent = "CONNECTION UNAVAILABLE";
      badge.className = "badge unavailable";
    }
  } finally {
    busy = false;
  }
}

$("run").addEventListener("change", () => {
  selectedIncidentId = null;
  changesSnapshot = "";
  assuranceSnapshot = "";
  refresh();
});
$("filter-source").addEventListener("change", refresh);
$("filter-type").addEventListener("change", refresh);
$("filter-change").addEventListener("input", refresh);
$("filter-clear").addEventListener("click", () => {
  $("filter-source").value = "";
  $("filter-type").value = "";
  $("filter-change").value = "";
  refresh();
});
$("disposition-form").addEventListener("submit", (e) => {
  e.preventDefault();
  recordDisposition();
});
$("btn-escalate-now").addEventListener("click", () => recordDisposition("ESCALATED"));
$("btn-export-brief").addEventListener("click", exportIncidentBrief);

updateClock();
setInterval(updateClock, 1000);
refresh();
setInterval(refresh, 2000);
