# Local Adaptive API Shield demo

## Run on the Mac

Start Docker Desktop and run from the repository root. The ports below leave
Jenkins on 8080 and the original gateway on 8000 available. Generate credentials only for
a fresh stack. For an existing stack, reuse its current environment and Redis password. Keep the default scoring and bucket settings and leave
`ALLOWED_API_KEYS` empty for the isolated loopback acceptance run.

```zsh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt

export REDIS_PASSWORD="$(openssl rand -hex 32)"
export ADMIN_TOKEN="$(openssl rand -hex 32)"
export GATEWAY_PORT=8082 OPERATOR_PORT=8083

docker compose -p adaptive-shield -f docker-compose.yml -f docker-compose.multi.yml up --build -d --wait
docker compose -p adaptive-shield -f docker-compose.yml -f docker-compose.multi.yml ps
curl -fsS http://127.0.0.1:8083/healthz
```

Open [Daymark Supply](http://127.0.0.1:8082/demo) and the
[operator dashboard](http://127.0.0.1:8083/dashboard). Enter the token from the same shell
in the dashboard. To verify routing, select **Connection details** after checking the API
or look at the gateway column in request history. Paste the displayed client identity into the
dashboard filter to correlate that phone-sized browser session with the worker records.

Both Nginx listeners bind to host loopback. The judge listener serves the storefront and
GET requests to its fixture API. The operator listener serves the dashboard and admin routes.
Admin data still requires `X-Admin-Token`. Redis, the backend and both gateway containers
have no published ports in this topology.

## Verify all four states over real HTTP

```zsh
.venv/bin/python -m tools.verify_shield \
  --judge http://127.0.0.1:8082 --operator http://127.0.0.1:8083
```

Allow about three minutes. The script generates bounded fixture traffic, uses three fresh
identities and accepts only loopback URLs. It prints actual HTTP status, policy, bucket
capacity, outcome, gateway and count. It fails if it cannot observe both gateways, authenticate
to the operator API, verify one shared bucket, or follow the full state sequence.

| Stage | Evidence to look for |
|---|---|
| Concurrent shared bucket | 40 requests go to both gateways. With a fresh bucket, about 20 pass and the remainder get HTTP 429 with outcome `limited`. Some tokens can refill during the batch. |
| NORMAL | Mixed storefront reads establish an EWMA baseline on the primary identity. Both replicas return HTTP 200 with capacity 20. |
| MONITORED | A brief mixed burst raises risk. After the bucket has refilled both replicas return HTTP 200 with capacity 20 and policy MONITORED. |
| THROTTLED | Sustained mixed traffic raises deviation and burst scores. Both replicas report capacity 5 and reject excess demand. After the bucket is drained, the nominal refill is 2.5 tokens per second. |
| BLOCKED | Concentrated traffic adds endpoint concentration to deviation and burst. Both replicas return HTTP 429 with outcome `blocked`, even after the bucket had time to refill. The gateway skips both token changes and upstream forwarding. The other client still gets HTTP 200 on both replicas. |
| Recovery | The script stops suspicious traffic and follows worker transitions through the operator API. Both gateways return HTTP 200 with THROTTLED, then MONITORED, then NORMAL as policy recovers. |

Use **Send a quick burst** for a token-bucket example. **Run adaptive walkthrough** warms the current
browser identity, repeatedly checks one route at a modest pace to observe MONITORED,
increases mixed traffic to get a THROTTLED rejection, then concentrates traffic to observe a block. The browser keeps the returned HTTP evidence.
Use the CLI for recovery and both gateway replicas. Existing Locust scenarios still target the original single-gateway
Compose stack, whose legacy fixture routes are available on loopback.

To stop this topology:

```zsh
docker compose -p adaptive-shield -f docker-compose.yml -f docker-compose.multi.yml down
```

## Independent audit

| Finding grounded in code or runtime | Change or disposition |
|---|---|
| The original real Redis baseline returned 20 HTTP 200 and four HTTP 429 responses with policy NORMAL for a cold 24-request status burst. A subsequent probe returned THROTTLED. The worker needs a warm baseline for D, and successful concentrated traffic contributes at most B + C = 50 when D is unavailable. Gateway 429 responses do not increase F. | Retained the thresholds and weights. The staged acceptance test warms D, then raises B followed by sustained D/B and C. Storefront slug routes now normalize identifiers consistently for concentration. |
| The old gateway actually enforced all restricted states, but each instance would have read its own periodically refreshed policy copy. The old policy diagrams described this correctly for a single replica and implied eventual visibility of updates. | Policy lookup, freshness check and token spend now share one Lua command. New requests on either replica see the same committed policy. A recent local snapshot is consulted only if Redis fails. |
| The original worker acknowledged entries before publishing decisions. Latest policy data, enforcement and history were separate commands. Later decisions could be overwritten by an older batch, and the scoring engine gave the worker only the last evaluation from a batch. | Flush decisions before acknowledging, use a conditional Redis script per evaluated window, and apply intermediate evaluations in order. Replays cannot overwrite a committed window or duplicate its transition record. |
| Documentation described forwarded headers as ignored, but Uvicorn's trusted proxy handling can rewrite the ASGI client address before the app sees it. Default development keys are client labels. An empty allowlist is not authentication. | Disable forwarding headers on the direct gateway. The private two-gateway topology receives a single proxy-sanitized address. Identity, bucket, stream record and policy lookup share one client label. The judge UI exposes that label for operator correlation. |
| The old dashboard used the selected gateway's process counters and had no replica or backend health. It combined bypassed requests with allowed counts and did not let judges correlate the storefront identity. | Added per-replica health and traffic outcomes, a whole-window rate, and exact client filtering. Gateway outcome headers let the storefront separate policy blocks, token exhaustion and upstream errors. |
| Publisher loss bounds could carry an old time window into a later loss report when another request was dropped during a Redis write. | Move the in-flight gap to a snapshot before the write. Preserve newly accumulated loss separately and restore the earlier bounds on write failure. |
| Older reports are from a different checkout and topology. Some test paths use an in-memory Redis implementation, simulated time, or direct seeded policy records. | Run the independent suite, an integration subset against a real scratch Redis DB, and a separate default-threshold acceptance run against Compose containers. |

## Scope and remaining limits

- Redis and the worker are single instances. In-memory rolling windows still need to rebuild
  after a worker restart. Redis persistence and multi-worker coordination are outside this demo.
- The request publisher is in-memory and best effort. A process crash can lose unpublished events;
  stream trimming and very late telemetry can also lose evidence. Dashboard gaps and late counters
  are useful indicators and do not certify complete delivery.
- A stale worker policy expires at the configured freshness limit. The two-replica override
  defaults to fail-closed for a Redis outage. The original single-gateway Compose mode keeps its
  existing configurable fail-open default.
- Allowlist-free keys support an isolated local demonstration. Physical-phone LAN deployment,
  public authentication, TLS, throughput benchmarking, and replica failover timing are unverified.
- An exact client filter searches the latest score directly and looks for transitions in the newest
  1,000 policy events. Request totals cover the displayed capped telemetry window.

## Verification on December 5, 2026

- Original checkout at `8082a74` with the Phase 1 worktree changes: 216 tests passed.
- Updated suite: 221 tests passed. The real-Redis run
  passed 220 with one expected skip for the test that toggles a fake Redis server.
- Two independent gateway containers behind Nginx, serving real HTTP with Redis 7 and a
  separate worker: both gateways enforced NORMAL, MONITORED, THROTTLED, and BLOCKED.
  A shared 40-request burst produced 20 successful and 20 limited responses in one run.
  Under THROTTLED, a 24-request refill sample produced three successful and 21 limited responses
  with capacity 5. Both gateways returned blocked HTTP 429 after the refill period, and the
  unrelated identity still received HTTP 200 from each. The full recovery sequence returned
  HTTP 200 with capacity 5, then 20, then 20 on both gateways.
- Dashboard freshness check with a seeded expired record: the worker’s last state was BLOCKED,
  the currently enforced state was NORMAL, and the next protected request returned HTTP 200/NORMAL.
- Redis briefly paused in the isolated project: each gateway returned HTTP 503 with outcome
  `rejected`. Redis was restored before continuing.
- Existing Locust `normal` smoke test against the updated single-gateway Docker stack:
  120 requests, zero failures.
- Chromium at 360 CSS pixels: catalog search and clearing, product details, fictional profile
  selection, and live burst history worked. The judge history showed responses from both replicas.

## Faculty walkthrough

1. Open `http://127.0.0.1:8082/demo`, browse Shop or Deals, and open a product.
   The catalog, prices, filters, product details, and fictional account orders come from the
   protected API. The shopping bag is browser-session data and has no checkout.
2. Open **Security**, expand **Connection details**, and copy the client identity.
   Open the operator dashboard at `http://127.0.0.1:8083/dashboard`, authenticate,
   select a five-minute window, and filter on that identity.
3. Click **Run adaptive walkthrough**. Look for the actual gateway response at each stage.
   The browser sample can miss a short MONITORED interval. **Security events** records the
   transition from the worker, including the score, previous state and reason.
4. At THROTTLED the default bucket is 5 tokens with 2.5 tokens/s refill. A response with
   outcome `limited` ran out of tokens. Once BLOCKED, open any product in the same session.
   The policy 429 should show upstream status 0 and have no backend receipt.
5. On Security, click **Test another client** to get a separate identity's response, then
   **Watch recovery**. This sends one low-frequency probe at a time. Watch for BLOCKED →
   THROTTLED → MONITORED → NORMAL, then reopen the product and look for HTTP 200.
6. Use **Export browser history** for the browser evidence and **Audit logs → Export JSON**
   for the request records, worker transitions, latest evaluation, and authoritative Redis record.
   The backend counter is cumulative per backend process. Compare it across a controlled period
   with no unrelated traffic to prove blocked probes never entered the backend. The CLI checks
   this condition automatically.

Jenkins on 8080 and the original single gateway on 8000 use separate ports and projects.
The operator UI is read-only. Audit queries scan up to 5,000 recent stream rows and show or
export the newest 200 matches. The storefront retains 30 requests and up to 20 stage observations.
