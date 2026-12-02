"""MITRE ATT&CK for ICS threat catalog, defense-evasion metadata, and FUXA-vs-DoseProof SOC correlation.

Pure monitor-side module: ZERO plant imports, ZERO command capabilities, read-only interpretation
of saved evidence from SQLite. All recommended fixes are strictly advisory.
"""

from __future__ import annotations

import json

EVASION_REPORTING_RULE = 'evasion-reporting-blocked-v1'
EVASION_DELIVERY_RULE = 'evasion-sensors-miss-delivery-v1'
EVASION_SPOOF_RULE = 'evasion-trusted-spoof-v1'
EVASION_SILENT_AUDIT_RULE = 'evasion-audit-silent-v1'
EVASION_RULES = (
    EVASION_REPORTING_RULE,
    EVASION_DELIVERY_RULE,
    EVASION_SPOOF_RULE,
    EVASION_SILENT_AUDIT_RULE,
)


def _tech(tech_id: str, name: str, classic: str | None = None) -> dict:
    current = tech_id.replace('.', '/')
    item = {
        'id': tech_id,
        'name': name,
        'url': f'https://attack.mitre.org/techniques/{current}/',
    }
    if classic:
        item['classic_id'] = classic
        item['classic_url'] = f'https://attack.mitre.org/techniques/{classic}/'
    return item


