# Checkout and live monitoring

Open the [storefront](http://127.0.0.1:8082/demo) and the [operator dashboard](http://127.0.0.1:8083/dashboard). The dashboard shell uses the same origin for its `/admin/` requests. Enter the existing operator token in the dashboard to view data. The storefront listener returns 404 for admin routes.

## Run locally

From the repository root, with the existing Compose configuration and credentials available in the shell or its existing env file, rebuild only the changed services in the running two-gateway stack. If you use a Compose env file outside the repository, add `--env-file /absolute/path/to/that/file` to the first command.

```sh
GATEWAY_PORT=8082 OPERATOR_PORT=8083 docker compose -p adaptive-shield \
  -f docker-compose.yml -f docker-compose.multi.yml \
  up --build -d --no-deps --wait backend gateway gateway-b
docker exec adaptive-shield-proxy-1 nginx -t
docker exec adaptive-shield-proxy-1 nginx -s reload
```

For a first boot of the same two-gateway project with all dependencies, use the same command without `--no-deps` and without the three service names, then check the two URLs. Use the project's existing Redis and operator credentials.

## Checkout and catalogue

1. Open Shop, choose an item, add it to the bag and adjust the quantity.
2. Continue to checkout and enter fictional delivery information. For UPI or card, choose the simulated approval or decline. Cash on delivery creates an order with payment due at delivery.
3. After approval, compare the confirmation ID with the order under Account. A decline leaves the bag available for another attempt.
4. Within the same browser tab, the order history is scoped to the checkout session. Redis stores order details and payment outcome with a limit of 100 orders per session. The backend validates and discards the delivery fields. The current Redis configuration does not guarantee orders survive Redis replacement or restart.

The eight local 640 × 640 catalogue JPEGs are in [app/demo/static/products](../app/demo/static/products/). Each was generated with ImageGen using the prompt “Square professional product photograph for Daymark ecommerce, single [subject]; centered three-quarter view with generous space around it, matte warm ivory studio background, soft natural shadow, realistic textures, no people, no text or logo.” The subjects were olive daypack, sage flask, fanned pocket notebooks, forest cap, cream market tote, ochre trail mug, clay clothbound journal, and tan twill ridge cap.

## Security Center

Use **Run adaptive walkthrough** in the Security Center. Follow the policy states and request outcomes for the same tab. A throttled request can succeed when the smaller bucket has capacity. An empty bucket returns HTTP 429 with outcome `limited`. A policy block returns HTTP 429 with outcome `blocked`, including after the usual bucket refill time. Recovery is observed as the enforced policy steps down and eventually returns to NORMAL.

The read-only Redis snapshot shows the effective capacity, integer token balance, per-admitted-request token cost, refill rate, and policy. Reading it adds zero token debits and generates zero scoring events. The request evidence records the actual HTTP status, token debit, remaining balance when available, gateway instance, client identifier, response latency, and browser timestamp. The rolling 60-second counters come from bounded gateway telemetry. They may lag, and throttled rejections are a subset of bucket rejections. Behavioural scores are calculated and shown separately in the operator dashboard.

## Verification

```sh
.venv/bin/python -m pytest -q
node --check app/demo/static/store.js
git diff --check
# ADMIN_TOKEN must be exported from the existing local configuration.
.venv/bin/python -m tools.verify_shield --judge http://127.0.0.1:8082 \
  --operator http://127.0.0.1:8083
```

The suite passed 228 tests. The desktop catalogue and the 390 × 844 responsive layout loaded all eight photos. The mobile flow changed a bag quantity, handled a simulated UPI decline, placed a simulated card order, and displayed the same order ID in Account history. The suite additionally covers cash on delivery, retry idempotency, session isolation, and validation.

On the updated local deployment, five debits brought available tokens from 20 to 15. A later snapshot returned 20 at the configured 10 tokens/s refill. The authenticated operator audit showed those same five debits. The slash redirect, unauthenticated 401, and storefront admin 404 were checked separately.

The isolated two-gateway Compose verification passed NORMAL → MONITORED → THROTTLED → BLOCKED and recovery through THROTTLED and MONITORED back to NORMAL. A shared 20-token bucket admitted exactly 20 of 40 concurrent requests. THROTTLED used a five-token bucket. Both gateways rejected subsequent BLOCKED probes with HTTP 429, and the backend counter stayed at 311 before and after those probes. An unrelated client continued to receive HTTP 200.

- [Full test run](../evidence/tests/checkout-pytest.txt)
- [Two-gateway policy and recovery verification](../evidence/http/checkout-policy-verification.txt)
- [Live 8082/8083 routing, consumption, refill, and audit check](../evidence/http/checkout-monitoring.txt)
