# Complete project explanation

You built an adaptive API gateway and a fictional storefront to demonstrate it. The gateway makes a deterministic decision on every protected request. A separate worker learns a per-client traffic baseline and updates the restrictions applied to future requests. The judge sees real HTTP outcomes and the operator can independently trace those outcomes to the gateways and backend.

## Responsibilities and data

| Component and source | Inputs, outputs and purpose |
|---|---|
| [Daymark storefront](../app/demo/static/store.js), [HTML](../app/demo/static/index.html), [CSS](../app/demo/static/store.css), [asset routes](../app/demo/routes.py) | Browser navigation serves local HTML, JS and photos. JS sends relative same-origin API calls and a tab-scoped identity, renders returned data, and keeps a 30-entry HTTP history. Checkout carries a separate tab-scoped session key. |
| [Nginx](../deploy/nginx.conf) and [multi-gateway Compose](../docker-compose.multi.yml) | Judge and operator have separate listeners. The judge listener routes the storefront, store GETs and exact checkout POST to two private gateways. The operator listener serves the dashboard, admin API and health check. The proxy replaces forwarded address headers and avoids retrying a request that may have spent a token. |
| [FastAPI gateway](../app/gateway/main.py), [limiter Lua](../app/gateway/token_bucket.py), [Redis client](../app/common/redis_client.py) | Derives one identity for enforcement and telemetry. Reads the current policy and checks and debits the Redis bucket in one Lua call. On admission, forwards the API request to the private backend. Emits HTTP metadata and a telemetry event. |
| [Checkout](../app/backend/checkout.py), [catalogue](../app/backend/catalog.py), [backend](../app/backend/main.py) | Reads fictional catalogue and profile fixtures. Validates the checkout session, delivery fields and basket, computes prices, simulates payment, and stores accepted orders atomically by attempt ID in Redis. The backend stamps a process-local receipt only on requests it receives. |
| [Telemetry publisher](../app/gateway/telemetry.py), [keys](../app/common/keys.py), [health](../app/gateway/health.py) | Queues request outcomes, clock ticks and data gaps and batches them to a Redis Stream. A separate health signal lets the operator observe both replicas; telemetry is bounded and asynchronous. |
| [Worker](../app/worker/consumer.py), [entry point](../app/worker/__main__.py), [scoring engine](../app/worker/engine.py) | Reads a consumer group, computes features in event-time windows, applies policy, persists its outbox and then acknowledges entries. It restores persisted state and per-client baselines after restart. |
| [Policy engine](../app/policy/engine.py), [state machine](../app/policy/machine.py), [storage](../app/policy/store.py), [gateway cache](../app/gateway/policy_cache.py) | Converts scores to policy and writes the enforcement record and decision evidence. The worker Lua script rejects older or repeated evaluation windows. Normal enforcement reads Redis directly. The gateway's cached block is an outage fallback. |
| [Operator API](../app/admin/api.py) and [dashboard](../app/admin/static/dashboard.html) | Uses token-authenticated same-origin GETs to display enforcement, evaluations, health, transitions and bounded audit data. It also reads the backend's internal request counter for proof. |

## Algorithms and worked examples

**Token bucket.** Defaults are capacity 20, refill 10 tokens/s, and debit 1 per admitted request. If the previous balance was 15 and 0.2 seconds elapsed, Redis computes `min(20, 15 + 0.2 × 10) = 17`. Admission leaves 16. At balance 0, one token needs 100 ms at 10/s. The HTTP Retry-After is rounded up in seconds, with a minimum of 1 for an empty bucket. Redis uses its own clock, retains fractional tokens, returns a whole-token balance, and expires idle bucket keys. One Lua operation reads policy, reads/refills the bucket and conditionally debits it so two gateways cannot spend the same token. Read-only peek follows the same calculation without writing.

**Telemetry.** Request attempts, including gateway 429s, measure demand. Only upstream responses contribute to upstream failure rate. A blocked request returns locally with no debit and no backend receipt. A backend 402 for simulated payment failure can still spend a token because it reached the backend. A 429 shows either `limited` or `blocked` in `X-RateLimit-Outcome`.

**Scoring.** [Feature functions](../app/worker/features.py), [defaults](../app/worker/params.py) and [weights](../app/worker/scoring.py) implement one-second windows with a 10-second span and a two-second closing grace. During a new client's ramp-in, rate uses the age observed so far. Scores overlapping reported gaps or missing initial observation are incomplete. Values below are clipped to 0–1.

| Feature | Calculation | Example |
|---|---|---|
| D, deviation | `(rate − baseline) / (2 × max(baseline, 1))` | Rate 4 and baseline 2 gives 0.5 |
| B, burst | `(peak − 10) / 10` at the default reference | Peak 15/s gives 0.5 |
| F, upstream failures | `upstream 4xx / upstream responses`, at least 5 responses | 2 of 8 gives 0.25 |
| C, concentration | `(top route share − 0.5) / 0.5`, at least 10 attempts | Share 75% gives 0.5 |

Risk = `25 × (D + B + F + C)`. The example above gives 43.75, enough for MONITORED on escalation. If D, B and C all reach 1 with F at 0, the score is 75. Unavailable features add zero and are flagged. A short burst may exhaust tokens with a risk score below blocking. A warm-up score can escalate; the state machine requires a scored window to recover.

**EWMA.** Baseline updates only on active, complete, full-span evaluations whose score is below 20. It takes 30 learned evaluations before deviation is trusted for active traffic. The first eligible sample seeds the baseline. After that, `new = 0.02 × sample + 0.98 × old`. With a prior 2.0 and sample 3.0, the baseline becomes 2.02. This smooths normal changes and prevents high-risk periods from teaching the baseline.

| State | Escalate at | Recovery condition | Effective bucket |
|---|---:|---|---|
| NORMAL | Initial state | — | 20, 10/s |
| MONITORED | ≥25 | Score below 20, dwell ≥10s | 20, 10/s |
| THROTTLED | ≥50 | Score below 45, dwell ≥30s | 5, 2.5/s |
| BLOCKED | ≥75 | Score below 70, dwell ≥60s | No admission, HTTP 429 |

Escalation may skip levels. Recovery moves one stage at a time and restarts the dwell timer at each step. The minimum dwell sum after entering BLOCKED is 100 seconds, with scoring and observation timing potentially adding delay. The default blocked Retry-After value of 60 seconds is a retry hint, and recovery can take longer. Gateway ticks let the worker evaluate silence. Recovery is a path through existing states. The default 120-second policy freshness limit means stale policy can fall back to the normal bucket if the worker stops refreshing it while Redis remains reachable.

## Audit scope

The review compared application code, deployment files, test/harness entry points, runbooks and saved evidence. The present two-gateway routing and current checks are in the [feature inventory](PROJECT_FEATURE_INVENTORY.md). The older single-gateway instructions and older test totals describe earlier configurations. The present dashboard distinguishes last evaluated policy from current enforcement. Judge multi-device and cloud access are planning items in [deployment options](DEPLOYMENT_OPTIONS.md).
