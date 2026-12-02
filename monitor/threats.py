"""Four classroom threat scenarios and the approved control case.

Technique IDs were checked against attack.mitre.org on 1 December 2026.
ATT&CK for ICS v19 (April 2026) revoked T0855, T0856, and T0804.
Those pages now redirect to T1692.001, T1692.002, and T1691.002.
"""

from monitor.assurance import (
    APPROVED_RULE, CONCEALED_RULE, DELIVERY_RULE, UNAUTHORIZED_RULE,
)


def _tech(tech_id, name, classic=None):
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


SCENARIOS = [
    {
        'id': 'THREAT-01',
        'title': 'Unauthorized change by an authorized employee',
        'story': 'Tranos is allowed to operate the desk. He sends a 20 mg/s command with a null approval, so no separate approver agreed. The account is valid. The command is not.',
        'rule_id': UNAUTHORIZED_RULE,
        'also_rules': ['lab-unapproved-change-v1'],
        'mapping_note': 'lab-unapproved-change-v1 PASSes when the unapproved label is intact. That PASS is the audit trail, not a detection. unauthorized-command-v1 is the FAIL.',
        'attack': [
            _tech('T0859', 'Valid Accounts'),
            _tech('T1692.001', 'Unauthorized Message: Command Message', 'T0855'),
            _tech('T0836', 'Modify Parameter'),
        ],
        'immediate_fix': [
            'Treat the accepted feed as unapproved. A supervisor returns it to the last approved value from the operator desk. This page will not do that.',
            'Sign the operator out and sign in again so the session is checked again.',
            'Ask the approver, Thabani, to review the command before anyone executes another feed.',
            'Keep the receipt IDs. Do not delete or edit the database.',
        ],
    },
    {
        'id': 'THREAT-02',
        'title': 'Manipulated delivery after a setting',
        'story': 'The accepted feed stays on the controller, but actual delivery does not match it. The pump can be stopped, or the simulated delivery factor can be cut, while the acknowledgement still shows the old setting.',
        'rule_id': DELIVERY_RULE,
        'also_rules': ['stopped-pump-delivery-v1', APPROVED_RULE],
        'mapping_note': 'stopped-pump-delivery-v1 still FAILs a stopped pump when an acknowledgement exists. delivery-discrepancy-v1 also covers under-delivery while the pump is running. The delayed residual check remains approved-change-response-v1.',
        'attack': [
            _tech('T0836', 'Modify Parameter'),
            _tech('T0831', 'Manipulation of Control'),
            _tech('T0835', 'Manipulate I/O Image'),
            _tech('T0830', 'Adversary-in-the-Middle'),
        ],
        'immediate_fix': [
            'Read the accepted feed on the desk and the actual delivery on this page. They are different facts.',
            'If delivery was scaled or the pump was stopped, the operator restores the simulated pump only after the approver agrees. This page will not send that command.',
            'Do not treat the acknowledgement as proof of what the water received.',
            'Preserve the plant-feedback receipts before resetting the run.',
        ],
    },
    {
        'id': 'THREAT-03',
        'title': 'Sensor manipulation',
        'story': 'Sensor A reports 5.00 mg/L while the modeled water and Sensor B stay near the real residual. The sample is still marked good, so the disagreement is evidence, not a missing row.',
        'rule_id': 'sensor-model-consistency-v1',
        'also_rules': ['missing-sensor-a-v1'],
        'mapping_note': 'A silent Sensor A becomes missing-sensor-a-v1 UNVERIFIED after 10 steps, which means monitoring is unreliable, not that a false number was proved. A conflicting rewrite of an event ID stays a 409 and keeps both receipts.',
        'attack': [
            _tech('T1692.002', 'Unauthorized Message: Reporting Message', 'T0856'),
            _tech('T1691.002', 'Block Operational Technology Message: Reporting Message', 'T0804'),
            _tech('T0832', 'Manipulation of View'),
            _tech('T0829', 'Loss of View'),
        ],
        'immediate_fix': [
            'Treat Sensor A as untrusted while it disagrees with the modeled water.',
            'Use Sensor B and the plant feedback as the fallback view.',
            'Clear a spoof or a suppression only after a supervisor has checked the adapter. This page will not clear it.',
            'Keep the original sample. A conflicting event ID must not replace the first receipt.',
        ],
    },
    {
        'id': 'THREAT-04',
        'title': 'Concealed setting change',
        'story': 'The accepted feed in plant feedback moves off the baseline, and no command or acknowledgement records that new feed. The dosing trail is missing.',
        'rule_id': CONCEALED_RULE,
        'also_rules': [],
        'mapping_note': 'Raw receipt rows are protected by SQLite triggers, and the evidence API refuses POST, PUT, PATCH, and DELETE. Those are boundaries, not a verdict that an attacker deleted a row.',
        'attack': [
            _tech('T0872', 'Indicator Removal on Host'),
            _tech('T0878', 'Alarm Suppression'),
            _tech('T0831', 'Manipulation of Control'),
        ],
        'immediate_fix': [
            'Treat the unexplained accepted feed as unapproved.',
            'The operator returns the setting to the baseline or the last commanded value only after the approver confirms. This page will not send that command.',
            'Download the incident report before resetting the run.',
            'Do not edit doseproof.db. Original receipts are retained by the database triggers.',
        ],
    },
    {
        'id': 'CONTROL',
        'title': 'Approved change, two people',
        'story': 'Emmanuel requests 20 mg/s, Thabani approves the same request, and Tranos executes it before the first tick. The residual should follow the delayed model through step 8.',
        'rule_id': APPROVED_RULE,
        'also_rules': [],
        'mapping_note': 'This is the control case. PASS means the copied request, approval, command, acknowledgement, and delayed residual agree. It is not a water-safety certificate.',
        'attack': [
            _tech('T0859', 'Valid Accounts'),
            _tech('T0836', 'Modify Parameter'),
        ],
        'immediate_fix': [
            'No corrective dose is indicated when this check is PASS.',
            'If it is still PENDING, wait until simulation step 8 before calling it a pass.',
            'If it is FAIL, stop further feed changes until the approver reviews the residual.',
            'Keep the request, approval, command, and acknowledgement receipt IDs together.',
        ],
    },
]

