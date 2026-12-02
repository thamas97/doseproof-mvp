"""Read-only forensic incident report generator (JSON & Markdown) from immutable SQLite receipts.

Pure monitor-side module: ZERO plant imports, ZERO write capabilities.
All recommended remediation steps are strictly advisory.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone


def build_incident_report(conn, run_id: str | None, soc: dict, findings: list[dict], changes: list[dict], assurance: list[dict], errors: list[dict]) -> dict:
    """Assemble an evidence-backed forensic report for a captured run."""
    receipt_ids = []
    seen = set()
    for group in (changes, assurance, findings, soc.get('evasions') or []):
        for item in group:
            for ref in item.get('supporting_records') or []:
                rid = ref.get('receipt_id')
                if rid and rid not in seen:
                    seen.add(rid)
                    receipt_ids.append(rid)

    receipt_hashes = []
    if receipt_ids:
        placeholders = ','.join('?' for _ in receipt_ids[:40])
        rows = conn.execute(
            f'SELECT receipt_id, received_at_utc, body_sha256, normalized_id FROM raw_events '
            f'WHERE receipt_id IN ({placeholders}) ORDER BY received_at_utc ASC',
            tuple(receipt_ids[:40]),
        ).fetchall()
        receipt_hashes = [dict(r) for r in rows]

    active_scenarios = [s for s in soc.get('scenarios', []) if s['status'] in ('DETECTED', 'UNVERIFIED')]
    return {
        'report_version': '1.0',
        'generated_at_utc': datetime.now(timezone.utc).isoformat(),
        'run_id': run_id,
        'disclaimer': (
            'Educational OT security simulation. DoseProof is strictly passive and read-only. '
            'All remediation items below are recommendations only; nothing is sent to the simulated plant.'
        ),
        'overall_posture': soc.get('overall_posture'),
        'active_threat_count': soc.get('active_threat_count', 0),
        'active_evasion_count': soc.get('active_evasion_count', 0),
        'fuxa_vs_doseproof': soc.get('fuxa_vs_doseproof'),
        'active_threats': active_scenarios,
        'evasion_alerts': soc.get('evasions', []),
        'validation_and_conflict_errors': errors[:25],
        'receipt_integrity_manifest': receipt_hashes,
        'mitre_architectural_controls': soc.get('mitre_coverage', []),
        'mitre_out_of_scope': soc.get('mitre_out_of_scope', []),
    }


def render_markdown_report(report: dict) -> str:
    """Render a crisp investigator-ready Markdown forensic brief."""
    lines = [
        f"# DoseProof Forensic Incident Report — `{report.get('run_id') or 'no-run'}`",
        "",
        f"- **Generated (UTC):** `{report['generated_at_utc']}`",
        f"- **Overall Posture:** `{report.get('overall_posture')}`",
        f"- **Active Threats:** `{report.get('active_threat_count')}` · **Defense Evasions Exposed:** `{report.get('active_evasion_count')}`",
        f"- **Boundary Notice:** {report['disclaimer']}",
        "",
    ]
    cmp_block = report.get('fuxa_vs_doseproof') or {}
    lines += [
        "## SCADA / FUXA Posture vs. DoseProof Moat",
        "",
        f"- **FUXA / SCADA View:** `{cmp_block.get('scada_posture', '—')}`",
        f"- **DoseProof Independent View:** `{cmp_block.get('doseproof_posture', '—')}`",
        f"- **Summary:** {cmp_block.get('moat_headline', '—')}",
        "",
    ]

    threats = report.get('active_threats') or []
    lines.append("## Active Threat & Defense Evasion Findings")
    lines.append("")
    if not threats:
        lines.append("No active threats detected for this run (clean baseline).")
        lines.append("")
    for sc in threats:
        mitre = ', '.join(
            f"{m['id']}" + (f" (classic {m['classic_id']})" if m.get('classic_id') else '') + f" {m['name']}"
            for m in sc.get('mitre_ics', [])
        )
        lines += [
            f"### {sc['code']} — {sc['title']} (`{sc['severity']}` / `{sc['status']}`)",
            f"- **Finding:** {sc['reason']}",
            f"- **MITRE ATT&CK for ICS:** {mitre}",
            f"- **Escalation Target:** {sc['escalation_target']} (SLA: {sc['sla_minutes']} min)",
            f"- **Why FUXA Missed / Was Misled:** {sc['fuxa_blind_spot']}",
            f"- **How DoseProof Exposed It:** {sc['doseproof_moat']}",
            f"- **Boundary / What This Does Not Prove:** {sc['what_it_does_not_prove']}",
        ]
        ev = sc.get('evasion_verdict')
        if ev:
            lines.append(f"- **Paired Defense Evasion (`{sc['evasion_code']}` / `{ev.get('rule_id')}`):** {ev.get('reason')}")
        lines.append("- **Recommended Immediate Actions (Advisory Only):**")
        for idx, act in enumerate(sc.get('recommended_actions') or [], 1):
            lines.append(f"  {idx}. {act}")
        lines.append("")

    receipts = report.get('receipt_integrity_manifest') or []
    lines += ["## Immutable Evidence Receipt Manifest (SHA-256)", ""]
    if not receipts:
        lines.append("_No supporting receipts recorded._")
    else:
        lines.append("| Receipt ID | Received UTC | SHA-256 (first 16) |")
        lines.append("| --- | --- | --- |")
        for r in receipts:
            lines.append(f"| `{r['receipt_id']}` | `{r['received_at_utc']}` | `{str(r['body_sha256'])[:16]}…` |")
    lines.append("")
    return "\n".join(lines)
