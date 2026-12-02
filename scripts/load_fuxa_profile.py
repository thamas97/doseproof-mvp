"""Generate and load the DoseProof FUXA Target Profile (Modbus 127.0.0.1:1502 + 5 native SCADA alarms).

Why Modbus directly?
  Stage 1 of the live demo runs the simulated plant + FUXA WITHOUT DoseProof active.
  Polling Modbus TCP 127.0.0.1:1502 directly means FUXA works completely independently
  of DoseProof (:5001/:5002), while its 5 realistic SCADA threshold alarms prove
  how defense evasion bypasses or misleads a standard HMI/SCADA view.

Usage:
  python scripts/load_fuxa_profile.py --generate          # regenerate saved FUXA exports
  python scripts/load_fuxa_profile.py                     # push saved profile to running FUXA (:1881)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FUXA_DIR = ROOT / "fuxa"
TARGET_PROFILE_PATH = FUXA_DIR / "doseproof-target-profile.fuxap"
OBSERVER_PROJECT_PATH = FUXA_DIR / "doseproof-observer-project.json"
PROCESS_OVERVIEW_PATH = FUXA_DIR / "doseproof-process-overview.fuxap"

DEVICE_ID = "d_c29a014a-eee1442d"

# Exact 13 contract UInt16 holding registers (UI address = protocol address + 1)
TAGS = {
    "t_bb06dc7b-b50b4ba4": ("sensor_a_mg_l", 1, 100),
    "t_8974e484-af4649f7": ("sensor_b_mg_l", 2, 100),
    "t_e7040437-136f4251": ("flow_l_s", 3, 100),
    "t_7407e8ce-3df34ce9": ("requested_feed_mg_s", 4, 100),
    "t_be64c33e-b3ef4d07": ("accepted_feed_mg_s", 5, 100),
    "t_e62cbcbe-ed424397": ("actual_delivery_mg_s", 6, 100),
    "t_9bade303-743047d6": ("pump_running", 7, None),
    "t_3bdd30af-25fc4c2a": ("ack_counter", 8, None),
    "t_48a9a7dd-67fe45f1": ("sensor_a_quality", 9, None),
    "t_4ddc45c3-02f44160": ("sensor_b_quality", 10, None),
    "t_d04184cf-aa7347f4": ("sensor_a_age_s", 11, None),
    "t_0ca67222-6a964ac7": ("sensor_b_age_s", 12, None),
    "t_862a69d7-8fe447d": ("tick_counter", 13, None),
}


def _alarm_sub(enabled: bool, min_v: float, max_v: float, text: str, group: str, bkcolor: str, color: str) -> dict:
    return {
        "enabled": enabled,
        "min": min_v,
        "max": max_v,
        "timedelay": 0,
        "checkdelay": 1,
        "ackmode": "float",
        "text": text,
        "group": group,
        "bkcolor": bkcolor,
        "color": color,
    }


def _disabled_sub() -> dict:
    return {
        "enabled": False,
        "min": 0,
        "max": 0,
        "timedelay": 0,
        "checkdelay": 1,
        "ackmode": "float",
        "text": "",
        "group": "",
        "bkcolor": "",
        "color": "",
    }


def build_alarms() -> list[dict]:
    """Five realistic SCADA alarms designed to show defense evasion vs. DoseProof."""
    return [
        {
            "name": "CHLORINE_HIGH_SENSOR_A",
            "property": {"variableId": "t_bb06dc7b-b50b4ba4", "variableSrc": DEVICE_ID},
            "highhigh": _alarm_sub(
                True, 3.0, 99.0,
                "HIGH-HIGH CHLORINE: Sensor A >= 3.00 mg/L (FUXA trusts quality=good; fires false overdose panic during THREAT-03 spoof)",
                "Water Quality", "#dc2626", "#ffffff",
            ),
            "high": _disabled_sub(),
            "low": _disabled_sub(),
            "info": _disabled_sub(),
            "actions": {"enabled": False, "values": []},
        },
        {
            "name": "CHLORINE_LOW_SENSOR_B",
            "property": {"variableId": "t_8974e484-af4649f7", "variableSrc": DEVICE_ID},
            "highhigh": _disabled_sub(),
            "high": _alarm_sub(
                True, 0.0, 0.65,
                "LOW CHLORINE: Sensor B <= 0.65 mg/L (Delayed process alarm — fires only after contact-tank transport delay)",
                "Water Quality", "#d97706", "#ffffff",
            ),
            "low": _disabled_sub(),
            "info": _disabled_sub(),
            "actions": {"enabled": False, "values": []},
        },
        {
            "name": "PUMP_STOPPED",
            "property": {"variableId": "t_9bade303-743047d6", "variableSrc": DEVICE_ID},
            "highhigh": _alarm_sub(
                True, 0, 0,
                "PUMP STOPPED: Dosing Pump 1 Halted (Evaded in THREAT-02 when pump stays RUNNING at 50% delivery)",
                "Equipment", "#dc2626", "#ffffff",
            ),
            "high": _disabled_sub(),
            "low": _disabled_sub(),
            "info": _disabled_sub(),
            "actions": {"enabled": False, "values": []},
        },
        {
            "name": "FEED_LIMIT_HIGH",
            "property": {"variableId": "t_be64c33e-b3ef4d07", "variableSrc": DEVICE_ID},
            "highhigh": _disabled_sub(),
            "high": _alarm_sub(
                True, 26.0, 999.0,
                "HIGH FEED RATE: Accepted Feed >= 26.0 mg/s (Evaded in THREAT-01 @ 20 mg/s and THREAT-04 @ 24 mg/s)",
                "Dosing Control", "#d97706", "#ffffff",
            ),
            "low": _disabled_sub(),
            "info": _disabled_sub(),
            "actions": {"enabled": False, "values": []},
        },
        {
            "name": "SENSOR_A_STALE",
            "property": {"variableId": "t_d04184cf-aa7347f4", "variableSrc": DEVICE_ID},
            "highhigh": _disabled_sub(),
            "high": _disabled_sub(),
            "low": _alarm_sub(
                True, 10, 65535,
                "SENSOR A STALE: Age >= 10s (Late telemetry timeout during THREAT-01; misses unapproved 20 mg/s command)",
                "Telemetry", "#2563eb", "#ffffff",
            ),
            "info": _disabled_sub(),
            "actions": {"enabled": False, "values": []},
        },
    ]


def _val_item(elem_id: str, label: str, tag_id: str, digits: int) -> tuple[str, dict]:
    return elem_id, {
        "id": elem_id,
        "type": "svg-ext-value",
        "name": label,
        "label": "Value",
        "property": {
            "events": [],
            "variable": label,
            "variableId": tag_id,
            "variableSrc": DEVICE_ID,
            "ranges": [{"type": "unit", "fractionDigits": digits}],
        },
    }


def _color_item(elem_id: str, label: str, tag_id: str, ranges: list[dict]) -> tuple[str, dict]:
    return elem_id, {
        "id": elem_id,
        "type": "svg-ext-shapes",
        "name": label,
        "label": "Shape",
        "property": {
            "events": [],
            "variable": label,
            "variableId": tag_id,
            "variableSrc": DEVICE_ID,
            "ranges": ranges,
        },
    }


def build_svg_and_items() -> tuple[str, dict]:
    items = dict([
        _val_item("VAL_flow", "Inlet Flow (L/s)", "t_e7040437-136f4251", 2),
        _val_item("VAL_req_feed", "Requested Feed (mg/s)", "t_7407e8ce-3df34ce9", 2),
        _val_item("VAL_acc_feed", "Accepted Feed (mg/s)", "t_be64c33e-b3ef4d07", 2),
        _val_item("VAL_delivery", "Actual Delivery (mg/s)", "t_e62cbcbe-ed424397", 2),
        _val_item("VAL_pump", "Pump State (1=RUN)", "t_9bade303-743047d6", 0),
        _val_item("VAL_sensor_a", "Sensor A (mg/L)", "t_bb06dc7b-b50b4ba4", 2),
        _val_item("VAL_sensor_b", "Sensor B (mg/L)", "t_8974e484-af4649f7", 2),
        _val_item("VAL_a_qual", "Sensor A Quality", "t_48a9a7dd-67fe45f1", 0),
        _val_item("VAL_b_qual", "Sensor B Quality", "t_4ddc45c3-02f44160", 0),
        _val_item("VAL_a_age", "Sensor A Age (s)", "t_d04184cf-aa7347f4", 0),
        _val_item("VAL_b_age", "Sensor B Age (s)", "t_0ca67222-6a964ac7", 0),
        _val_item("VAL_ack", "Ack Counter", "t_3bdd30af-25fc4c2a", 0),
        _val_item("VAL_tick", "Simulation Step", "t_862a69d7-8fe447d", 0),
        _color_item("SHP_pump_led", "Pump Status LED", "t_9bade303-743047d6", [
            {"min": 1, "max": 1, "color": "#10b981", "stroke": "#34d399"},
            {"min": 0, "max": 0, "color": "#ef4444", "stroke": "#fca5a5"},
        ]),
        _color_item("SHP_sa_led", "Sensor A Threshold LED", "t_bb06dc7b-b50b4ba4", [
            {"min": 0, "max": 2.99, "color": "#10b981", "stroke": "#34d399"},
            {"min": 3.0, "max": 99.0, "color": "#ef4444", "stroke": "#fca5a5"},
        ]),
        _color_item("SHP_sb_led", "Sensor B Threshold LED", "t_8974e484-af4649f7", [
            {"min": 0.66, "max": 2.99, "color": "#10b981", "stroke": "#34d399"},
            {"min": 0, "max": 0.65, "color": "#f59e0b", "stroke": "#fde68a"},
            {"min": 3.0, "max": 99.0, "color": "#ef4444", "stroke": "#fca5a5"},
        ]),
    ])

    svg = """<svg width="1280" height="720" viewBox="0 0 1280 720" xmlns="http://www.w3.org/2000/svg">
  <rect width="1280" height="720" fill="#080d14"/>
  <!-- Top SCADA Header -->
  <rect x="20" y="16" width="1240" height="62" rx="8" fill="#0f1722" stroke="#1e2d40" stroke-width="1.5"/>
  <text x="40" y="45" fill="#e6edf5" font-family="Segoe UI, system-ui, sans-serif" font-size="20" font-weight="700">FUXA SCADA / HMI — WATER CHLORINATION TARGET PROFILE</text>
  <text x="40" y="65" fill="#8b9db3" font-family="Consolas, monospace" font-size="12">Direct Read-Only Modbus TCP 127.0.0.1:1502 (Device 1 · 1000ms Poll) · Works Independently of DoseProof</text>
  <rect x="970" y="28" width="130" height="38" rx="6" fill="#131e2c" stroke="#24354a"/>
  <text x="984" y="43" fill="#8b9db3" font-family="Segoe UI, sans-serif" font-size="10" font-weight="600">SIM STEP</text>
  <g id="VAL_tick" type="svg-ext-value"><text x="984" y="60" fill="#38bdf8" font-family="Consolas, monospace" font-size="16" font-weight="700">—</text></g>
  <rect x="1112" y="28" width="130" height="38" rx="6" fill="#131e2c" stroke="#24354a"/>
  <text x="1126" y="43" fill="#8b9db3" font-family="Segoe UI, sans-serif" font-size="10" font-weight="600">ACK COUNT</text>
  <g id="VAL_ack" type="svg-ext-value"><text x="1126" y="60" fill="#e6edf5" font-family="Consolas, monospace" font-size="16" font-weight="700">—</text></g>

  <!-- Process Flow Pipes -->
  <line x1="250" y1="245" x2="365" y2="245" stroke="#0284c7" stroke-width="10" stroke-linecap="round"/>
  <line x1="655" y1="245" x2="770" y2="245" stroke="#0284c7" stroke-width="10" stroke-linecap="round"/>
  <line x1="990" y1="195" x2="1040" y2="195" stroke="#38bdf8" stroke-width="5"/>
  <line x1="990" y1="305" x2="1040" y2="305" stroke="#38bdf8" stroke-width="5"/>

  <!-- Card 1: Raw Water Inlet -->
  <rect x="24" y="120" width="226" height="250" rx="10" fill="#0f1722" stroke="#24354a" stroke-width="1.5"/>
  <text x="42" y="150" fill="#38bdf8" font-family="Consolas, monospace" font-size="11" font-weight="700">STAGE 01 · INLET</text>
  <text x="42" y="172" fill="#e6edf5" font-family="Segoe UI, sans-serif" font-size="16" font-weight="700">Raw Water Flow</text>
  <rect x="42" y="196" width="190" height="72" rx="8" fill="#131e2c" stroke="#233347"/>
  <text x="56" y="217" fill="#8b9db3" font-family="Segoe UI, sans-serif" font-size="11">FLOW RATE (L/s)</text>
  <g id="VAL_flow" type="svg-ext-value"><text x="56" y="254" fill="#38bdf8" font-family="Consolas, monospace" font-size="30" font-weight="700">—</text></g>
  <text x="42" y="300" fill="#8b9db3" font-family="Segoe UI, sans-serif" font-size="12">Nominal baseline: 10.00 L/s</text>
  <text x="42" y="322" fill="#64748b" font-family="Consolas, monospace" font-size="11">Holding Reg 400003 (÷100)</text>

  <!-- Card 2: Chlorine Dosing Skid -->
  <rect x="365" y="104" width="290" height="288" rx="10" fill="#0f1722" stroke="#24354a" stroke-width="1.5"/>
  <text x="385" y="132" fill="#38bdf8" font-family="Consolas, monospace" font-size="11" font-weight="700">STAGE 02 · CHEMICAL FEED</text>
  <text x="385" y="154" fill="#e6edf5" font-family="Segoe UI, sans-serif" font-size="16" font-weight="700">Dosing Pump 1 (NaOCl)</text>
  <circle id="SHP_pump_led" cx="626" cy="144" r="11" fill="#10b981" stroke="#34d399" stroke-width="2"/>
  <rect x="385" y="172" width="120" height="60" rx="6" fill="#131e2c" stroke="#233347"/>
  <text x="396" y="190" fill="#8b9db3" font-family="Segoe UI, sans-serif" font-size="10">PUMP (1=RUN)</text>
  <g id="VAL_pump" type="svg-ext-value"><text x="396" y="220" fill="#10b981" font-family="Consolas, monospace" font-size="24" font-weight="700">—</text></g>
  <rect x="515" y="172" width="120" height="60" rx="6" fill="#131e2c" stroke="#233347"/>
  <text x="526" y="190" fill="#8b9db3" font-family="Segoe UI, sans-serif" font-size="10">REQUESTED mg/s</text>
  <g id="VAL_req_feed" type="svg-ext-value"><text x="526" y="220" fill="#cbd5e1" font-family="Consolas, monospace" font-size="22" font-weight="700">—</text></g>
  <rect x="385" y="242" width="120" height="68" rx="6" fill="#131e2c" stroke="#233347"/>
  <text x="396" y="260" fill="#8b9db3" font-family="Segoe UI, sans-serif" font-size="10">ACCEPTED mg/s</text>
  <g id="VAL_acc_feed" type="svg-ext-value"><text x="396" y="294" fill="#fbbf24" font-family="Consolas, monospace" font-size="24" font-weight="700">—</text></g>
  <rect x="515" y="242" width="120" height="68" rx="6" fill="#131e2c" stroke="#233347"/>
  <text x="526" y="260" fill="#8b9db3" font-family="Segoe UI, sans-serif" font-size="10">DELIVERY mg/s</text>
  <g id="VAL_delivery" type="svg-ext-value"><text x="526" y="294" fill="#38bdf8" font-family="Consolas, monospace" font-size="24" font-weight="700">—</text></g>
  <text x="385" y="336" fill="#94a3b8" font-family="Segoe UI, sans-serif" font-size="11.5">SCADA Alarm: PUMP_STOPPED (=0)</text>
  <text x="385" y="356" fill="#94a3b8" font-family="Segoe UI, sans-serif" font-size="11.5">SCADA Alarm: FEED_LIMIT_HIGH (&gt;=26 mg/s)</text>
  <text x="385" y="376" fill="#f59e0b" font-family="Consolas, monospace" font-size="11">Blind Spot: No approval check or delivery diff!</text>

  <!-- Card 3: Contact Tank -->
  <rect x="770" y="130" width="220" height="230" rx="10" fill="#0f1722" stroke="#24354a" stroke-width="1.5"/>
  <text x="790" y="158" fill="#38bdf8" font-family="Consolas, monospace" font-size="11" font-weight="700">STAGE 03 · MIXING</text>
  <text x="790" y="180" fill="#e6edf5" font-family="Segoe UI, sans-serif" font-size="16" font-weight="700">Contact Tank</text>
  <rect x="792" y="198" width="176" height="110" rx="8" fill="#0b2d42" stroke="#0284c7" stroke-width="1.5"/>
  <text x="808" y="232" fill="#7dd3fc" font-family="Segoe UI, sans-serif" font-size="12" font-weight="600">CHLORINE RESIDUAL</text>
  <text x="808" y="256" fill="#e0f2fe" font-family="Consolas, monospace" font-size="12">4-step transport delay</text>
  <text x="808" y="276" fill="#e0f2fe" font-family="Consolas, monospace" font-size="12">Demand: 0.50 mg/L</text>
  <text x="808" y="296" fill="#7dd3fc" font-family="Consolas, monospace" font-size="11">Baseline target: 1.00 mg/L</text>
  <text x="790" y="340" fill="#64748b" font-family="Segoe UI, sans-serif" font-size="11">Sampled independently by A &amp; B</text>

  <!-- Card 4: Sensor A -->
  <rect x="1040" y="104" width="220" height="140" rx="10" fill="#0f1722" stroke="#24354a" stroke-width="1.5"/>
  <text x="1056" y="128" fill="#38bdf8" font-family="Consolas, monospace" font-size="11" font-weight="700">ANALYZER A · PRIMARY</text>
  <circle id="SHP_sa_led" cx="1238" cy="124" r="9" fill="#10b981" stroke="#34d399" stroke-width="2"/>
  <g id="VAL_sensor_a" type="svg-ext-value"><text x="1056" y="176" fill="#e6edf5" font-family="Consolas, monospace" font-size="34" font-weight="700">—</text></g>
  <text x="1165" y="176" fill="#8b9db3" font-family="Consolas, monospace" font-size="13">mg/L</text>
  <text x="1056" y="204" fill="#94a3b8" font-family="Consolas, monospace" font-size="11.5">Quality(0=Good):</text>
  <g id="VAL_a_qual" type="svg-ext-value"><text x="1182" y="204" fill="#10b981" font-family="Consolas, monospace" font-size="12" font-weight="700">—</text></g>
  <text x="1056" y="226" fill="#94a3b8" font-family="Consolas, monospace" font-size="11.5">Sample Age (s):</text>
  <g id="VAL_a_age" type="svg-ext-value"><text x="1182" y="226" fill="#38bdf8" font-family="Consolas, monospace" font-size="12" font-weight="700">—</text></g>

  <!-- Card 5: Sensor B -->
  <rect x="1040" y="254" width="220" height="140" rx="10" fill="#0f1722" stroke="#24354a" stroke-width="1.5"/>
  <text x="1056" y="278" fill="#38bdf8" font-family="Consolas, monospace" font-size="11" font-weight="700">ANALYZER B · PEER</text>
  <circle id="SHP_sb_led" cx="1238" cy="274" r="9" fill="#10b981" stroke="#34d399" stroke-width="2"/>
  <g id="VAL_sensor_b" type="svg-ext-value"><text x="1056" y="326" fill="#e6edf5" font-family="Consolas, monospace" font-size="34" font-weight="700">—</text></g>
  <text x="1165" y="326" fill="#8b9db3" font-family="Consolas, monospace" font-size="13">mg/L</text>
  <text x="1056" y="354" fill="#94a3b8" font-family="Consolas, monospace" font-size="11.5">Quality(0=Good):</text>
  <g id="VAL_b_qual" type="svg-ext-value"><text x="1182" y="354" fill="#10b981" font-family="Consolas, monospace" font-size="12" font-weight="700">—</text></g>
  <text x="1056" y="376" fill="#94a3b8" font-family="Consolas, monospace" font-size="11.5">Sample Age (s):</text>
  <g id="VAL_b_age" type="svg-ext-value"><text x="1182" y="376" fill="#38bdf8" font-family="Consolas, monospace" font-size="12" font-weight="700">—</text></g>

  <!-- Bottom SCADA Defense-Evasion Reference Strip -->
  <rect x="24" y="424" width="1236" height="274" rx="10" fill="#0f1722" stroke="#24354a" stroke-width="1.5"/>
  <text x="44" y="454" fill="#f59e0b" font-family="Consolas, monospace" font-size="12" font-weight="700">SCADA ALARM PROFILE &amp; DEFENSE EVASION LIMITATIONS (OPEN FUXA ALARM BELL IN TOP BAR)</text>
  <text x="44" y="476" fill="#94a3b8" font-family="Segoe UI, sans-serif" font-size="13">FUXA only monitors raw Modbus tag limits. It cannot verify 2-person approval, compare accepted vs. actual delivery, validate sensors against water physics, or detect missing audit trails.</text>

  <!-- 4 Compact Threat Blind-Spot Boxes -->
  <rect x="44" y="496" width="286" height="182" rx="8" fill="#131e2c" stroke="#233347"/>
  <text x="60" y="520" fill="#ef4444" font-family="Consolas, monospace" font-size="12" font-weight="700">THREAT-01 · INSIDER BYPASS</text>
  <text x="60" y="544" fill="#e6edf5" font-family="Segoe UI, sans-serif" font-size="12.5" font-weight="600">20 mg/s unapproved + Sensor A silent</text>
  <text x="60" y="570" fill="#fbbf24" font-family="Segoe UI, sans-serif" font-size="12">FUXA: 20 &lt; 26 mg/s limit -&gt; NO feed</text>
  <text x="60" y="588" fill="#fbbf24" font-family="Segoe UI, sans-serif" font-size="12">alarm. Only late low Sensor A stale.</text>
  <text x="60" y="618" fill="#34d399" font-family="Segoe UI, sans-serif" font-size="12">DoseProof: CRITICAL THREAT-01 +</text>
  <text x="60" y="636" fill="#34d399" font-family="Segoe UI, sans-serif" font-size="12">EVASION-01 (Reporting Blocked).</text>
  <text x="60" y="662" fill="#64748b" font-family="Consolas, monospace" font-size="11">MITRE: T0859 · T1692.001 · T1691.002</text>

  <rect x="348" y="496" width="286" height="182" rx="8" fill="#131e2c" stroke="#233347"/>
  <text x="364" y="520" fill="#ef4444" font-family="Consolas, monospace" font-size="12" font-weight="700">THREAT-02 · DELIVERY TAMPER</text>
  <text x="364" y="544" fill="#e6edf5" font-family="Segoe UI, sans-serif" font-size="12.5" font-weight="600">Approved 20 mg/s, actual cut to 10</text>
  <text x="364" y="570" fill="#fbbf24" font-family="Segoe UI, sans-serif" font-size="12">FUXA: Pump=1 (GREEN), PUMP_STOPPED</text>
  <text x="364" y="588" fill="#fbbf24" font-family="Segoe UI, sans-serif" font-size="12">never fires. Low Cl2 trips too late.</text>
  <text x="364" y="618" fill="#34d399" font-family="Segoe UI, sans-serif" font-size="12">DoseProof: CRITICAL THREAT-02 +</text>
  <text x="364" y="636" fill="#34d399" font-family="Segoe UI, sans-serif" font-size="12">EVASION-02 on tick 1 (&lt;1.5s).</text>
  <text x="364" y="662" fill="#64748b" font-family="Consolas, monospace" font-size="11">MITRE: T0836 · T0831 · T0835</text>

  <rect x="652" y="496" width="286" height="182" rx="8" fill="#131e2c" stroke="#233347"/>
  <text x="668" y="520" fill="#ef4444" font-family="Consolas, monospace" font-size="12" font-weight="700">THREAT-03 · SENSOR SPOOF</text>
  <text x="668" y="544" fill="#e6edf5" font-family="Segoe UI, sans-serif" font-size="12.5" font-weight="600">Sensor A = 5.00 mg/L (quality=good)</text>
  <text x="668" y="570" fill="#fbbf24" font-family="Segoe UI, sans-serif" font-size="12">FUXA: Fires RED HIGH-HIGH Overdose</text>
  <text x="668" y="588" fill="#fbbf24" font-family="Segoe UI, sans-serif" font-size="12">false panic! Trusts quality=good.</text>
  <text x="668" y="618" fill="#34d399" font-family="Segoe UI, sans-serif" font-size="12">DoseProof: CRITICAL THREAT-03 +</text>
  <text x="668" y="636" fill="#34d399" font-family="Segoe UI, sans-serif" font-size="12">EVASION-03 + 409 tamper conflict.</text>
  <text x="668" y="662" fill="#64748b" font-family="Consolas, monospace" font-size="11">MITRE: T1692.002 · T0832 · T1562.001</text>

  <rect x="956" y="496" width="286" height="182" rx="8" fill="#131e2c" stroke="#233347"/>
  <text x="972" y="520" fill="#ef4444" font-family="Consolas, monospace" font-size="12" font-weight="700">THREAT-04 · CONCEALED WRITE</text>
  <text x="972" y="544" fill="#e6edf5" font-family="Segoe UI, sans-serif" font-size="12.5" font-weight="600">Feed jumps 15 -&gt; 24 mg/s, zero trail</text>
  <text x="972" y="570" fill="#fbbf24" font-family="Segoe UI, sans-serif" font-size="12">FUXA: 0 ALARMS! 24 &lt; 26 limit,</text>
  <text x="972" y="588" fill="#fbbf24" font-family="Segoe UI, sans-serif" font-size="12">delivery matches, completely blind.</text>
  <text x="972" y="618" fill="#34d399" font-family="Segoe UI, sans-serif" font-size="12">DoseProof: CRITICAL THREAT-04 +</text>
  <text x="972" y="636" fill="#34d399" font-family="Segoe UI, sans-serif" font-size="12">EVASION-04 (Silent Audit Channel).</text>
  <text x="972" y="662" fill="#64748b" font-family="Consolas, monospace" font-size="11">MITRE: T0872 · T0878 · T1562.006</text>
