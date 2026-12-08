# Viva preparation

For each answer, describe the mechanism first, then name the evidence that would let someone check it.

## A. Project fundamentals

**1. What problem does Adaptive API Shield address?**  
It limits API traffic per identity and adjusts enforcement when behaviour changes. Daymark makes the outcome measurable because the same protected routes provide successful responses, token-exhaustion responses, and policy-blocked responses.

**2. What makes the design hybrid?**  
A deterministic token bucket gives an immediate request decision. An asynchronous scoring pipeline changes the bucket or blocks an identity over time. The worker can lag without eliminating basic token enforcement.

**3. Where does the gateway sit?**  
Nginx routes to a gateway replica, then the gateway decides whether to contact FastAPI's protected backend. Internal service ports are not published in the demo topology.

**4. What does the college demo actually establish?**  
It demonstrates a bounded workload and observed HTTP outcomes on two replicas. Results show consistent shared enforcement and isolated blocked probes. A production throughput or accuracy claim would require a different experiment.

**5. Why use a fictional store? Follow-up: does the bag prove API enforcement?**  
A store enables recognizable browse, product, and profile requests. The bag lives in browser-session storage. Its operations cannot prove a protected HTTP request was forwarded. [Architecture](ARCHITECTURE.md)

## B. System architecture

**6. Trace one successful product request.**  
The browser sends a GET. Nginx chooses a replica. The gateway derives the identity and runs Redis Lua. After debiting a token it forwards to the backend, returns the backend receipt and decision headers, and adds telemetry to its local queue.

**7. Trace a policy-blocked product request.**  
Lua finds a fresh BLOCKED record before reading the bucket. The gateway returns 429 with outcome blocked and upstream status 0. It still records telemetry, which helps the worker observe sustained demand.

**8. Which path changes policy?**  
The worker receives stream entries, aggregates closed windows by identity, scores behaviour and runs the policy state machine. A persisted decision affects later gateway requests.

**9. What draws the network boundary?**  
Loopback publishes judge and operator Nginx listeners at 8082 and 8083. Redis, backend and replicas are on the Compose network. The older single-gateway stack on 8000 is separate.

**10. Why two listeners? Follow-up: is visiting the dashboard enough for access?**  
The judge port only routes approved storefront functionality. The operator port routes admin reads. The dashboard HTML is a login shell. Admin JSON additionally requires the configured token. [Topology](../docker-compose.multi.yml)

## C. FastAPI and gateways

**11. What does FastAPI do in the gateway?**  
It routes storefront and admin requests, provides the protected API proxy, and lets the gateway attach HTTP headers. Redis Lua, rather than Python process memory, owns shared token mutations.

**12. Why run the backend as a separate FastAPI service?**  
It lets the demo distinguish returning an upstream response from rejecting at the edge. The backend receipt comes from the service that actually handles the protected request.

**13. How do you tell the final HTTP status from upstream status?**  
The final status is the response sent to the browser. The gateway includes upstream status in X-Upstream-Status. Zero records that no upstream response was obtained, so use the outcome as well to distinguish a block from transport failure.

**14. What does the admin health view represent?**  
It reads Redis status, a worker heartbeat, and recent gateway/backend health observations. Short-lived values can become missing or stale instead of serving as permanent health guarantees.

**15. Are all storefront interactions protected?**  
The HTML, CSS, JavaScript and hero image are served without taking protected API tokens. Product, search and profile data use the protected API. A blocked user can still see the shell and the denial. [Gateway routes](../app/gateway/main.py)

## D. Token bucket algorithm

**16. What is stored in a bucket?**  
The Redis hash stores a balance and refill timestamp. The bucket is initialized full, replenishes lazily at request time, caps at capacity, and expires after inactivity.

**17. Why not use a fixed-window limiter?**  
Fixed windows can permit large bursts at the boundary of adjacent windows. The token bucket allows controlled bursts with a continuous refill rate and constant-size per-identity state.

