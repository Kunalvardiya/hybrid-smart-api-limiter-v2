# Final technical audit

## Finding fixed

In the previous token-bucket Lua script, a negative elapsed interval was clamped to zero, but the older clock value still replaced the stored refill timestamp. After the clock returned, the script could credit elapsed time already accounted for. The script now clamps the effective timestamp before both the refill calculation and the write. The regression works with a one-token bucket and times 2, 1, 2 and 3 seconds. The expected outcomes are allow, reject, reject, allow. The real-Redis test mode also executes this regression against Redis Lua. Scoring weights, thresholds, and dwell times remain unchanged.

## Reviewed behaviour and limitations

| Area | What the review established |
|---|---|
| Request path and locking | Policy lookup, refill, and debit are atomic for a protected request. A policy block exits its Lua branch before reading or mutating the bucket. This does not retroactively cancel a request admitted just before a policy update. |
| Time and telemetry | Redis supplies refill time, but request window timestamps still originate at the gateway. Delayed telemetry, incomplete windows and best-effort publication can all affect risk observations. Stream processing is not exactly once. |
| State and recovery | Dwell and hysteresis applied to the observed recovery. An expired worker record is not authoritative. A dashboard can show a previously evaluated state after enforcement changes. |
| Ingress and identity | Nginx normalizes forwarded addresses for the private replica network. The direct gateway disables proxy-header processing. Empty allowlists allow demo identity rotation, and shared source IPs can group real people. Arbitrary containers on the private network are outside the trusted deployment boundary. |
| Authentication | Operator JSON required an admin token. Missing and invalid tokens returned 401. The judge ingress returned 404. The token is a shared operator secret for a loopback-only demo. There is no public authentication or TLS in this topology. |
| Receipts and metrics | A process counter and receipts prove forwarding in a controlled interval. Another allowed request changes the same counter, and a restart resets it. Score and traffic windows differ. The capped audit is a diagnostic view, not a permanent accounting ledger. |
| Availability | Both replicas failed closed on the isolated outage checks. A shared Redis, proxy, backend and worker remain single-instance dependencies. No replica failover latency or production throughput claim is made. |
| Storefront | Protected reads go through the gateway. The bag stays in session storage, the store is fictional, and the project has no checkout or persistent customer account. |

## Checks executed

- 224 passed in default automated mode.
- 223 passed and one expected fake-Redis-only test skipped with a disposable real-Redis database. Both suites emitted the existing Starlette TestClient deprecation warning.
- A fresh isolated Compose build with the clock fix passed health and HTTP smoke checks.
- Real HTTP acceptance passed all states, both replicas, recovery, and independent-client traffic. In the four-probe controlled block comparison, the backend counter stayed 318 before and after. The diagnostic audit contained upstream status 0 and absent backend receipts for the selected blocked entries.
- The browser recheck exercised search, product, add-to-bag, profile order history, and deals. The mobile viewport and content were both 390 CSS pixels.
- The working 8082/8083 stack was not recreated for this audit. The fix is in the worktree and was exercised in the isolated build. To deploy it to 8082/8083, rebuild with the existing Compose environment and retained Redis credentials.

Detailed checks and both historical and final evidence are indexed in [evidence](../evidence/README.md). [Technical explanation](TECHNICAL_DEEP_DIVE.md) · [Faculty walkthrough](FACULTY_DEMO.md)