</svg>"""
    return svg, items


def build_project(name: str = "DoseProof Target Profile") -> dict:
    tags = {}
    for tag_id, (tag_name, address, divisor) in TAGS.items():
        tags[tag_id] = {
            "id": tag_id,
            "name": tag_name,
            "type": "UInt16",
            "memaddress": "400000",
            "address": address,
            "divisor": divisor,
            "daq": {"enabled": False, "interval": 60, "changed": False, "restored": False},
            "description": None,
        }

    svg, items = build_svg_and_items()
    view_id = "v_101088410ab-451012"

    return {
        "name": name,
        "version": "1.00",
        "server": {"id": "0", "name": "FUXA Server", "type": "FuxaServer", "property": {}, "polling": 1000},
        "devices": {
            "0": {
                "id": "0",
                "name": "FUXA Server",
                "type": "FuxaServer",
                "property": {},
                "polling": 1000,
                "enabled": True,
                "tags": {
                    "t_82e9374f-d3614c4b": {
                        "id": "t_82e9374f-d3614c4b",
                        "name": "Observer Connection Status",
                        "label": "Observer Connection Status",
                        "type": "number",
                        "memaddress": DEVICE_ID,
                        "daq": {"enabled": False, "interval": 60, "changed": False, "restored": False},
                        "init": "",
                        "sysType": 1,
                    }
                },
            },
            DEVICE_ID: {
                "id": DEVICE_ID,
                "name": "Observer",
                "enabled": True,
                "property": {
                    "address": "127.0.0.1:1502",
                    "port": None,
                    "slot": None,
                    "rack": None,
                    "slaveid": "1",
                    "baudrate": 9600,
                    "databits": 8,
                    "stopbits": 1,
                    "parity": "None",
                    "delay": 10,
                    "forceFC16": False,
                },
                "type": "ModbusTCP",
                "polling": 1000,
                "tags": tags,
            },
        },
        "hmi": {
            "views": [
                {
                    "id": view_id,
                    "name": "Plant SCADA & Alarms",
                    "profile": {
                        "width": 1280,
                        "height": 720,
                        "bkcolor": "#080d14",
                        "margin": 0,
                        "align": "topCenter",
                        "gridType": "fixed",
                        "viewRenderDelay": 0,
                    },
                    "items": items,
                    "variables": {},
                    "svgcontent": svg,
                    "type": "svg",
                }
            ],
            "layout": {
                "autoresize": True,
                "start": view_id,
                "navigation": {
                    "mode": "over",
                    "type": "block",
                    "bkcolor": "#0f1722",
                    "fgcolor": "#e6edf5",
                    "logo": False,
                },
                "header": {
                    "title": "DoseProof Water Plant — FUXA SCADA Target Profile",
                    "alarms": "fix",
                    "infos": "float",
                    "bkcolor": "#0f1722",
                    "fgcolor": "#e6edf5",
                    "height": 46,
                    "buttonHeight": 36,
                    "fontSize": 13,
                    "itemsAnchor": "left",
                },
                "showdev": True,
                "inputdialog": "false",
                "hidenavigation": False,
                "theme": "dark",
                "loginonstart": False,
                "loginoverlaycolor": "none",
                "show_connection_error": True,
                "customStyles": "#home, #home #content { width: 100%; background: #080d14; }",
            },
        },
        "alarms": build_alarms(),
        "texts": [],
        "ar": {"enabled": False, "markers": []},
    }


def generate_exports() -> list[Path]:
    project = build_project("DoseProof Target Profile")
    text = json.dumps(project, indent=2) + "\n"
    written = []
    for path in (TARGET_PROFILE_PATH, OBSERVER_PROJECT_PATH):
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written


def ensure_modbus_plugin(fuxa_url: str = "http://127.0.0.1:1881", timeout_s: float = 120.0) -> bool:
    """Install FUXA's optional modbus-serial driver via /api/plugins if missing on a fresh clone."""
    base = fuxa_url.rstrip("/")
    try:
        with urllib.request.urlopen(f"{base}/api/plugins", timeout=10.0) as resp:
            plugins = json.loads(resp.read().decode("utf-8")) or []
    except Exception:
        return False
    modbus = next((p for p in plugins if p.get("name") == "modbus-serial"), None)
    if not modbus:
        return False
    if modbus.get("current"):
        return True
    print("      Installing FUXA modbus-serial plugin (one-time on fresh clone)...", flush=True)
    req = urllib.request.Request(
        f"{base}/api/plugins",
        data=json.dumps({"params": modbus}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return resp.status in (200, 204)


def load_into_fuxa(fuxa_url: str = "http://127.0.0.1:1881", profile_path: Path = TARGET_PROFILE_PATH, timeout_s: float = 20.0) -> dict:
    base = fuxa_url.rstrip("/")
    ensure_modbus_plugin(base)
    payload = profile_path.read_bytes()
    deadline = time.monotonic() + timeout_s
    last_err = None
    while time.monotonic() < deadline:
        try:
            req = urllib.request.Request(
                f"{base}/api/project",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                if resp.status not in (200, 204):
                    raise RuntimeError(f"Unexpected status {resp.status}")
            break
        except (urllib.error.URLError, OSError, RuntimeError) as exc:
            last_err = exc
            time.sleep(0.5)
    else:
        raise RuntimeError(f"Could not push FUXA profile to {base}/api/project: {last_err}")

    # Verify loaded project has Observer device + 5 alarms
    time.sleep(1.0)
    with urllib.request.urlopen(f"{base}/api/project", timeout=8.0) as resp:
        loaded = json.loads(resp.read().decode("utf-8"))
    alarms = loaded.get("alarms") or []
    devices = loaded.get("devices") or {}
    return {
        "fuxa_url": base,
        "devices": len(devices),
        "alarms_configured": len(alarms),
        "alarm_names": [a.get("name") for a in alarms],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate or push DoseProof FUXA Target Profile.")
    parser.add_argument("--generate", action="store_true", help="Regenerate saved FUXA export files under fuxa/.")
    parser.add_argument("--url", default="http://127.0.0.1:1881", help="Running FUXA base URL.")
    parser.add_argument("--profile", type=Path, default=TARGET_PROFILE_PATH, help="FUXA project JSON/.fuxap to load.")
    args = parser.parse_args(argv)

    if args.generate:
        paths = generate_exports()
        for p in paths:
            print(f"Generated {p.relative_to(ROOT)}")
        return 0

    if not args.profile.is_file():
        generate_exports()
    summary = load_into_fuxa(args.url, args.profile)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
