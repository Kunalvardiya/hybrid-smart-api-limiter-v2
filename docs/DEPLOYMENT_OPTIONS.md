# Deployment options for judge devices

## Current boundaries

The running `adaptive-shield` proxy publishes `127.0.0.1:8082` and `127.0.0.1:8083`. Other devices cannot reach those bindings. The multi-gateway overlay removes the base Compose Redis and gateway host port publications. Backend and worker have no published ports. Nginx separates judge routes from operator routes and replaces forwarded address headers. The private gateway listener enables forwarded headers from its network, so network isolation is the trust boundary. Keep containers that can reach it under operator control.

Checkout currently calls `crypto.randomUUID()` in [store.js](../app/demo/static/store.js). A raw LAN HTTP address is outside the normally trusted browser contexts for that API. Use a certificate trusted by judge devices for the full flow. Loopback works on the Mac under the browser's secure-context treatment. [MDN secure contexts](https://developer.mozilla.org/en-US/docs/Web/Security/Defenses/Secure_Contexts) · [MDN randomUUID](https://developer.mozilla.org/en-US/docs/Web/API/Crypto/randomUUID)

## Comparison

| Option | Complexity and setup estimate | Cost estimate | Reliability, security and device support |
|---|---|---|---|
| A. Mac on private hotspot/LAN, judge-only HTTPS reverse proxy | Medium, 1–3 hours if DNS and certificate are ready, plus rehearsal | Existing Mac/network, no hosting fee. Domain or approved certificate setup may cost extra. | Best for in-person evaluation with tested client-to-client connectivity. Serve only HTTPS storefront to the judge subnet. Pre-provision a valid certificate and usable hostname. Judges use ordinary phone/laptop browsers. Local traffic can work without venue internet once name resolution and certificate requirements are met. |
| B. Temporary cloud VM with HTTPS | Higher, allow half a day for networking, deployment and rehearsal | Indicative 2 GiB/1 vCPU US$12/mo or 4 GiB/2 vCPU US$24/mo before extras. DigitalOcean lists US$0.01786 and US$0.03571 per hour respectively. | Works for remote judges and networks with client isolation. Requires reliable internet and DNS. Keep the operator port private, use an authenticated operator connection and add access and traffic caps before exposure. External ingress should reach only the judge proxy. |
| C. Private HTTPS overlay | Medium; onboarding takes longer if judges lack managed clients | Depends on organizer eligibility and seats | Useful when the faculty already has managed VPN clients. Preserves private access and avoids a public site, but may require installs, login or IT approval on judge devices. Keep dashboard access on the operator side. |

Estimates are planning figures and not measured capacity. Build the images before the event. For a small cloud rehearsal start by testing 2 vCPU/4 GiB, then measure host CPU, memory and Redis stream lag at the intended number of judges before selecting a size. No remote or multi-device deployment was made by this audit. [Published VM prices](https://www.digitalocean.com/pricing/droplets) · [Overlay eligibility and prices](https://tailscale.com/pricing)

## Recommended architecture and sign-off

Use the private hotspot/LAN if it permits devices to reach the Mac and you can rehearse trusted HTTPS. Place a judge-only HTTPS reverse proxy in front of the existing loopback judge listener at `127.0.0.1:8082`, bound to the private interface and limited to the judge network. Preserve the independent loopback operator listener at `127.0.0.1:8083`. Keep both gateways, Redis, worker and backend internal. Do not share the operator token. With approval, consider the temporary cloud option if a phone rehearsal fails because the venue blocks device-to-device access or the panel is remote.

Before approving external access:

1. Decide the access model and rehearse with the expected Wi-Fi, hostname and trusted TLS. Use an event pass or operator-issued demo sessions if you need accountable access.
2. Add coarse connection/request budgets at the judge ingress and keep Redis fail-closed on the multi-gateway stack. The browser's limits apply to its buttons only. The development option that accepts arbitrary session labels provides demonstration isolation, not authenticated client identity. A production version needs identity validation plus protections shared across session identities and an explicit quota for telemetry queries and order storage.
3. Check that the outer proxy preserves only trusted address information. An inner proxy that overwrites the address can make IP-based fallback identify multiple devices as the proxy. Validate this with two real devices when switching from tab keys or enabling an allowlist.
4. From a phone and a laptop, confirm certificate trust, distinct client labels, checkout approval and decline, normal debit/refill, and denial of operator paths, internal API and intentional error routes. Verify that operator and Redis ports cannot be reached from the judge network. Use fictional information.
5. Rehearse one presenter walkthrough while judges make single requests. Check that audit evidence reconciles with actual HTTP responses. Maintain Mac loopback and saved evidence as fallbacks.

## Security findings

- The direct single-gateway Compose configuration publishes password-protected Redis on host loopback and defaults to fail-open. Use the multi-gateway overlay for the demo. In multi-gateway mode the default is fail-closed for a Redis outage. If the worker alone is stale, the gateway can still enforce the normal Redis bucket when an adaptive record expires.
- The same-origin UI requires no broad CORS middleware. Operator API compares a supplied token and keeps it in operator tab session storage; the operator shell alone is not a login boundary. Preserve loopback or authenticated private access and avoid transmitting tokens over unsecured remote HTTP.
- Configuration comes from environment variables, with example secrets blank and .env files ignored. Environment secrets remain inspectable by privileged Docker users. Use approved secret storage for cloud and never publish container inspection output or a real env file.
- Redis has no Compose-mounted durable data volume and AOF is disabled. Historical counters, policies and demo orders are not durable across container replacement. The worker and Redis are single instances. Application image runs as an unprivileged user; this does not replace host, Docker or network isolation.
- Judge snapshots scan capped Redis telemetry without consuming a bucket token. Frontend polling and request history are bounded, but external callers need ingress request caps. Nginx body-size limits, checkout's per-session 100-order ceiling, and capped streams do not establish a global storage quota.
