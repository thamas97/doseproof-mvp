"""Incident report for one run.

Adapted from Verimetry's report playbook (verimetry/report.py):
mitre_url, per-check plain language, evidence identifiers, and a recommended
fix that is shown to a person. DoseProof does not run the fix.
"""
from html import escape
import json

from monitor.threats import COVERAGE, EVASIONS, OUT_OF_SCOPE, SCENARIOS, scenario_view

DISCLAIMER = (
    'Recommendations only. DoseProof does not send these actions to the plant. '
    'A PASS is one named check on copied simulation evidence. '
    'It is not a drinking-water safety certificate or a human acceptance.'
)


def build_incident(run_id, findings):
    by_rule = {}
    for finding in findings:
        rule_id = finding.get('rule_id')
        if rule_id:
            by_rule[rule_id] = finding
    items = [scenario_view(scenario, by_rule.get(scenario['rule_id'])) for scenario in SCENARIOS]
    evasions = [scenario_view(item, by_rule.get(item['rule_id'])) for item in EVASIONS]
    counts = {}
    for item in items + evasions:
        counts[item['status']] = counts.get(item['status'], 0) + 1
    return {
        'report_type': 'doseproof-incident',
        'adapted_from': 'thamas97/verimetry verimetry/report.py playbook, MITRE badges, and evidence digest',
        'run_id': run_id,
        'disclaimer': DISCLAIMER,
        'emulation': 'atomic-style',
        'counts': counts,
        'findings': items,
        'evasions': evasions,
        'coverage': COVERAGE,
        'out_of_scope': OUT_OF_SCOPE,
    }


def render_markdown(report):
    lines = [
        f"# DoseProof incident report",
        '',
        f"Run: `{report['run_id'] or 'none'}`",
        '',
        report['disclaimer'],
        '',
        '## Findings',
        '',
    ]
    for item in report['findings']:
        lines.append(f"### {item['id']} {item['title']}")
        lines.append('')
        lines.append(f"- Status: **{item['status']}**")
        lines.append(f"- Severity: {item['severity']}")
        lines.append(f"- Confidence: {item['confidence'] or 'not recorded'}")
        lines.append(f"- Urgency: {item['urgency'] or 'not recorded'}")
        lines.append(f"- Rule: `{item['rule_id']}`")
        if item.get('change_id'):
            lines.append(f"- Change: `{item['change_id']}`")
        lines.append('')
        lines.append(item['what_happened'])
        lines.append('')
        lines.append('ATT&CK:')
        for tech in item['attack']:
            classic = f" (classic {tech['classic_id']})" if tech.get('classic_id') else ''
            lines.append(f"- [{tech['id']} {tech['name']}]({tech['url']}){classic}")
        lines.append('')
        lines.append('Evidence:')
        if item['evidence']:
            for record in item['evidence']:
                lines.append(
                    f"- {record.get('source_id') or 'record'} receipt `{record.get('receipt_id')}` "
                    f"event `{record.get('event_id')}`"
                )
        else:
            lines.append('- No supporting receipt in this run.')
        lines.append('')
        lines.append('Immediate fix (recommendations only):')
        for index, step in enumerate(item['immediate_fix'], start=1):
            lines.append(f"{index}. {step}")
        lines.append('')
    lines.append('## Defense-evasion alerts')
    lines.append('')
    for item in report.get('evasions') or []:
        if item['status'] != 'FAIL':
            continue
        lines.append(f"### {item['id']} {item['title']}")
        lines.append('')
        lines.append(item['what_happened'])
        lines.append('')
        lines.append(item.get('honesty') or '')
        lines.append('')
        lines.append('Immediate fix (recommendations only):')
        for index, step in enumerate(item['immediate_fix'], start=1):
            lines.append(f"{index}. {step}")
        lines.append('')
    lines.append('## ATT&CK coverage notes')
    lines.append('')
    for item in report['coverage']:
        lines.append(f"- [{item['id']} {item['name']}]({item['url']}): {item['note']}")
    lines.append('')
    lines.append('## Out of scope')
    lines.append('')
    for item in report['out_of_scope']:
        lines.append(f"- [{item['id']} {item['name']}]({item['url']}): {item['note']}")
    lines.append('')
    return '\n'.join(lines)


def render_html(report):
    parts = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        '<title>DoseProof incident report</title>',
        '<style>',
        'body{font-family:Segoe UI,Arial,sans-serif;margin:24px;max-width:880px;color:#172033;background:#fff}',
        'h1{margin-bottom:0} .muted{color:#445066} .pill{display:inline-block;border:1px solid #243044;border-radius:999px;padding:2px 8px;font-weight:700}',
        'article{border:1px solid #c5d0dc;border-radius:12px;padding:14px;margin:14px 0}',
        'ol{padding-left:20px} a{color:#0b4f8a}',
        '@media print { body{margin:12px} article{break-inside:avoid} }',
        '</style></head><body>',
        '<p class="muted">DoseProof educational simulation · print-friendly incident report</p>',
        f"<h1>Incident report</h1><p>Run: {escape(report['run_id'] or 'none')}</p>",
        f"<p>{escape(report['disclaimer'])}</p>",
    ]
    for item in report['findings']:
        badges = []
        for tech in item['attack']:
            badges.append(
                f'<a href="{escape(tech["url"])}">{escape(tech["id"])} {escape(tech["name"])}</a>'
            )
            if tech.get('classic_id'):
                badges.append(
                    f'<a href="{escape(tech["classic_url"])}">classic {escape(tech["classic_id"])}</a>'
                )
        evidence = ''.join(
            f"<li>{escape(str(record.get('source_id') or 'record'))} receipt {escape(str(record.get('receipt_id')))}</li>"
            for record in item['evidence']
        ) or '<li>No supporting receipt in this run.</li>'
        fixes = ''.join(f'<li>{escape(step)}</li>' for step in item['immediate_fix'])
        parts.append(
            '<article>'
            f"<h2>{escape(item['id'])} {escape(item['title'])}</h2>"
            f"<p><span class=\"pill\">{escape(item['status'])}</span> "
            f"Severity {escape(item['severity'])} · Confidence {escape(str(item['confidence'] or 'not recorded'))} "
            f"· Urgency {escape(str(item['urgency'] or 'not recorded'))}</p>"
            f"<p>{escape(item['what_happened'])}</p>"
            f"<p>{' · '.join(badges)}</p>"
            f"<h3>Evidence</h3><ul>{evidence}</ul>"
            f"<h3>Immediate fix</h3><p>Recommendations only. Nothing here is sent to the plant.</p><ol>{fixes}</ol>"
            '</article>'
        )
    parts.append('<h2>Defense-evasion alerts</h2>')
    for item in report.get('evasions') or []:
        fixes = ''.join(f'<li>{escape(step)}</li>' for step in item['immediate_fix'])
        parts.append(
            '<article>'
            f"<h2>{escape(item['id'])} {escape(item['title'])}</h2>"
            f"<p><span class=\"pill\">{escape(item['status'])}</span> {escape(item['what_happened'])}</p>"
            f"<p>{escape(item.get('honesty') or '')}</p>"
            f"<h3>Immediate fix</h3><ol>{fixes}</ol></article>"
        )
    parts.append('<h2>Out of scope</h2><ul>')
    for item in report['out_of_scope']:
        parts.append(f"<li><a href=\"{escape(item['url'])}\">{escape(item['id'])}</a> {escape(item['note'])}</li>")
    parts.append('</ul></body></html>')
    return ''.join(parts)


def render_json(report):
    return json.dumps(report, indent=2)
