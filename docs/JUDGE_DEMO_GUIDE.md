# Judge demonstration guide

## Rehearse first

Open the storefront at `http://127.0.0.1:8082/demo` and the operator dashboard at `http://127.0.0.1:8083/dashboard`. Sign in with the existing operator token before sharing your screen. Create two independent storefront sessions using separate browser profiles, devices, or a regular and private window. Keep the presenter’s walkthrough tab in the foreground while it generates traffic. If an external judge HTTPS origin is later approved and rehearsed, use the same `/demo/...` paths there. Today the 127.0.0.1 URLs work on the Mac only.

From the repository root on the running Mac:

```sh
docker ps --filter label=com.docker.compose.project=adaptive-shield \
  --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
curl -fsS -o /dev/null http://127.0.0.1:8082/demo
curl -fsS -o /dev/null http://127.0.0.1:8083/dashboard
open http://127.0.0.1:8082/demo
open http://127.0.0.1:8083/dashboard
```

For an independent acceptance rehearsal, use an isolated two-gateway stack and its own operator token with `python -m tools.verify_shield --judge http://127.0.0.1:18872 --operator http://127.0.0.1:18873`. The tool reads `ADMIN_TOKEN` from the environment and asserts a quiet global backend counter during a block probe, so keep other protected traffic off that isolated stack during rehearsal. See [run instructions](CHECKOUT_AND_MONITORING.md).

## Twelve-minute talk

In the table, **Store** means `http://127.0.0.1:8082` and **Operator** means `http://127.0.0.1:8083`. The policy and balance are expected observations in a fresh session with default configuration. Network timing, previous requests and the scoring window can change the exact balance and transition timing.

| Time | Exact path and action | Expected HTTP, tokens, policy | Say and show |
|---|---|---|---|
| 0:00–1:00 | Store `/demo`, open **Shop** | Static shell 200, zero debit. Protected catalogue 200, one debit, normally NORMAL. | “The shop is a way to generate ordinary traffic. Every protected API action goes through the gateway.” |
| 1:00–3:00 | Store `/demo/shop`, choose **Daybreak Pack**, **Add to bag**, **Bag**, increase quantity, **Continue to checkout**. Submit fictional delivery info with **Place demo order**. Try UPI decline, then card approval. Open **View order history**. | Detail 200, decline 402, approval 201, history 200. Each admitted API call debits one. Cart changes are local. | Show that a payment decline is an application response, then match confirmation and Account order IDs. The payment is simulated. |
| 3:00–4:00 | Store `/demo/security`, click **Check API**; read **Live token utilization** | HTTP 200, NORMAL, roughly 20 to 19 on one fresh request. Snapshot reads spend zero; the next poll might already show 20. | Point to the last response's debit and balance and the independently refreshed snapshot. |
| 4:00–4:45 | Same URL, **Send a quick burst**, preferably a spare session | Can mix 200s and 429 `limited`. Each 200 debits one and each rejection debits zero. Refill is 10/s at NORMAL. Policy may change asynchronously. | Read the actual totals. A 429 with `limited` proves bucket pressure; policy blocking has a different outcome header. |
| 4:45–6:30 | Store `/demo/security`, use a fresh presenter session and click **Run adaptive walkthrough**. Explain the architecture while it warms. | About 44 seconds of mixed baseline traffic. Intended MONITORED evidence is HTTP 200 and normal-sized bucket. Then THROTTLED shows capacity 5, refill 2.5/s and a mix of 200 and 429 `limited`. | “MONITORED is an observation state. THROTTLED shrinks the budget. Requests with capacity still pass.” Use actual evidence if a run skips MONITORED or ends early. |
| 6:30–7:15 | Same page, inspect walkthrough evidence and optionally click **Check API** once | BLOCKED evidence is HTTP 429 `blocked`, zero spent and no backend receipt. A block can remain after the normal bucket would refill. | Point to policy, client ID and time. Show why an empty bucket and a worker block are distinct. |
| 7:15–8:00 | Same page, **Test another client**, or have a judge use **Check API** in their separate browser | Second client normally receives HTTP 200, one debit and NORMAL while the presenter still sees BLOCKED. | Compare client IDs. If they resolve to the same identity, verify your rehearsal configuration and use saved evidence instead of claiming isolation. |
| 8:00–10:00 | Presenter clicks **Watch recovery**. Open Operator `/dashboard#audit-panel`; use **Client identity**, **Filter**, and **Refresh evidence**. | Recovery probes run every three seconds. Early 429 `blocked` spends zero. Successful probes resume during THROTTLED or MONITORED. Final NORMAL probe returns 200. | Show evidence on both gateway instances and timestamps; find BLOCKED audit rows missing upstream status/receipt. Let recovery run during Q&A. A full step-down can take at least 100 seconds from entering BLOCKED. |
| 10:00–11:30 | Operator dashboard audit and policy updates; Store `/demo/history`, **Export browser history** if needed | Operator reads are authenticated and the snapshot is read-only. No storefront debit from viewing those records. | Compare browser HTTP, audit row and current policy for the same ID. Explain Redis Lua atomicity, independent telemetry and EWMA. |
| 11:30–12:30 | Architecture diagram and current limits | No new request required. | State that the system is a controlled prototype with simulated payments, session-scoped identities, bounded telemetry and one Redis and worker. |

If the walkthrough fails to observe a state, say so and show the saved [two-gateway acceptance trace](../evidence/http/checkout-policy-verification.txt) next to the current result. **Stop test** stops scheduling new work and lets already-sent requests finish. Recovery is automatic in the worker. **Watch recovery** observes it and does not reset state. During checkout use `Judge Demo`, `judge@example.test`, `12 Example Road`, `Pune`, `411001`.

### What judges can do today

The Security Center already supports one real request, a fixed 24-request burst with up to six in flight, bounded walkthrough, stop, latest counters, history, client ID, recovery and a second identity probe. Share the operator screen or a sanitized export while judges interact. Keep their browser on the storefront origin with no admin token. A configurable burst is optional. If requested, use preset counts up to the existing 24 and retain the concurrency cap, one-active-run controls, and additional server-side limits before any internet exposure. No reset or judge-accessible admin endpoint is needed.
