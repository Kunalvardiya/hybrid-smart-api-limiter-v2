# Adaptive API Shield architecture

Daymark Supply sends ordinary storefront traffic through an adaptive API gateway. The synchronous path applies the current policy and token budget. An independent worker learns from recent traffic and publishes policy for later requests.

~~~mermaid
flowchart LR
    J[Judge browser 8082] --> N[Nginx]
    O[Operator browser 8083] --> N
    N --> A[FastAPI gateway A]
    N --> B[FastAPI gateway B]
    A <--> R[(Redis 7)]
    B <--> R
    A --> P[Protected FastAPI backend]
    B --> P
    R <--> W[Behaviour worker]
~~~

| Component | Responsibility |
|---|---|
| Browser | Sends same-origin requests with a tab-local client key. Displays HTTP status, outcome, tokens, replica and receipt. |
| Nginx | Publishes separate loopback listeners and routes to one gateway. Judge routes allow the storefront and fixture GETs. Operator routes serve the dashboard and admin API. Nginx replaces the forwarded client address. |
| Gateway replicas | Derive identity, apply the shared limiter, forward allowed requests and enqueue telemetry. |
| Redis | Holds token balances, policy, telemetry, history and short-lived health data. |
| Worker | Consumes telemetry, closes windows, scores behaviour and writes policy. |
| Backend | Returns fictional product, profile and order data. Each protected request increments a process-local counter and receives its ordinal as a receipt. |
| Dashboard | Uses an operator token to read Redis evidence and backend health. Shows enforced policy separately from the last evaluated policy. |

## Request sequence

~~~mermaid
sequenceDiagram
    participant B as Browser
    participant N as Nginx
    participant G as Gateway A or B
    participant R as Redis
    participant P as Protected backend
    participant W as Worker
    B->>N: Protected storefront GET
    N->>G: Forward request to selected replica
    G->>R: Atomically read policy and evaluate bucket with Lua
    alt BLOCKED policy
        R-->>G: Block, bucket unchanged
        G-->>B: 429, blocked, upstream status 0
    else Bucket exhausted
        R-->>G: Limit with retry delay
        G-->>B: 429, limited, upstream status 0
    else Allowed
        R-->>G: Debit and return effective limits
        G->>P: Forward request
        P-->>G: HTTP response and backend receipt
        G-->>B: Response with decision headers
    end
    G-->>R: Publish queued telemetry
    R-->>W: Deliver stream entries
    W->>R: Persist score and policy before acknowledgement
~~~

**Identity.** A recognized key yields a key label using the first 16 hex characters of SHA-256. With no allowlist, arbitrary keys are accepted as demo labels. Otherwise an unknown or absent key uses the ASGI client IP. The private proxy sanitizes forwarding headers. The directly published legacy gateway disables their use.

**Token bucket.** The script reads the effective policy and bucket in one operation. Given balance b, capacity c, refill r, and elapsed seconds Δt, it computes min(c, b + r × Δt). An allowed request spends one token. Redis supplies the clock. The stored refill time remains monotonic even if the clock steps backward. Idle buckets expire. Both replicas address the same Redis state for the same identity.

**Backend proof.** BLOCKED exits before touching the bucket or forwarding. The gateway labels that HTTP 429 as blocked with upstream status 0. A backend receipt originates only at the backend. Compare its process counter before and after an isolated blocked batch and correlate the result with headers and gateway telemetry. The counter resets on restart.

## Redis data structures

| Key | Purpose |
|---|---|
| bucket:<identity> | Hash of balance and refill timestamp. Expires when idle. |
| telemetry:events | Capped request stream with tick and loss-gap events. |
| policy:<identity> | Latest evaluated score, features, baseline, state and reason. |
| policy:enforced | Hash with non-NORMAL state, multiplier and update time. |
| policy:events | Capped state transition stream. |
| risk:log | Capped score history for active clients. |
| worker:heartbeat and gateway:health:<id> | Short-lived service observations. |

## Independent scoring

The worker reads through a Redis Streams consumer group. It evaluates a rolling ten-second span of closed one-second windows with a default two-second grace period. Known gaps make affected spans incomplete. Ticks advance quiet periods. The worker commits its outbox before acknowledging a batch, and rejects writes for equal or older evaluation windows.

The EWMA update is new baseline = 0.98 × old baseline + 0.02 × observed rate. The baseline learns from eligible active observations below risk 20. Deviation usually requires 30 eligible evaluations. Risk is 25 × (D + B + F + C), with features bounded from 0 to 1. D measures rate deviation, B burst intensity, F upstream 4xx share, and C endpoint concentration. See [scoring formulas](SCORING.md).

| State | Entry score | Default enforcement | One-level exit |
|---|---:|---|---|
| NORMAL | Initial score below 25 | 20 tokens, 10 tokens/s | — |
| MONITORED | 25 | Full bucket | Score below 20 after at least 10 s |
| THROTTLED | 50 | 5 tokens, 2.5 tokens/s | Score below 45 after at least 30 s |
| BLOCKED | 75 | 429 before bucket or backend | Score below 70 after at least 60 s |

Escalation can skip levels. Recovery moves down one level at a time and requires a fully scored observation. The configured BLOCKED Retry-After is a hint. Actual recovery depends on observations and dwell.

## Failures and scope

During a Redis outage a recent known BLOCKED policy may still be enforced from local fallback. Otherwise the two-gateway default returns 503. The legacy direct stack can fail open. During a worker outage, Redis still enforces token limits and fresh policies until their freshness limit expires. Upstream transport errors return 502. Telemetry is best effort and Redis, worker, proxy and backend are shared instances.

[Gateway](../app/gateway/main.py) · [Lua](../app/gateway/token_bucket.py) · [Worker](../app/worker/consumer.py) · [Policy](../app/policy/machine.py) · [Backend](../app/backend/main.py) · [Nginx](../deploy/nginx.conf) · [Compose topology](../docker-compose.multi.yml)