COVERAGE = [
    {'id': 'T0848', 'name': 'Rogue Master', 'url': 'https://attack.mitre.org/techniques/T0848/',
     'note': 'The observer refuses network writes, and the private controller rejects a write that is not a registered command. This report does not repeat that live test.'},
    {'id': 'T0880', 'name': 'Loss of Safety', 'url': 'https://attack.mitre.org/techniques/T0880/',
     'note': 'DoseProof is passive. The evidence API has no dosing command. That is the out-of-band boundary, not a claim that a safety instrumented system was tested.'},
]

OUT_OF_SCOPE = [
    {'id': 'T0819', 'name': 'Exploit Public-Facing Application', 'url': 'https://attack.mitre.org/techniques/T0819/',
     'note': 'Needs a separate exposure test. Not part of this simulation.'},
    {'id': 'T0857', 'name': 'System Firmware (revoked, now T1693.001)', 'url': 'https://attack.mitre.org/techniques/T1693/001/',
     'note': 'Firmware modification is not in this model.'},
    {'id': 'T0839', 'name': 'Module Firmware (revoked, now T1693.002)', 'url': 'https://attack.mitre.org/techniques/T1693/002/',
     'note': 'Module firmware is not in this model.'},
    {'id': 'T0842', 'name': 'Network Sniffing', 'url': 'https://attack.mitre.org/techniques/T0842/',
     'note': 'Needs a separate network capture. Not part of this simulation.'},
]