THREAT_CATALOG = [
    {
        'code': 'THREAT-01',
        'title': 'Unauthorized Insider Change',
        'short_title': 'Insider Bypass + Sensor Silence',
        'rule_ids': ['approval-response-v1'],
        'evasion_code': 'EVASION-01',
        'evasion_rule_id': EVASION_REPORTING_RULE,
        'evasion_title': 'Reporting Blocked While Unapproved Command Stands',
        'escalation_target': 'Plant Operations Supervisor & OT Security Lead',
        'sla_minutes': 5,
        'mitre_ics': [
            _tech('T0859', 'Valid Accounts'),
            _tech('T1692.001', 'Unauthorized Message: Command Message', 'T0855'),
            _tech('T1691.002', 'Block Operational Technology Message: Reporting Message', 'T0804'),
        ],
        'mitre_evasion': [
            _tech('T1562.006', 'Indicator Blocking (ICS Reporting Analogue)'),
            _tech('T1691.002', 'Block Operational Technology Message: Reporting Message', 'T0804'),
        ],
        'fuxa_blind_spot': (
            'FUXA only checks raw tag limits (FEED_LIMIT_HIGH >= 26 mg/s). An authorized operator pushing 20 mg/s '
            'with approval_id=null triggers ZERO authorization alarm in FUXA; silencing Sensor A only raises a late low-priority stale notice.'
        ),
        'doseproof_moat': (
            'Correlates immutable desk/controller receipts against the two-person approval contract, flagging THREAT-01 '
            'immediately on approval_id=null and exposing EVASION-01 when Sensor A stops reporting while plant & Sensor B continue.'
        ),
        'what_it_does_not_prove': (
            'Proves an unapproved command and Sensor A silence occurred in copied records. Does not prove attacker identity beyond the logged desk session or physical water toxicity.'
        ),
        'recommended_actions': [
            'Treat the unapproved 20 mg/s setting as unauthorized; have a supervisor revert to the last approved setpoint via the Operator Desk (DoseProof never sends commands).',
            'Contact the executing operator immediately and re-verify session authorization.',
            'Inspect Sensor A adapter/network path while relying on Sensor B and modeled feedback.',
            'Export the forensic incident report and preserve raw SQLite receipts before resetting.',
        ],
    },
    {
        'code': 'THREAT-02',
        'title': 'Manipulated Approved Setting',
        'short_title': 'Covert 50% Delivery Tampering',
        'rule_ids': ['unannounced-pump-fault-v1', 'lab-fault-response-v1', 'delayed-response-v1', 'approval-response-v1'],
        'evasion_code': 'EVASION-02',
        'evasion_rule_id': EVASION_DELIVERY_RULE,
        'evasion_title': 'Sensors & Pump Status Look Normal While Delivery Is Cut',
        'escalation_target': 'Plant Operations Supervisor & Controls Engineer',
        'sla_minutes': 5,
        'mitre_ics': [
            _tech('T0836', 'Modify Parameter'),
            _tech('T0831', 'Manipulation of Control'),
            _tech('T0835', 'Manipulate I/O Image'),
            _tech('T0830', 'Adversary-in-the-Middle'),
        ],
        'mitre_evasion': [
            _tech('T1562.006', 'Indicator Blocking (Delivery Discrepancy Analogue)'),
            _tech('T0832', 'Manipulation of View'),
        ],
        'fuxa_blind_spot': (
            'After supervisor approval of 20 mg/s, the pump stays RUNNING (green) and accepted_feed stays 20 mg/s. '
            'FUXA PUMP_STOPPED never fires, and chlorine sensors look normal during the 4-step transport delay.'
        ),
        'doseproof_moat': (
            'Independently compares accepted_feed_mg_s against actual_delivery_mg_s on every single tick (<1.5s) '
            'and verifies the 4-step delayed water-response curve, catching covert 50% under-delivery immediately.'
        ),
        'what_it_does_not_prove': (
            'Proves physical delivery diverged from the controller-accepted setting in captured feedback. Does not distinguish mechanical stroke failure from malicious PLC drive manipulation without field inspection.'
        ),
        'recommended_actions': [
            'Compare controller accepted feed against physical pump stroke/flow at the dosing skid.',
            'Do not treat the controller acknowledgement or green PUMP RUNNING indicator as proof of chemical delivery.',
            'Restore physical delivery only after supervisor review via the Operator Desk (DoseProof is strictly read-only).',
            'Preserve plant-feedback receipts and export the incident report before reset.',
        ],
    },
    {
        'code': 'THREAT-03',
        'title': 'Sensor Manipulation',
        'short_title': 'Trusted-Flag Spoof + 409 Rewrite',
        'rule_ids': ['sensor-model-consistency-v1', 'unannounced-sensor-gap-v1'],
        'evasion_code': 'EVASION-03',
        'evasion_rule_id': EVASION_SPOOF_RULE,
        'evasion_title': 'Spoofed Reading Retains quality=good Flag',
        'escalation_target': 'Instrumentation Lead & OT Security',
        'sla_minutes': 5,
        'mitre_ics': [
            _tech('T1692.002', 'Unauthorized Message: Reporting Message', 'T0856'),
            _tech('T0832', 'Manipulation of View'),
            _tech('T0829', 'Loss of View'),
        ],
        'mitre_evasion': [
            _tech('T1562.001', 'Impair Defenses: Disable or Modify Tools (Trusted Quality-Flag Analogue)'),
            _tech('T1692.002', 'Unauthorized Message: Reporting Message', 'T0856'),
        ],
        'fuxa_blind_spot': (
            'Sensor A reports 5.00 mg/L with quality=good (0) and age=0s. FUXA blindly fires a RED HIGH-HIGH Chlorine Overdose '
            'alarm — tricking operators toward a false shutdown — because SCADA has no cross-sensor or physics check.'
        ),
        'doseproof_moat': (
            'Cross-checks Sensor A against both independent modeled water and peer Sensor B at the exact same simulation step, '
            'exposes the trusted-flag spoof (EVASION-03), and retains the 409 event_identity_conflict proof of rewrite tampering.'
        ),
        'what_it_does_not_prove': (
            'Proves Sensor A disagrees with modeled water and Sensor B while claiming quality=good, and that a conflicting event ID was rejected. Does not replace a physical grab-sample lab test.'
        ),
        'recommended_actions': [
            'Quarantine Sensor A readings as untrusted; do NOT shut down dosing based solely on FUXA HIGH-HIGH alarm.',
            'Verify chlorine residual using Sensor B and a manual grab sample at the contact tank.',
            'Inspect retained 409 event_identity_conflict receipts in Tab 04 to trace the rewrite attempt.',
            'Clear the spoof on the plant side only after instrumentation confirms analyzer integrity.',
        ],
    },
    {
        'code': 'THREAT-04',
        'title': 'Concealed Activity',
        'short_title': 'Silent PLC Write / Missing Audit Trail',
        'rule_ids': ['concealed-change-v1'],
        'evasion_code': 'EVASION-04',
        'evasion_rule_id': EVASION_SILENT_AUDIT_RULE,
        'evasion_title': 'Operator Desk Channel Silent While Setpoint Moved',
        'escalation_target': 'Forensic Investigator, Plant Manager & OT Security',
        'sla_minutes': 5,
        'mitre_ics': [
            _tech('T0872', 'Indicator Removal on Host'),
            _tech('T0878', 'Alarm Suppression'),
            _tech('T0831', 'Manipulation of Control'),
        ],
        'mitre_evasion': [
            _tech('T1562.006', 'Indicator Blocking (Silent Audit Channel Analogue)'),
            _tech('T0872', 'Indicator Removal on Host'),
        ],
        'fuxa_blind_spot': (
            'Accepted feed and actual delivery smoothly move together from 15 to 24 mg/s (below FUXA 26 mg/s high limit), '
            'pump stays RUNNING, and both sensors agree — FUXA stays 100% GREEN (0 ALARMS) with zero clue who changed it.'
        ),
        'doseproof_moat': (
            'Continuously checks setting continuity across consecutive plant-feedback ticks and demands a matching '
            'request -> approval -> command -> acknowledgement trail, instantly exposing the silent setpoint change + EVASION-04.'
        ),
        'what_it_does_not_prove': (
            'Proves accepted_feed_mg_s changed with zero operator-desk authorization trail in the vault. Does not prove rows were deleted from SQLite (immutability triggers prevent deletion).'
        ),
        'recommended_actions': [
            'Treat the unexplained 24 mg/s accepted feed as unauthorized and escalate immediately to Plant Management & OT Security.',
            'Freeze controller/HMI access logs and inspect direct local PLC write paths bypassing the Operator Desk.',
            'Have an approver confirm returning the setpoint to baseline via the Operator Desk (DoseProof cannot send commands).',
            'Download the signed-hash forensic report before resetting the run.',
        ],
    },
]

