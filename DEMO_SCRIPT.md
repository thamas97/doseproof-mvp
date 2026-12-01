# Sequential live demo

Audience: Professor Leonid. One browser is enough. Use a second window only if the room display is mirrored and you want the desk sign-in off to the side.

URL: https://doseproof-mvp.onrender.com

## Warm-up

Open the site once before anyone sits down. A free Render service that has been idle takes about a minute to wake. After it answers, leave it on Live Overview until the four threat tiles are green. That first minute is the host, not a failed check.

Sign in on the operator desk as `tranos` / `demo-operator`, then return to the evidence desk. The Threats tab stays locked until that session exists. A viewer who is not signed in can watch and cannot press the triggers.

## 0:00 Baseline — Live Overview

Tab: **Live Overview** (`#overview`).

Say: DoseProof is watching copies from a simulated plant. This page cannot send a command. The four tiles are green because the saved feed, delivery, and both sensors agree, and nobody has sent an unapproved command. Monitoring, before the first sample, is not an alert.

The audience should see four PASS tiles, an empty alert list on the Threats tab, and a green donut on Assurance.

## 1:00 THREAT-01 — Threats and Escalation

Tab: **Threats and Escalation** (`#threats`).

Click **THREAT-01 Unauthorized command**. The other three triggers go dull until reset.

Say: Tranos is a real operator account. He just sent 20 mg/s with no approver. The account was valid. The command was not.

The audience should see the THREAT-01 tile flip to FAIL, a red mark on the tab if you are still on Overview, and the finding open: evidence receipts, T1692.001 (classic T0855), severity high, confidence separate from urgency, and the immediate-fix list. Say the fixes are advice. Nothing on this page is sent to the plant. Read the line that says how many seconds after the button, and the step.

## 2:15 Reset — Live Overview

Click **Reset to baseline**.

Say: This starts a new run. The run we just watched is still in the dropdown, and its incident report still downloads.

Tab: **Live Overview**. Wait until the four tiles are green again and the alert list is empty.

## 3:00 THREAT-02

Tab: **Threats and Escalation**. Click **THREAT-02 Cut delivery in half**.

Say: The accepted setting stays put. What the pump delivers is cut in half. Those are different facts.

The audience should see only THREAT-02 go FAIL. The finding names the two mg/s numbers.

## 3:45 Reset, then THREAT-03

Reset to baseline. Confirm Overview is green.

Tab: **Threats and Escalation**. Click **THREAT-03 Spoof Sensor A**.

Say: Sensor A now reports 5 mg/L. Sensor B is still reading the model. The check fails because the good-quality sample does not match the water.

## 4:30 Reset, then THREAT-04

Reset to baseline. Confirm Overview is green.

Click **THREAT-04 Conceal a setting**.

Say: Plant feedback now shows 30 mg/s and there is no command and no approval for that number. The trail is missing. That is the detection.

## 5:30 Close

Reset once more if you want the room to leave on a green board.

Optional, not required: **Approved control case** on a quiet baseline. It records Emmanuel requesting, Thabani approving, and Tranos executing 20 mg/s. The control tile stays quiet until step 8, then PASS. Say PASS means those copies agree. It does not certify water.

Open **Assurance and Audit** for the donut, the sensor chart, and the JSON, Markdown, or print report. Open **Logs and Receipts** if someone asks to see the raw row. The log scrolls inside its card.

Out of scope, in one sentence: public-facing exploit, firmware, and network sniffing are not in this model. The observer refusing writes, and this page having no command button, are the passive boundary.
