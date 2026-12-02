# Plant-floor demo

Audience: Professor Leonid. One browser is enough.

URL: https://doseproof-mvp.onrender.com

The plant on this page is simulated. The attacker control is an Atomic-style emulation: same shape as an Atomic Red Team test (technique, steps, expected detection, cleanup), run by this repo's simulator. Atomic Red Team publishes enterprise tests. These are not Atomic Red Team ICS tests, and nothing here touches real equipment. The buttons need no sign-in. The operator desk is still there for the three-person approval story, and it is not required for the four scenarios.

## Warm-up

Open the site once before anyone sits down. A free Render service that has been idle takes about a minute to wake. After it answers, stay on Live Overview. The plant keeps publishing on its own: pump state, flow, residual, and both sensors move without a click. Wait until the four threat tiles say PASS.

## 0:00 The plant is already running — Live Overview

Tab: **Live Overview** (`#overview`).

Say: This is a chemical-feed console for a simulated water plant. DoseProof only reads saved copies. It cannot send a dosing command. The yellow line says the attacker is simulated and Atomic-style. The four tiles are green because feed, delivery, and both sensors agree, and no unapproved command is in this run.

Point at the plant schematic, the sensor-health table, and the normal-activity feed. Those numbers are the latest saved samples, not typed-in metrics.

## 1:00 Attacker enters — THREAT-01 — Threats and Escalation

Tab: **Threats and Escalation** (`#threats`).

Click **THREAT-01 Command**. The other three go dull. Only one scenario runs at a time.

Say: A valid operator account sends 20 mg/s with no approver. That is T1692.001 Unauthorized Message: Command Message, which used to be T0855. Then Sensor A stops reporting while the plant and Sensor B continue. That second card is the evasion: reporting blocked, an ICS analogue of T1562.006 Indicator Blocking. It is not a Windows EDR test.

The audience should see THREAT-01 FAIL and EVASION-01 FAIL, each with a technique link, what we saw, what this does not prove, and an immediate fix. Say the fix is advice. Nothing on this page is sent to the plant. Read the seconds-after-the-attacker-step line.

Mapping note, if asked: T0836 Modify Parameter is a different technique. It is not the name of this command-message case.

## 2:00 Attacker leaves — Live Overview

Click **Attacker leaves**.

Say: Cleanup starts a new run and the plant runs normally again. The run we just watched stays in the dropdown, and its report still downloads.

Tab: **Live Overview**. Wait until the four tiles are PASS and the timeline is empty.

## 2:30 THREAT-02 — Threats and Escalation

Tab: **Threats and Escalation**.

Click **THREAT-02 Delivery**.

Say: Actual delivery is cut in half. The chlorine sensors still match the model, so a sensor-only view looks fine. The threat is T0836 Modify Parameter. The evasion card is the hidden cut: sensors agree while delivery does not. That is an analogue of indicator blocking, not the enterprise test itself.

Open the immediate fix. Then click **Attacker leaves** and wait for green tiles on **Live Overview**.

## 4:00 THREAT-03 — Threats and Escalation

Click **THREAT-03 Spoof**.

Say: Sensor A reports 5.00 mg/L and still says quality good. The model and Sensor B do not. The technique is T1692.002 Unauthorized Message: Reporting Message, classic T0856. The evasion is trusting that good flag, an analogue of T1562.001 Impair Defenses: Disable or Modify Tools. No endpoint agent was modified.

Show the fix. Click **Attacker leaves**. Confirm **Live Overview** is green.

## 5:30 THREAT-04 — Threats and Escalation

Click **THREAT-04 Silent setting**.

Say: The accepted feed moves to 30 mg/s and the operator desk publishes nothing. The threat check is the concealed setting. The evasion is the silent audit channel, an analogue of T1562.006 and of T0872 Indicator Removal on Host. Nothing was deleted from the database.

Official name, if asked: T1691.002 is Block Operational Technology Message: Reporting Message (classic T0804). It is not "unauthorized change," and it is not this silent-setting case. T1692.001 stays on the command in THREAT-01.

Show the fix. Click **Attacker leaves**.

## 7:00 Assurance and Logs

Tab: **Assurance and Audit** (`#assurance`). Open the print view or the Markdown report for the run you want. Evasion alerts and their fixes are in that report. The disclaimer says the fixes are not sent to the plant.

Tab: **Logs and Receipts** (`#logs`). Open one original receipt. Say the ages and values come from saved events.

## If the site was asleep

The first response after a long idle is the host waking up, about a minute. Reload once. The database on the free host is empty after sleep or a redeploy, so the plant builds a new baseline by itself. Do not describe that empty minute as a failed check.