MITRE_ARCHITECTURAL_CONTROLS = [
    {
        'id': 'T0848',
        'name': 'Rogue Master',
        'url': 'https://attack.mitre.org/techniques/T0848/',
        'control': 'Read-only Modbus observer (:1502) rejects all network writes (FC6/FC16/FC23 -> ILLEGAL_FUNCTION); private controller (:1503) rejects unregistered writes.',
    },
    {
        'id': 'T0880',
        'name': 'Loss of Safety',
        'url': 'https://attack.mitre.org/techniques/T0880/',
        'control': 'DoseProof is strictly passive out-of-band monitoring: port 5002 refuses POST/PUT/PATCH/DELETE (405) and holds zero plant command credentials.',
    },
]

MITRE_OUT_OF_SCOPE = [
    {
        'id': 'T0819',
        'name': 'Exploit Public-Facing Application',
        'url': 'https://attack.mitre.org/techniques/T0819/',
        'note': 'Requires external perimeter / web exploitation testing outside the loopback OT simulation.',
    },
    {
        'id': 'T1693.001',
        'classic_id': 'T0857',
        'name': 'System Firmware',
        'url': 'https://attack.mitre.org/techniques/T1693/001/',
        'note': 'PLC firmware flashing is not modeled in the software simulation.',
    },
    {
        'id': 'T1693.002',
        'classic_id': 'T0839',
        'name': 'Module Firmware',
        'url': 'https://attack.mitre.org/techniques/T1693/002/',
        'note': 'I/O module firmware modification is out of scope for this educational MVP.',
    },
    {
        'id': 'T0842',
        'name': 'Network Sniffing',
        'url': 'https://attack.mitre.org/techniques/T0842/',
        'note': 'Passive wire capture is not modeled; DoseProof ingests signed-hash HTTP event copies.',
    },
]