**18. Compute a refill example.**  
With capacity 20, rate 10/s and balance 0, 0.35 seconds adds 3.5 tokens. A unit-cost accepted request leaves 2.5 internally. The remaining header displays the whole-token floor.

**19. What happens if two requests arrive together with one token?**  
Redis runs the Lua calls serially. The first call debits the token. The second observes the new balance and fails unless enough time has passed to earn another.

**20. What if Redis time goes backwards?**  
The final audit clamps the effective refill timestamp at the previous stored timestamp. It earns no refill while time is behind the watermark and avoids charging the same interval twice when the clock returns. [Lua script](../app/gateway/token_bucket.py)

## E. Redis and Lua

**21. Why Redis instead of process-local counters?**  
Local counters would offer an independent budget on each gateway. Redis lets both replicas use one record and one clock for the identity.

**22. Why Lua instead of independent GET and SET operations?**  
An interleaving between GET and SET could overspend. The script checks policy and mutates the bucket in one Redis operation, so no concurrent call can interleave.

**23. What does policy:enforced contain?**  
It is a hash from client identity to fresh non-NORMAL policy data. Values encode state, multiplier, and update time. The latest scored policy has a separate record used for explanation.

**24. Why expire buckets?**  
Inactive identities would otherwise accumulate budget records. After enough idle time, the equivalent useful balance is a full bucket again. Policy lifetime is independent of bucket expiration.

