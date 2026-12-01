# Five to seven minute talk track

Audience: Professor Leonid. Place: https://doseproof-mvp.onrender.com. Sign in on the operator desk as `tranos` / `demo-operator`. The evidence page has no dosing buttons.

If the site has been idle, the first open can take about a minute. Say that out loud. It is the free host waking up, not a hidden result.

## 0:00 What this is

On the evidence desk, read the banner. DoseProof watches copies from a simulated plant. It cannot send a command to equipment, real or simulated, from this page. The numbers are saved records. A missing check says Not seen. It is not shown as a pass.

## 0:45 Four threats, one click

Open the operator desk. Click **Run four threats**. Go back to the evidence desk and leave the run on the newest one.

Within a few seconds the four threat tiles should read FAIL:

1. THREAT-01, unauthorized command. Tranos sent 20 mg/s with a null approval. The detection rule is `unauthorized-command-v1`. The older `lab-unapproved-change-v1` check can still PASS, because that PASS only means the unapproved label was kept. Open the FAIL row and read Immediate fix. The steps are advice. The page does not apply them.
2. THREAT-02, delivery cut in half. Accepted feed and actual delivery disagree. Rule `delivery-discrepancy-v1`. A stopped pump is the same kind of disagreement and is also covered by `stopped-pump-delivery-v1` when an acknowledgement exists.
3. THREAT-03, Sensor A reports 5.00 mg/L. Rule `sensor-model-consistency-v1`. Sensor B is still sampling the model. If A is silenced instead, `missing-sensor-a-v1` becomes UNVERIFIED after 10 steps, which means the view is unreliable, not that a false number was proved.
4. THREAT-04, accepted feed moves to 30 mg/s with no command. Rule `concealed-setting-v1`.

Expand one finding. Point at the ATT&CK badge, the receipt link, severity, and confidence. Confidence is not the same field as urgency.

## 4:00 The control case

Click **Approved control case**. The desk records Emmanuel requesting 20 mg/s, Thabani approving that same request, and Tranos executing it, on a new run. Select that new run. The control tile stays PENDING until step 8, then PASS. Rule `approved-change-response-v1`. Say that PASS means those copied records agree with the delayed model. It does not certify water.

## 6:00 What is not claimed

Open the incident report print view from the evidence desk. It repeats the findings and the fixes, and it says the fixes are not sent to the plant.

The coverage notes mention the observer refusing network writes (T0848) and the passive API (T0880). Those are design boundaries. This talk does not rerun the Modbus write test.

Out of scope, and said as out of scope: public-facing exploit (T0819), firmware (T0857 now T1693.001, T0839 now T1693.002), and network sniffing (T0842).

## If a tile does not move

Say which run is selected. Reset is a new run, and the previous run's FAILs stay in the dropdown. Do not refresh your way into calling a Not seen tile a pass.