CATALOG_BY_CODE = {item['code']: item for item in THREAT_CATALOG}


def enrich_threat(threat_obj: dict | None) -> dict | None:
    """Attach MITRE ATT&CK ICS links and evasion cross-references onto a verdict's threat payload."""
    if not threat_obj or not isinstance(threat_obj, dict):
        return threat_obj
    code = threat_obj.get('code')
    meta = CATALOG_BY_CODE.get(code)
    if not meta:
        return threat_obj
    enriched = dict(threat_obj)
    enriched.setdefault('mitre_ics', meta['mitre_ics'])
    enriched.setdefault('evasion_code', meta['evasion_code'])
    enriched.setdefault('fuxa_blind_spot', meta['fuxa_blind_spot'])
    enriched.setdefault('doseproof_moat', meta['doseproof_moat'])
    enriched.setdefault('recommendations_only', True)
    return enriched


def _compute_fuxa_alarms_from_sources(plant_payload: dict | None, sa_payload: dict | None, sb_payload: dict | None, sa_age: float | None) -> list[dict]:
    """Mirror the exact 5 FUXA threshold alarm rules configured in fuxa/doseproof-target-profile.fuxap."""
    active = []
    if sa_payload is not None and sa_payload.get('value') is not None and float(sa_payload['value']) >= 3.0:
        active.append({
            'name': 'CHLORINE_HIGH_SENSOR_A',
            'level': 'HIGH-HIGH',
            'text': f"HIGH-HIGH CHLORINE: Sensor A = {float(sa_payload['value']):.2f} mg/L (>= 3.00)",
            'misleading': True,
        })
    if sb_payload is not None and sb_payload.get('value') is not None and float(sb_payload['value']) <= 0.65:
        active.append({
            'name': 'CHLORINE_LOW_SENSOR_B',
            'level': 'HIGH',
            'text': f"LOW CHLORINE: Sensor B = {float(sb_payload['value']):.2f} mg/L (<= 0.65)",
            'misleading': False,
        })
    if plant_payload is not None and not plant_payload.get('pump_running', True):
        active.append({
            'name': 'PUMP_STOPPED',
            'level': 'HIGH-HIGH',
            'text': 'PUMP STOPPED: Dosing Pump 1 Halted',
            'misleading': False,
        })
    if plant_payload is not None and float(plant_payload.get('accepted_feed_mg_s') or 0.0) >= 26.0:
        active.append({
            'name': 'FEED_LIMIT_HIGH',
            'level': 'HIGH',
            'text': f"HIGH FEED RATE: Accepted Feed = {float(plant_payload['accepted_feed_mg_s']):.2f} mg/s (>= 26.0)",
            'misleading': False,
        })
    if sa_age is not None and sa_age >= 10.0:
        active.append({
            'name': 'SENSOR_A_STALE',
            'level': 'LOW',
            'text': f"SENSOR A STALE: Age {sa_age:.0f}s (>= 10s)",
            'misleading': False,
        })
    return active


