# Faculty evidence index

The final audit runs used an isolated loopback stack. Historical browser captures and earlier evidence are preserved separately from files prefixed phase3. The data contains pseudonymous demonstration identities, no operator tokens, and no customer credentials.

| Evidence | What it proves |
|---|---|
| [Storefront](desktop/storefront.jpg) and [operator audit](desktop/operator.jpg) | Browser captures of the storefront and authenticated operator evidence in the earlier walkthrough. |
| [Mobile deals](mobile/mobile-deals.jpg) | Earlier 390-pixel browser capture. The final browser check separately confirmed viewport width and content width were both 390 pixels. |
| [NORMAL](policy-states/normal.jpg), [MONITORED](policy-states/monitored.jpg), [THROTTLED](policy-states/throttled.jpg), [BLOCKED](policy-states/blocked.jpg) | Actual browser outcomes, including the 429 distinction. The recorded worker walkthrough includes entry scores 28.9, 53.7 and 75.0. |
| [Recovery capture](policy-states/recovery.jpg) | A browser observation during recovery. The complete recovery sequence is in the final acceptance trace. |
| [Final HTTP acceptance](http/phase3-acceptance.txt) | Shared bucket and enforcement at both replicas. Blocked probes left the backend at 318 → 318 while an unrelated client received HTTP 200. Recovery was observed on both replicas. |
| [Final blocked audit](http/phase3-blocked-audit.json) | Authenticated audit export of recent blocked requests. Shows gateway status, upstream status 0 and absent receipts. The backend total in this later snapshot may be higher because other requests ran after the controlled measurement. |
| [Final gateway logs](logs/phase3-gateway-decisions.txt) and [final worker logs](logs/phase3-worker-decisions.txt) | Policy decisions at the gateway and worker transition scores and reasons. |
| [Final outage](http/phase3-redis-outage.txt) | Each isolated gateway returned HTTP 503 when Redis was paused, then the temporary test stack was removed. |
| [Default suite](tests/phase3-pytest.txt), [real-Redis suite](tests/phase3-real-redis.txt), [HTTP smoke](tests/phase3-smoke.txt), [Compose status](tests/phase3-compose.txt) | Terminal evidence for the final tests, including accepted operator credentials without exposing them, denial for missing/invalid credentials, and service status. A blank Compose health field means no service health check was reported. |
| [Architecture Mermaid](diagrams/architecture.mmd) and [request sequence Mermaid](diagrams/request-sequence.mmd) | Editable diagram sources reproduced in the architecture document. |
| [Earlier HTTP](http/http-evidence.txt), [earlier JSON](http/blocked-audit.json), [earlier outage](http/redis-outage.txt), [earlier gateway logs](logs/gateway-decisions.txt), [earlier worker logs](logs/worker-decisions.txt), [earlier browser transition logs](logs/browser-worker-decisions.txt) | Prior upgrade run and provenance of historical screenshots. Its separate counter measurement was 433 → 433. Do not merge counts from different runs. |
