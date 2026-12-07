# Architecture and request flow

```mermaid
flowchart LR
  J[Judge browser] -->|8082 storefront and store API| N[Nginx]
  O[Operator browser] -->|8083 dashboard and admin API| N
  N --> A[Gateway A]
  N --> B[Gateway B]
  A -->|admitted API request| P[Private FastAPI backend]
  B -->|admitted API request| P
  A <-->|atomic bucket and telemetry| R[(Shared Redis)]
  B <-->|atomic bucket and telemetry| R
  P -->|simulated order history| R
  R -->|consumer group| W[Behaviour worker]
  W -->|scores and policy| R
```

```mermaid
sequenceDiagram
  participant C as Judge browser
  participant N as Nginx
  participant G as Selected gateway
  participant R as Shared Redis
  participant B as Backend
  participant W as Worker
  C->>N: GET /demo/shop and local assets
  N->>G: Serve HTML and assets
  G-->>C: Static responses
  C->>N: GET /api/store/catalog with tab identity
  N->>G: Protected API route
  G->>R: Lua reads policy and checks/refills bucket atomically
  alt Blocked
    G-->>C: HTTP 429 blocked, no debit
  else Bucket exhausted
    G-->>C: HTTP 429 limited, no debit, Retry-After
  else Allowed
    G->>B: Forward admitted request
    B-->>G: Application response and backend receipt
    G-->>C: Response with policy, token and gateway headers
  end
  G-->>R: Publish request telemetry asynchronously
  R-->>W: Deliver stream entries
  W->>R: Persist evaluation, effective policy and transition evidence
  W->>R: Acknowledge processed entries
```

The chosen gateway may change on the next request. Both compute the same identity, look up `bucket:<client>` and consult `policy:enforced` inside the debit operation. Redis uses `telemetry:events` for worker inputs, `policy:<client>` for the latest score and baseline, and `policy:events` and `risk:log` for bounded histories. Order history uses a separate hashed session key. See [source key constants](../app/common/keys.py) and [worker persistence](../app/worker/consumer.py).

The storefront's `GET /api/store/limits/snapshot` only reads the effective policy, bucket and a bounded telemetry window. The operator shell at `/dashboard` fetches `/admin/overview`, `/admin/clients`, `/admin/events`, `/admin/audit` and `/admin/configuration` with `X-Admin-Token`. Per-request proof combines the observed gateway header, outcome, debit and backend receipt. During a controlled block test the backend counter stays flat while both replicas return 429. Under ordinary concurrent use other clients can legitimately advance that global counter, so filter by client and inspect per-request receipts and upstream status.

[Component inputs, outputs and algorithms](COMPLETE_PROJECT_EXPLANATION.md) · [Nginx](../deploy/nginx.conf) · [Compose](../docker-compose.multi.yml)