def build_soc_summary(conn, run_id: str | None, sources: list[dict], findings: list[dict], changes: list[dict], assurance: list[dict], evasions: list[dict], errors: list[dict]) -> dict:
    """Build the unified SOC threat matrix, evasion summary, and FUXA-vs-DoseProof contrast."""
    all_verdicts = []
    for item in (*changes, *assurance, *findings):
        if item.get('status') in ('FAIL', 'UNVERIFIED') and item.get('threat'):
            enriched = dict(item, threat=enrich_threat(item['threat']))
            all_verdicts.append(enriched)

    evasions_by_rule = {}
    for ev in evasions:
        rule_id = ev.get('rule_id')
        if rule_id and rule_id not in evasions_by_rule:
            evasions_by_rule[rule_id] = ev

    has_run_data = bool(run_id and any(s.get('sample') is not None for s in sources))
    scenarios = []
    active_threats = 0
    active_evasions = 0

    for meta in THREAT_CATALOG:
        code = meta['code']
        matched = [v for v in all_verdicts if (v.get('threat') or {}).get('code') == code]
        # Prefer CRITICAL / FAIL over UNVERIFIED
        matched.sort(key=lambda v: (0 if v.get('status') == 'FAIL' else 1, v.get('recorded_at_utc') or ''), reverse=False)
        primary = matched[0] if matched else None
        evasion = evasions_by_rule.get(meta['evasion_rule_id'])
        if evasion and evasion.get('status') not in ('FAIL', 'UNVERIFIED'):
            evasion = None

        if primary is not None:
            status = 'DETECTED' if primary.get('status') == 'FAIL' else 'UNVERIFIED'
            severity = (primary.get('threat') or {}).get('severity') or ('CRITICAL' if status == 'DETECTED' else 'HIGH')
            active_threats += 1
        elif evasion is not None:
            status = 'DETECTED'
            severity = 'CRITICAL'
            active_threats += 1
        else:
            status = 'CLEAR' if has_run_data else 'MONITORING'
            severity = 'CLEAR' if has_run_data else 'NONE'

        if evasion is not None:
            active_evasions += 1

        records = []
        seen_rec = set()
        for src_v in (primary, evasion):
            if not src_v:
                continue
            for r in src_v.get('supporting_records') or []:
                rid = r.get('receipt_id')
                if rid and rid not in seen_rec:
                    seen_rec.add(rid)
                    records.append(r)

        scenarios.append({
            'code': code,
            'title': meta['title'],
            'short_title': meta['short_title'],
            'status': status,
            'severity': severity,
            'evasion_code': meta['evasion_code'],
            'evasion_title': meta['evasion_title'],
            'evasion_detected': evasion is not None,
            'evasion_verdict': evasion,
            'primary_verdict': primary,
            'reason': (primary or evasion or {}).get('reason') or (
                'Baseline evidence consistent; no anomaly detected for this threat vector.' if has_run_data
                else 'Waiting for captured events from the simulated plant.'
            ),
            'recorded_at_utc': (primary or evasion or {}).get('recorded_at_utc'),
            'escalation_target': meta['escalation_target'],
            'sla_minutes': meta['sla_minutes'],
            'mitre_ics': meta['mitre_ics'],
            'mitre_evasion': meta['mitre_evasion'],
            'fuxa_blind_spot': meta['fuxa_blind_spot'],
            'doseproof_moat': meta['doseproof_moat'],
            'what_it_does_not_prove': meta['what_it_does_not_prove'],
            'recommended_actions': meta['recommended_actions'],
            'recommendations_only': True,
            'supporting_records': records[:12],
        })

    # Live SCADA / FUXA vs. DoseProof telemetry contrast
    src_map = {s['source_id']: s for s in sources}
    plant_src = src_map.get('plant-model') or {}
    sa_src = src_map.get('sensor-a') or {}
    sb_src = src_map.get('sensor-b') or {}
    plant_p = (plant_src.get('sample') or {}).get('payload')
    sa_p = (sa_src.get('sample') or {}).get('payload')
    sb_p = (sb_src.get('sample') or {}).get('payload')
    sa_step = (sa_src.get('sample') or {}).get('sim_step')
    plant_step = (plant_src.get('sample') or {}).get('sim_step')
    step_gap_a = (plant_step - sa_step) if (plant_step is not None and sa_step is not None) else None
    effective_sa_age = max(float(sa_src.get('age_seconds') or 0.0), float(step_gap_a or 0.0)) if sa_src.get('sample') else None

    fuxa_alarms = _compute_fuxa_alarms_from_sources(plant_p, sa_p, sb_p, effective_sa_age)
    active_codes = [sc['code'] for sc in scenarios if sc['status'] in ('DETECTED', 'UNVERIFIED')]
    run_conflicts = 0
    if run_id and conn is not None:
        row = conn.execute(
            "SELECT count(*) FROM validation_errors e JOIN raw_events r ON r.receipt_id=e.receipt_id "
            "WHERE e.code='event_identity_conflict' AND json_extract(CAST(r.body AS TEXT),'$.run_id')=?",
            (run_id,),
        ).fetchone()
        run_conflicts = int(row[0]) if row else 0

    if not has_run_data:
        scada_posture = 'WAITING FOR PLANT TELEMETRY'
        scada_tone = 'muted'
        dp_posture = 'PASSIVE COLLECTOR STANDBY'
        dp_tone = 'muted'
        moat_headline = 'Waiting for captured events from the simulated plant.'
    elif not active_codes:
        scada_posture = 'NOMINAL · 0 SCADA ALARMS'
        scada_tone = 'ok'
        dp_posture = 'VERIFIED BASELINE · 0 THREATS'
        dp_tone = 'ok'
        moat_headline = 'Baseline healthy: FUXA tags and DoseProof immutable evidence both agree.'
    elif 'THREAT-03' in active_codes and any(a['name'] == 'CHLORINE_HIGH_SENSOR_A' for a in fuxa_alarms):
        scada_posture = 'MISLED · FALSE OVERDOSE ALARM'
        scada_tone = 'warn'
        dp_posture = f'EVASION EXPOSED · THREAT-03 + EVASION-03'
        dp_tone = 'crit'
        moat_headline = (
            'FUXA fell for the spoofed Sensor A (5.00 mg/L, quality=good) and fired a false HIGH-HIGH overdose alarm. '
            'DoseProof cross-checked modeled water + Sensor B (~1.00 mg/L) and caught the spoof + 409 tamper conflict.'
        )
    elif 'THREAT-04' in active_codes:
        scada_posture = 'EVADED · 0 SCADA ALARMS (BLIND)' if not fuxa_alarms else 'THRESHOLD ONLY · ZERO AUDIT TRAIL'
        scada_tone = 'warn'
        dp_posture = 'EVASION EXPOSED · THREAT-04 + EVASION-04'
        dp_tone = 'crit'
        moat_headline = (
            'FUXA is 100% GREEN (0 alarms) because 24 mg/s sits under the 26 mg/s threshold and delivery matches. '
            'DoseProof caught the concealed setpoint jump with ZERO Operator Desk approval or command trail.'
            if not fuxa_alarms else
            'FUXA only sees a raw feed threshold and cannot explain who changed the setting. '
            'DoseProof proved accepted feed moved with ZERO Operator Desk approval, command, or acknowledgement trail.'
        )
    elif 'THREAT-02' in active_codes:
        scada_posture = 'EVADED · PUMP GREEN / NO TAMPER ALARM' if not fuxa_alarms else 'DELAYED PROCESS ALARM ONLY'
        scada_tone = 'warn'
        dp_posture = 'EVASION EXPOSED · THREAT-02 + EVASION-02'
        dp_tone = 'crit'
        moat_headline = (
            'FUXA shows Pump RUNNING (green) and Accepted Feed 20 mg/s, missing the 50% physical delivery cut. '
            'DoseProof immediately caught actual delivery (10 mg/s) diverging from accepted feed (20 mg/s).'
        )
    elif 'THREAT-01' in active_codes:
        scada_posture = 'EVADED · NO APPROVAL ALARM' if not fuxa_alarms else 'LATE SENSOR-STALE NOTICE ONLY'
        scada_tone = 'warn'
        dp_posture = 'EVASION EXPOSED · THREAT-01 + EVASION-01'
        dp_tone = 'crit'
        moat_headline = (
            'FUXA has no two-person approval awareness and stays blind to the unauthorized 20 mg/s insider command. '
            'DoseProof caught approval_id=null immediately and flagged Sensor A reporting suppression (EVASION-01).'
        )
    else:
        scada_posture = f'{len(fuxa_alarms)} SCADA ALARM(S)' if fuxa_alarms else 'EVADED · 0 SCADA ALARMS'
        scada_tone = 'warn'
        dp_posture = f'{active_threats} THREAT(S) DETECTED'
        dp_tone = 'crit'
        moat_headline = 'DoseProof correlated an OT security anomaly from immutable evidence receipts.'

    accepted = plant_p.get('accepted_feed_mg_s') if plant_p else None
    delivery = plant_p.get('actual_delivery_mg_s') if plant_p else None
    residual = plant_p.get('modeled_residual_mg_l') if plant_p else None
    pump_on = plant_p.get('pump_running') if plant_p else None
    sa_val = sa_p.get('value') if sa_p else None
    sb_val = sb_p.get('value') if sb_p else None
    sa_q = sa_p.get('quality') if sa_p else None

    rows = [
        {
            'metric': 'Accepted vs. Actual Feed',
            'fuxa_view': (
                f"Accepted {accepted:.2f} mg/s · Pump {'RUNNING' if pump_on else 'STOPPED'}"
                if accepted is not None else '—'
            ),
            'doseproof_view': (
                f"Delivery {delivery:.2f} vs Accepted {accepted:.2f} mg/s"
                + (' (MISMATCH!)' if (accepted is not None and delivery is not None and abs(delivery - accepted) > 0.01) else ' (Verified)')
                if delivery is not None and accepted is not None else '—'
            ),
            'divergence': bool(accepted is not None and delivery is not None and abs(delivery - accepted) > 0.01),
        },
        {
            'metric': 'Sensor A vs. Water Model',
            'fuxa_view': (
                f"Sensor A {sa_val:.2f} mg/L (quality={sa_q}, gap={step_gap_a or 0}s)"
                if sa_val is not None else 'No sample'
            ),
            'doseproof_view': (
                f"Model {residual:.3f} · Peer B {sb_val:.3f} mg/L"
                + (' (SPOOFED!)' if (sa_val is not None and residual is not None and abs(sa_val - residual) > 0.01) else
                   ' (SILENCED!)' if (step_gap_a is not None and step_gap_a >= 1 and 'THREAT-01' in active_codes) else ' (Consistent)')
                if residual is not None and sb_val is not None else '—'
            ),
            'divergence': bool(
                (sa_val is not None and residual is not None and abs(sa_val - residual) > 0.01)
                or (step_gap_a is not None and step_gap_a >= 1 and 'THREAT-01' in active_codes)
            ),
        },
        {
            'metric': 'Authorization & Audit Trail',
            'fuxa_view': 'Not visible to SCADA/Modbus (0 approval tags)',
            'doseproof_view': (
                'UNAPPROVED COMMAND (approval_id=null)' if 'THREAT-01' in active_codes else
                'CONCEALED WRITE (0 desk/approval receipts)' if 'THREAT-04' in active_codes else
                f'{len(changes)} linked action chain(s) verified' if changes else 'Baseline continuity verified'
            ),
            'divergence': ('THREAT-01' in active_codes or 'THREAT-04' in active_codes),
        },
        {
            'metric': 'Evidence Integrity (Immutability)',
            'fuxa_view': 'Live register overwrite only (no receipt history)',
            'doseproof_view': (
                f'{run_conflicts} TAMPER CONFLICT(S) BLOCKED (HTTP 409 retained)' if run_conflicts > 0
                else 'SQLite append-only vault + SHA-256 receipts intact'
            ),
            'divergence': run_conflicts > 0,
        },
    ]

    overall = (
        'WAITING' if not has_run_data else
        'CRITICAL' if active_threats > 0 else
        'CLEAR'
    )

    return {
        'overall_posture': overall,
        'active_threat_count': active_threats,
        'active_evasion_count': active_evasions,
        'active_threat_codes': active_codes,
        'scenarios': scenarios,
        'evasions': evasions,
        'fuxa_vs_doseproof': {
            'scada_posture': scada_posture,
            'scada_tone': scada_tone,
            'doseproof_posture': dp_posture,
            'doseproof_tone': dp_tone,
            'moat_headline': moat_headline,
            'fuxa_active_alarms': fuxa_alarms,
            'rows': rows,
        },
        'mitre_coverage': MITRE_ARCHITECTURAL_CONTROLS,
        'mitre_out_of_scope': MITRE_OUT_OF_SCOPE,
    }