**25. What is the cost of a single authoritative Redis?**  
It simplifies consistent decisions but is a shared bottleneck and outage point. High availability and a distributed key layout would need separate design and failure testing. [Redis data model](ARCHITECTURE.md#redis-data-structures)

## F. Redis Streams and workers

**26. What kinds of stream entries exist?**  
Request events record demand and outcome. Ticks advance event time even when a client is idle. Gap events describe known publisher loss so the worker can avoid scoring affected spans as complete.

**27. Why use a consumer group?**  
It tracks deliveries and pending work for the worker. The worker can reread its pending entries after restarting. Acknowledgements occur after policy output has flushed.

**28. Does this guarantee exactly-once processing?**  
The publisher queue is in memory, stream history is capped, and the worker retains rolling windows in memory. Persisted writes use a window guard to prevent older or duplicate policy writes, but the full pipeline is best effort.

**29. What happens if the worker is delayed?**  
The bucket still enforces deterministic limits. Adaptive state changes reflect already committed evaluations. Late or missing telemetry can delay transitions or make a span incomplete.

**30. How does the worker prevent an older evaluation from rolling back policy?**  
The write script checks the client's latest committed evaluation window and rejects equal or older records. Policy and its evidence are applied together within the Redis script. [Worker](../app/worker/consumer.py)

## G. EWMA and risk scoring

**31. Explain the EWMA formula.**  
New baseline equals α times the new rate plus 1−α times the previous baseline. Here α is 0.02. An eligible rate of 4 shifts a baseline of 2 to 2.04, so individual spikes have limited effect.

**32. Which observations teach the baseline?**  
It learns on eligible active spans below risk 20. Risky periods and incomplete spans cannot immediately redefine normal behaviour. Thirty eligible evaluations by default are required before using a trusted deviation baseline.

**33. What are D, B, F and C?**  
D measures rate above an individual baseline. B captures the peak one-second burst. F measures upstream 4xx share. C measures concentration on the busiest normalized endpoint. Risk is 25 times their sum.

**34. Why does a gateway 429 not raise F?**  
F describes backend responses, and a gateway rejection had no upstream response. It still counts toward demand features, so blocking cannot erase attempted load or create its own upstream failure signal.

**35. Can a cold-start client reach BLOCKED?**  
A cold client lacks D. A successful single-route burst can make only B and C contribute, capping that pattern at 50. If sufficient upstream failures also make F reach 1, the three available features can meet 75. [Scoring](SCORING.md)

## H. Adaptive policy engine

**36. What are the entry thresholds?**  
MONITORED at 25, THROTTLED at 50, and BLOCKED at 75. Entry is inclusive and escalation can skip a level. NORMAL is the initial state when no higher entry threshold is met.

**37. What does each state enforce?**  
NORMAL and MONITORED keep the base budget. THROTTLED uses a multiplier of 0.25 by default, reducing capacity from 20 to 5 and refill from 10 to 2.5/s. BLOCKED skips bucket and backend and returns 429.

**38. Why have hysteresis?**  
Exit thresholds sit five points below entry. A client near 50 does not continuously oscillate between MONITORED and THROTTLED as the score varies slightly.

**39. How does recovery work?**  
The worker requires a scored window below the relevant exit threshold and sufficient dwell. BLOCKED requires below 70 and 60 s, THROTTLED below 45 and 30 s, MONITORED below 20 and 10 s. Each move drops one level.

**40. Is Retry-After a guaranteed release time?**  
For exhaustion it describes estimated token availability, with competing demand possible. The BLOCKED value is a configured hint. Recovery depends on score, dwell, and when evidence becomes available. [Policy machine](../app/policy/machine.py)

## I. Distributed systems and Nginx

**41. What does Nginx decide?**  
It selects an upstream replica and limits which paths are routed on each listener. It does not compute risk or maintain client tokens.

**42. How do replicas share enforcement?**  
Both derive the same identity from the same inputs and consult the same Redis hash and bucket. The stored adaptive state and balance follow the identity regardless of replica.

**43. What happens if a gateway replica crashes?**  
Shared policy and bucket data remain in Redis as long as Redis stays up. Requests that routed to the failed replica can experience errors. The running peer can enforce the same state. Exact failover latency or uninterrupted service was not certified.

**44. Why use Redis time for refill?**  
It avoids differing replica clocks creating inconsistent refill for the same identity. The telemetry event timestamp is separate. Event-time windowing still depends on clock alignment and grace tolerance.

**45. What happens if Redis goes down?**  
The two-gateway override defaults to fail-closed. A replica may return a still-known cached block first, otherwise requests get 503. The legacy configuration can fail open and mark bypass. [Proxy](../deploy/nginx.conf) · [Failure path](../app/gateway/main.py)

## J. Security and client isolation

**46. What identifies a client?**  
The gateway uses a prefix of SHA-256 for recognized key labels or the ASGI client address as a fallback. A label is a lookup key and is not a user account.

**47. Can a client bypass IP-based limits?**  
Different source addresses or proxies may produce different IP identities. NAT can group legitimate users. This demo does not certify prevention of address or identity rotation. A trusted authenticated identity is preferable.

**48. Can an arbitrary key create a new bucket?**  
Yes in empty-allowlist demo mode. A configured allowlist makes unknown keys fall back to IP. The local fixture and browser isolation tests intentionally use distinct keys.

**49. How is admin access controlled?**  
Admin endpoints compare X-Admin-Token to the configured secret with constant-time comparison. Missing or invalid tokens get 401 when enabled. The judge listener does not expose the admin API.

**50. Does blocking one client harm another?**  
Their Redis records are separate, and the isolation test received 200 for an unrelated identity during the primary block. Heavy shared-resource contention can still cause availability effects. [Admin API](../app/admin/api.py) · [Identity logic](../app/gateway/main.py)

## K. Testing and proof

**51. How can you prove the backend did not receive a blocked batch?**  
Hold unrelated traffic quiet, compare the backend process counter before and after, and require blocked responses on both replicas with upstream status 0 and no receipts. The controlled counter scopes the claim to that batch.

**52. How do you prove there was one shared bucket?**  
Send concurrent requests with one identity through Nginx and record the serving replica and total accepted requests. Compare with one capacity plus plausible refill. Two separate full budgets would admit roughly twice as many.

**53. What is the difference between fake Redis tests and real Redis checks?**  
The fast suite uses simulated Redis for many unit and ASGI tests. The real-Redis pass points the flow harness to a disposable database. The HTTP acceptance checker exercises actual Docker replicas, proxy, backend and worker together.

**54. Can a screenshot prove recovery end to end?**  
A screenshot proves what one screen showed at one point. The acceptance trace records both replicas during each return state. Transition history supplies reasons and timestamps. Use those together.

**55. How do you test dashboard authentication safely?**  
Check that judge ingress returns 404 for admin routes, operator ingress rejects missing or invalid credentials, and the locally supplied valid token succeeds. Save statuses rather than the credential. [Evidence inventory](../evidence/README.md)

## L. Limitations and future scope

**56. Is risk a probability that a request is malicious?**  
It is a heuristic severity score derived from four clipped features. A value of 75 corresponds to the BLOCKED entry threshold, not a 75% probability.

**57. What legitimate activity can raise the score?**  
A sale or status poll may generate burst or concentration signals. Stronger input validation and production calibration would help distinguish workload patterns. A demo setting is not an evaluated false-positive guarantee.

**58. Can the scoring worker detect every tactic?**  
Low-rate, distributed, or rotating identities can spread evidence. Cold clients lack a trusted rate baseline. Upstream failure and concentration also need enough samples. Some telemetry loss is inherently invisible until signs appear.

**59. What would a production deployment require?**  
Authenticated identities, transport security, secret rotation, bounded data retention, reliable Redis operation and persistence, worker availability, and observed failure and latency budgets. The current stack is local and shares single-instance dependencies.

**60. What experiments would improve the project?**  
Collect labeled normal and abusive traffic. Compare against a static baseline on latency, false positives, false negatives, and throughput. Exercise NAT, cold starts, proxy failure, Redis failover, and restart recovery. Report conditions and sample sizes alongside outcomes.

## M. Current storefront and judge questions

**Both gateways receive requests at once. Can two requests spend the last token?** No. Redis runs the policy lookup, refill, balance check and debit atomically. The other request sees the balance left by the first. The saved run admitted exactly 20 out of 40 concurrent requests against a shared 20-token bucket.

**Why can THROTTLED show HTTP 200?** THROTTLED reduces the bucket to five tokens and the refill rate to 2.5/s at default settings. Any request with a token can pass. BLOCKED denies admission before contacting the backend.

**Is the Risk Score a token balance?** The token balance answers “can this request pass now?” The risk score combines four traffic signals over time. Policy can change the size or availability of the bucket. The Security Center snapshot is read-only.

**Did the payment decline count as an attack?** A simulated HTTP 402 reached the backend and spent one token. It can contribute to upstream 4xx in a sufficiently populated scoring window. The gateway’s generated 429 does not contribute to that feature.

**How do you prove a block reached neither the catalogue nor checkout?** Compare per-client gateway audit rows: HTTP 429, outcome blocked, no backend receipt and no upstream status. In the controlled acceptance run, the backend total also stayed constant. The total is shared by all clients, so per-request evidence is stronger during a busy demonstration.

**Can judges connect right now from their own phones?** The running listeners bind to 127.0.0.1 on the Mac. For the full experience they need a rehearsed judge-only HTTPS origin. The admin listener remains private. See [deployment options](DEPLOYMENT_OPTIONS.md).

**What is original about the project?** It combines a deterministic shared token bucket with an independently explained adaptive policy, and exposes enough evidence to demonstrate that the two layers agree across replicas. It is a prototype with a singleton Redis, a singleton worker, bounded evidence and simulated payments.

**What should I say if the state skips MONITORED?** Explain that escalation can jump to the highest satisfied threshold. Show the actual observed state and use the saved acceptance trace for evidence of the full staircase. Recovery intentionally steps down one level at a time.

[12-minute script](JUDGE_DEMO_GUIDE.md) · [Worked calculations](COMPLETE_PROJECT_EXPLANATION.md) · [Verification scope](PROJECT_FEATURE_INVENTORY.md)
