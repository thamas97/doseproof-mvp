# Implementation responsibility

Thabani owns the evidence dashboard served by the read-only API service. Fetch actual saved data. Include empty, stale, PENDING and UNVERIFIED states. Do not embed fake PASS values or treatment command buttons.

`index.html`, `app.js` and `style.css` now query only the local evidence API.
The page shows saved A/B/plant observations, source freshness, saved checks,
original receipts and validation errors. It polls every two seconds with bounded
requests, safely inserts source strings as text and labels each check separately
from current source freshness. A change selector filters the event trail.
Sensor rows keep a null change id. The page links to the operator desk and has
no treatment command of its own.