EVASIONS = [
    {
        'id': 'EVASION-01',
        'pairs_with': 'THREAT-01',
        'title': 'Reporting stopped while the command stands',
        'rule_id': 'evasion-reporting-blocked-v1',
        'attack': [
            _tech('T1562.006', 'Indicator Blocking'),
            _tech('T1691.002', 'Block Operational Technology Message: Reporting Message', 'T0804'),
        ],
        'honesty': 'Enterprise T1562.006 is a Windows indicator-blocking technique. This alert is the ICS analogue: Sensor A went silent while plant feedback continued. It does not prove an EDR agent was stopped.',
        'immediate_fix': [
            'Treat Sensor A as silent. Do not fill the gap with a zero.',
            'Keep using Sensor B and plant feedback until A publishes again.',
            'Restore Sensor A only from the simulated plant controls after you have saved the receipts. This page will not do it.',
        ],
    },
    {
        'id': 'EVASION-02',
        'pairs_with': 'THREAT-02',
        'title': 'Sensors still look normal while delivery was cut',
        'rule_id': 'evasion-sensors-miss-delivery-v1',
        'attack': [
            _tech('T1562.006', 'Indicator Blocking'),
            _tech('T0832', 'Manipulation of View'),
        ],
        'honesty': 'The chlorine sensors sample modeled water, not the pump setting. They can match the model while delivery does not match the accepted feed. That is the gap DoseProof is for. It is not T1562.006 on a Windows host.',
        'immediate_fix': [
            'Compare accepted feed with actual delivery. Do not stop at the sensor cards.',
            'Leave the simulated delivery factor alone until the discrepancy is recorded.',
            'Download the incident report before reset.',
        ],
    },
    {
        'id': 'EVASION-03',
        'pairs_with': 'THREAT-03',
        'title': 'A good-quality flag on a false reading',
        'rule_id': 'evasion-trusted-spoof-v1',
        'attack': [
            _tech('T1562.001', 'Impair Defenses: Disable or Modify Tools'),
            _tech('T1692.002', 'Unauthorized Message: Reporting Message', 'T0856'),
        ],
        'honesty': 'T1562.001 is an enterprise technique about disabling or modifying security tools. Here the analogue is a sensor that still claims quality good after its reading was replaced. No endpoint agent was modified.',
        'immediate_fix': [
            'Do not trust a good quality flag by itself.',
            'Compare the sample with modeled water and with Sensor B.',
            'Clear the simulated spoof only after the receipts are saved. This page will not clear it.',
        ],
    },
    {
        'id': 'EVASION-04',
        'pairs_with': 'THREAT-04',
        'title': 'Desk channel silent while the setting moved',
        'rule_id': 'evasion-audit-silent-v1',
        'attack': [
            _tech('T1562.006', 'Indicator Blocking'),
            _tech('T0872', 'Indicator Removal on Host'),
        ],
        'honesty': 'Nothing was deleted from the database. The operator desk simply published no event for the new feed. T0872 here is the missing trail, not proof that a host log was wiped.',
        'immediate_fix': [
            'Treat the feed as unapproved.',
            'Export the report before reset so the silent gap stays visible.',
            'Do not edit the database to invent a command that was not sent.',
        ],
    },
]


def severity_for(status):
    return {'FAIL': 'high', 'UNVERIFIED': 'medium', 'PENDING': 'low', 'PASS': 'info'}.get(status, 'none')


def scenario_view(scenario, finding):
    """Merge one catalog entry with a saved verdict. No verdict stays monitoring, not an alert."""
    view = {
        'id': scenario['id'],
        'title': scenario['title'],
        'story': scenario.get('story') or scenario.get('honesty'),
        'rule_id': scenario['rule_id'],
        'also_rules': scenario.get('also_rules', []),
        'mapping_note': scenario.get('mapping_note') or scenario.get('honesty'),
        'attack': scenario['attack'],
        'immediate_fix': list(scenario['immediate_fix']),
        'recommendations_only': True,
        'pairs_with': scenario.get('pairs_with'),
        'honesty': scenario.get('honesty') or scenario.get('mapping_note'),
    }
    if not finding:
        view.update(status='MONITORING', severity='none', confidence=None, urgency=None,
                    what_happened='Waiting for the first saved samples. This is not an alert.',
                    change_id=None, sim_step=None, evidence=[], recorded_at_utc=None)
        return view
    view.update(
        status=finding.get('status'),
        severity=severity_for(finding.get('status')),
        confidence=finding.get('confidence'),
        urgency=finding.get('urgency'),
        what_happened=finding.get('reason'),
        change_id=finding.get('change_id'),
        sim_step=finding.get('sim_step'),
        evidence=finding.get('supporting_records') or [],
        recorded_at_utc=finding.get('recorded_at_utc'),
    )
    return view
