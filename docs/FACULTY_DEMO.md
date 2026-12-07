# Seven-minute faculty demonstration

Open [Daymark](http://127.0.0.1:8082/demo) and the [operator dashboard](http://127.0.0.1:8083/dashboard) before presenting. Sign in without projecting the operator token. Select a five-minute window. Open **Security → Connection details** in a fresh judge tab and copy that exact client identity into the dashboard filter. Use current default parameters and the [startup runbook](SHIELD_DEMO.md).

The walkthrough can complete escalation in about a minute. Use its saved response lines and the dashboard timeline at the stated times. Recovery takes actual dwell time, so begin it as soon as the blocked product demonstration finishes.

| Minute | Exact action | Expected evidence and what to say |
|---|---|---|
| 0–1 | Open the landing page and the dashboard **Gateway health** link. | “Two gateway processes use one shared decision store. A separate worker learns from the requests.” Point to both replica heartbeats. |
| 1–2 | Click **Shop**, open a product, then **Security → Check API**. Start **Run adaptive walkthrough** near the end. | HTTP 200, NORMAL, bucket capacity 20, refill 10/s, and a receipt if forwarded. “The initial budget supports normal customer activity.” |
| 2–3 | Stay on **Security** during baseline learning and repeated checks. On the dashboard open **Security events**. | MONITORED can return HTTP 200 with capacity 20. Show the actual worker reason and score in the transition row. “We observed suspicious behaviour while retaining the normal budget.” |
| 3–4 | Open **Audit logs**, select THROTTLED and click **Refresh evidence**. | A limited HTTP 429 with capacity 5 and refill 2.5/s. “The smaller bucket still accepts an eligible request.” |
| 4–5 | After BLOCKED appears, open [a product in the same judge session](http://127.0.0.1:8082/demo/product/daypack). Return to **Security** for **Watch recovery**. | HTTP 429 blocked, upstream 0, absent receipt. Show the isolated before/after backend count from the acceptance evidence. “The gateway returned before forwarding.” |
| 5–6 | If recovery observation is active, click **Stop test**, **Test another client**, then **Watch recovery**. Show both replica names in the captured audit or acceptance output. | Second identity receives HTTP 200 while primary remains blocked. “Routing the same primary identity to either replica preserves its restriction.” |
| 6–7 | Follow **Watch recovery** and open the product again after NORMAL. Select **Audit logs → Export JSON**. | Show BLOCKED, THROTTLED, MONITORED and NORMAL, then a fresh HTTP 200. If the live policy is still recovering, show the recorded run and explain which dwell is still active. |

Relevant live output from the stack, using the existing credentials:

~~~zsh
docker compose -p adaptive-shield -f docker-compose.yml -f docker-compose.multi.yml ps
docker compose -p adaptive-shield -f docker-compose.yml -f docker-compose.multi.yml logs --tail 50 worker gateway gateway-b
.venv/bin/python -m tools.verify_shield --judge http://127.0.0.1:8082 --operator http://127.0.0.1:8083
~~~

Show worker lines for scores and reasons. Show gateway lines for outcome, replica and upstream status. For the counter comparison, use a quiet isolated stack or the recorded acceptance evidence. Run the acceptance checker separately from the browser demo so unrelated traffic cannot change the process counter during the measured interval. [Evidence index](../evidence/README.md)
