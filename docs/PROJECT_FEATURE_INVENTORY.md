# Project feature inventory

## A. Implemented and verified

| Feature | Source | Verification |
|---|---|---|
| Fixture catalogue/search, product detail, profiles and distinct local photos | [Backend catalogue](../app/backend/catalog.py), [storefront](../app/demo/static/store.js) | [test_demo](../tests/test_demo.py); previous desktop and 390 × 844 checkout browser checks recorded in [runbook](CHECKOUT_AND_MONITORING.md). |
| Quantity controls, fictional delivery form, UPI/card success and decline, COD, confirmation and history | [Backend checkout](../app/backend/checkout.py), [storefront](../app/demo/static/store.js) | [test_demo](../tests/test_demo.py) covers approval, decline, COD, ownership, retry and input handling. Previous mobile run verified quantity, decline, approval and matching history ID. |
| Deterministic limit, refill and atomic two-gateway debit | [Lua](../app/gateway/token_bucket.py), [gateway](../app/gateway/main.py) | [token tests](../tests/test_token_bucket.py), [gateway tests](../tests/test_gateway_limiter.py), [shared enforcement tests](../tests/test_shared_enforcement.py). Isolated Compose admitted 20 of 40 concurrent requests across both gateways. Live audit smoke in this audit measured 20 → 15 → 20. |
| Telemetry, EWMA, policy and recovery | [Gateway publisher](../app/gateway/telemetry.py), [worker](../app/worker/consumer.py), [machine](../app/policy/machine.py) | [consumer tests](../tests/test_worker_consumer.py), [scoring tests](../tests/test_scoring_unit.py), [engine tests](../tests/test_engine.py), [machine tests](../tests/test_policy_machine.py), [flow tests](../tests/test_integration_flow.py). Prior [real Compose acceptance trace](../evidence/http/checkout-policy-verification.txt) proves all states, per-identity isolation, unchanged backend counter during controlled block, and recovery. |
| Operator dashboard/auth and judge route separation | [Admin API](../app/admin/api.py), [proxy](../deploy/nginx.conf) | [admin tests](../tests/test_admin.py) and fresh local smoke on 8082/8083. The dashboard slash redirect, admin 401 without token, judge-side admin 404, both gateway health entries and five matching audit debits were verified. |
| Live read-only limiter snapshot | [Gateway snapshot](../app/gateway/main.py), [storefront renderer](../app/demo/static/store.js) | [test_demo](../tests/test_demo.py) and fresh live snapshot/debit/refill comparison. |
| Redis outage behaviour | [gateway](../app/gateway/main.py), [Compose override](../docker-compose.multi.yml) | [limiter tests](../tests/test_gateway_limiter.py); historical [outage trace](../evidence/http/phase3-redis-outage.txt). No outage was induced during this audit. |

## B. Implemented, verification still bounded

| Feature | Evidence boundary |
|---|---|
| Browser adaptive walkthrough and recovery controls | Code and saved [browser worker trace](../evidence/logs/browser-worker-decisions.txt) are present. Fresh smoke and tests did not exercise every timed UI transition or Safari on a physical judge phone. The previous two-gateway CLI exercise proves enforcement independently. |
| Legacy load scenarios | [Locust definitions](../load/definitions.py), [scenario runners](../load/scenarios) and [observer](../load/observe.py) remain present. Unit/flow suite ran. The full historical Locust matrix was not rerun here. |
| Stream outage, restart and trimming | [Worker](../app/worker/consumer.py) persists before ACK, and [tests](../tests/test_worker_consumer.py) cover recovery paths. Multi-worker failover, peak-rate buffer loss and production tuning were not benchmarked. |

## C. Partially implemented

| Feature | Present scope and remaining work |
|---|---|
| Judge request controls | [Security Center](../app/demo/static/index.html) provides single request, fixed burst, walkthrough, stop, live telemetry and history. No adjustable burst size or guaranteed demonstration timing. |
| Client isolation | [Gateway](../app/gateway/main.py) scopes by hash of a client label in development or recognised keys when configured, with IP fallback. Demonstration isolation is verified; authenticated external judge sessions and aggregate budgets are still needed for unrestricted use. |
| Order retention | [Checkout](../app/backend/checkout.py) has server pricing and per-session atomic deduplication, but Redis checkout data has no production durability or account authentication. |

## D. Missing

- Bring-your-own-device ingress, a certificate and an external-device acceptance run. The verified [Compose overlay](../docker-compose.multi.yml) publishes only host loopback listeners.
- Public deployment, authenticated judge enrolment, real payment or fulfilment, and high availability across hosts. Current checkout deliberately simulates payment.
- A tested global capacity target, a multi-worker coordination design and production data retention controls.

## E. Known limits and discrepancies

- Older single-gateway instructions target port 8000 and base Compose defaults to fail-open. The verified demo uses the two-gateway overlay on 8082/8083, and the overlay defaults to fail-closed.
- The older telemetry narrative describes feature derivation as a later milestone. It is currently implemented in the worker. Older 207-test totals are historical.
- A recovery indicator reports a transition path through existing states. It is not a fifth enforced state. MONITORED normally keeps the full bucket, and THROTTLED admits work if a token is available.
- The checkout documentation's loopback success cannot be generalized to raw LAN HTTP because checkout needs secure-context UUID generation.
- Redis and the worker are singletons. Worker freshness can expire, bounded telemetry can lag or report gaps, and audit receipts reset with the backend process. HTTP status and gateway outcome are separate dimensions.

## Fresh verification

`.venv/bin/python -m pytest -q` passed **228 tests** with the Starlette/httpx warning. The running Docker inventory showed both healthy gateways, the backend, worker, proxy with two loopback ports, and healthy Redis with no host binding. Live HTTP checks showed five debits matched five authenticated audit rows and available tokens went from 20 to 15, then back to 20 at 10/s. Multi-device HTTPS and cloud access were evaluated as designs only. Historical traces are explicitly identified above.
