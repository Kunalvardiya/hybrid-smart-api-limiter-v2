# Technical deep dive

## Why a token bucket?

The bucket permits short bursts while bounding the sustained rate. At defaults, a full bucket can immediately admit 20 unit-cost requests. An empty bucket earns 10 tokens per second. Fixed windows may allow two adjacent full-window bursts at a boundary. A sliding log stores individual request timestamps. This bucket stores only balance and refill time per identity. [Implementation](../app/gateway/token_bucket.py)

## Why Redis and Lua?

Independent gateways need a shared budget. Separate reads and writes can lead two replicas to see the same final token. The Lua operation serializes policy lookup, refill, debit and persistence. Redis supplies the clock. The audit changed the script to retain the previous refill timestamp during a backward clock step, preventing the same elapsed interval from being credited twice when the clock recovers. [Lua limiter](../app/gateway/token_bucket.py) · [Regression test](../tests/test_token_bucket.py)

## Why Streams and a separate worker?

Policy evaluation needs history, while the request path needs a quick decision. The publisher writes batches of small events to Redis Streams. The worker group tracks reads and acknowledgements. The worker acknowledges after its policy outbox flushes and uses window timestamps to reject stale or duplicate decisions. Unpublished or evicted telemetry can still be lost. Committed policies survive a worker restart when Redis stays up, while in-memory windows rebuild. [Publisher](../app/gateway/telemetry.py) · [Consumer](../app/worker/consumer.py)

## Why EWMA?

A baseline needs to evolve without chasing each spike. With α = 0.02, an eligible observation of 4 req/s updates a baseline of 2 to 2.04 req/s. Risky or incomplete spans do not teach the baseline. The worker combines deviation, burst, upstream failure share and endpoint concentration with equal weights. Unavailable features contribute zero and are flagged. This is an explainable heuristic with demonstration thresholds. It lacks calibration against a labeled production dataset. [Feature formulas](../app/worker/features.py) · [Learning guards](../app/worker/engine.py)

## Why two gateways, Nginx and Redis policy?

Two replicas let the demo prove a client cannot refresh the same identity’s budget by changing replicas. Nginx routes on separate judge and operator loopback listeners and normalizes the forwarded address. Redis holds the authoritative policy in the same data plane as tokens, so the replicas can act on the same policy in their atomic call. They still share dependencies. [Compose](../docker-compose.multi.yml) · [Proxy](../deploy/nginx.conf)

## How does client isolation work?

Both the limiter and the worker index records by the derived identity. A separate identity has an independent token balance, score and policy. Shared capacity can still affect both clients. With an empty allowlist, arbitrary keys are demo labels, and a caller can choose a different label. Production would need identity binding and a trusted edge. A source-IP fallback also aggregates users behind a NAT. [Gateway identity](../app/gateway/main.py)

## How are the two 429s distinguished?

Token exhaustion produces outcome limited and effective bucket headers. It can occur in NORMAL, MONITORED, or THROTTLED. A policy block produces outcome blocked and state BLOCKED. Lua returns before touching the bucket, and the gateway returns before forwarding. A THROTTLED client can receive 200 when its reduced bucket has a token. [Decision branches](../app/gateway/main.py) · [State machine](../app/policy/machine.py)

## How is backend isolation proved?

The backend middleware counts requests entering its protected API and returns a receipt. A blocked probe has upstream status 0 and no receipt. A controlled before/after backend count provides an independent check. Check the outcome too, as an upstream transport failure also lacks a successful receipt. A process restart resets the counter, and unrelated traffic would increase it during the check. [Backend counter](../app/backend/main.py) · [Audit endpoint](../app/admin/api.py) · [Acceptance checker](../tools/verify_shield.py)

## What if a component fails?

When Redis cannot be reached, a still-fresh cached block can return 429. Other requests get 503 in the default multi-gateway mode. The configurable legacy mode can let them pass and signal bypass. If only the worker is down, the bucket keeps operating and fresh policy remains until expiration. An upstream transport error gives 502. The rehearsal is loopback-only. Production hardening would include authenticating principals and protecting the shared control and data planes. [Policy fallback](../app/gateway/policy_cache.py) · [Settings](../app/config.py)
