# Implementation responsibility

Thabani owns the evidence dashboard served by the read-only API service. Fetch actual saved data. Include empty, stale, PENDING and UNVERIFIED states. Do not embed fake PASS values or treatment command buttons.

`index.html`, `app.js` and `style.css` now query only the local evidence API.
The page is a dark evidence board. It polls every two seconds and inserts source
strings as text. Tiles, charts, the dosing train, alerts, and the outcome donut
use saved API values only. A missing sample is left out rather than drawn as zero.
There is no comparison with a previous day, because none is stored. A change
selector filters the event trail and the check counts. Sensor and plant charts
stay run-wide because those records keep a null change id. The page links to the
operator desk and has no treatment command of its own.
