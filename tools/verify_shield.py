"""Real HTTP acceptance check for the two-gateway localhost Compose stack.

Run with the default scoring, policy, and bucket settings. Only fictional
storefront routes and read-only operator data are used.
"""

import argparse
import asyncio
import math
import os
import secrets
import time
from collections import Counter
from urllib.parse import urlsplit

import httpx

ROUTES = ("catalog", "products/daypack", "profiles/maya", "status")
GATEWAYS = {"gateway-a", "gateway-b"}


def local_origin(value: str) -> str:
    url = urlsplit(value)
    if (url.scheme != "http" or url.hostname not in {"127.0.0.1", "localhost", "::1"}
            or url.username or url.password or url.path not in {"", "/"} or url.query or url.fragment):
        raise argparse.ArgumentTypeError("Use a loopback HTTP origin.")
    return value.rstrip("/")


def check(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def states(responses):
    return {r.headers.get("X-Policy-State") for r in responses}


def instances(responses):
    return {r.headers.get("X-Gateway-Instance") for r in responses}


def report(label, responses):
    counts = Counter((r.headers.get("X-Gateway-Instance"), r.status_code,
                      r.headers.get("X-Policy-State"), r.headers.get("X-RateLimit-Outcome"),
                      r.headers.get("X-RateLimit-Limit")) for r in responses)
    print(f"{label}: {dict(counts)}", flush=True)


async def verify(public: httpx.AsyncClient, admin: httpx.AsyncClient) -> None:
    keys = {role: "shield-check-" + secrets.token_hex(12) for role in ("primary", "unrelated", "shared")}

    async def get(role, route="status"):
        return await public.get(f"/api/store/{route}", headers={"X-API-Key": keys[role]})

    async def batch(count, *, concentrated=False, role="primary"):
        return await asyncio.gather(*(get(role, "status" if concentrated else ROUTES[i % len(ROUTES)])
                                      for i in range(count)))

    for path in ("/admin/overview", "/dashboard", "/api/fail/403", "/api/ping"):
        response = await public.get(path)
        check(response.status_code == 404, f"Judge listener exposed {path}.")
    check((await admin.get("/admin/overview", headers={"X-Admin-Token": ""})).status_code == 401,
          "Operator API accepted an unauthenticated request.")
    overview = await admin.get("/admin/overview")
    check(overview.is_success, "Operator token or Redis unavailable.")
    health = overview.json()["health"]
    check(set(health["gateways"]) == GATEWAYS and all(
        row["status"] == "ok" and row["backend"] == "ok" for row in health["gateways"].values()
    ), "The operator dashboard did not receive both gateway/backend heartbeats.")
    check(health["worker"]["status"] == "ok", "Worker heartbeat unavailable.")
    spoof = await public.get("/api/store/status", headers={"X-Forwarded-For": "203.0.113.25"})
    ip_probe = await public.get("/api/store/status")
    check(instances((spoof, ip_probe)) == GATEWAYS
          and spoof.headers.get("X-Client-Id") == ip_probe.headers.get("X-Client-Id") != "ip:203.0.113.25",
          "A forged forwarding header changed the no-key identity.")

    start = time.monotonic()
    shared = await batch(40, role="shared")
    elapsed = time.monotonic() - start
    report("Concurrent shared bucket", shared)
    check(instances(shared) == GATEWAYS, "Both gateway instances must receive traffic.")
    check(len({r.headers.get("X-Client-Id") for r in shared} - {None}) == 1, "Client identity changed by replica.")
    check(sum(r.status_code == 200 for r in shared) <= 20 + math.ceil(elapsed * 10)
          and any(r.headers.get("X-RateLimit-Outcome") == "limited" for r in shared),
          "The concurrent burst did not show a single shared bucket.")

    normal = []
    for i in range(176):
        normal.append(await get("primary", ROUTES[i % len(ROUTES)]))
        await asyncio.sleep(.25)
    report("NORMAL and baseline warmup", normal)
    check(instances(normal) == GATEWAYS and states(normal) == {"NORMAL"}
          and all(r.status_code == 200 and r.headers.get("X-RateLimit-Limit") == "20" for r in normal),
          "Warmup did not stay NORMAL on both gateways with normal capacity.")
    client_id = normal[-1].headers["X-Client-Id"]

    await asyncio.sleep(.1 + (1 - time.time() % 1))
    await batch(22)
    await asyncio.sleep(3.5)
    monitored = await batch(4)
    report("MONITORED", monitored)
    check(instances(monitored) == GATEWAYS and states(monitored) == {"MONITORED"}
          and all(r.status_code == 200 and r.headers.get("X-RateLimit-Limit") == "20" for r in monitored),
          "MONITORED failed to preserve normal capacity on both gateways.")

    async def drive(expected, concentrated):
        for _ in range(20):
            start = time.monotonic()
            responses = await batch(24, concentrated=concentrated)
            matching = [r for r in responses if r.headers.get("X-Policy-State") == expected]
            if instances(matching) == GATEWAYS:
                report(expected, responses)
                return matching
            await asyncio.sleep(max(0, 1 - (time.monotonic() - start)))
        raise RuntimeError(f"Did not observe {expected} on both gateways.")

    throttled = await drive("THROTTLED", False)
    check(all(r.headers.get("X-RateLimit-Limit") == "5" for r in throttled)
          and any(r.status_code == 429 and r.headers.get("X-RateLimit-Outcome") == "limited"
                  for r in throttled), "THROTTLED did not enforce the reduced bucket.")
    for _ in range(3):
        await asyncio.sleep(1)
        sample = await batch(24)
        check(states(sample) == {"THROTTLED"} and sum(r.status_code == 200 for r in sample) <= 5,
              "The reduced refill did not limit throughput on the shared bucket.")
    report("THROTTLED after one second of refill", sample)
    await drive("BLOCKED", True)
    await asyncio.sleep(6)  # the nominal bucket would have refilled by now
    async def audit():
        response = await admin.get("/admin/audit", params={"client": client_id})
        response.raise_for_status()
        return response.json()

    before = await audit()
    blocked = await batch(4, concentrated=True)
    after = await audit()
    check(after["backend_process_total"] is not None
          and before["backend_process_total"] == after["backend_process_total"],
          "Backend process total changed during the isolated blocked probes.")
    print("Backend requests before/after isolated block probes:",
          before["backend_process_total"], after["backend_process_total"], flush=True)
    check(all(r.headers.get("X-Upstream-Status") == "0" and "X-Backend-Receipt" not in r.headers
              for r in blocked), "A block had upstream receipt evidence.")
    report("BLOCKED after bucket refill time", blocked)
    check(instances(blocked) == GATEWAYS and states(blocked) == {"BLOCKED"}
          and all(r.status_code == 429 and r.headers.get("X-RateLimit-Outcome") == "blocked"
                  and "X-RateLimit-Remaining" not in r.headers for r in blocked),
          "BLOCKED did not reject on both gateways independently of the bucket.")
    unrelated = await batch(4, role="unrelated")
    report("Unrelated client while primary is BLOCKED", unrelated)
    check(instances(unrelated) == GATEWAYS and states(unrelated) == {"NORMAL"}
          and all(r.status_code == 200 for r in unrelated), "The primary policy affected another client.")

    for expected, timeout in (("THROTTLED", 80), ("MONITORED", 40), ("NORMAL", 20)):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            response = await admin.get("/admin/clients", params={"limit": 200, "client": client_id})
            response.raise_for_status()
            if any(row["client"] == client_id and row["state"] == expected
                   for row in response.json()["clients"]):
                recovery = await batch(2)
                if instances(recovery) == GATEWAYS and states(recovery) == {expected}:
                    report("Recovered to " + expected, recovery)
                    check(all(r.status_code == 200 for r in recovery), "Recovery probe was not allowed.")
                    break
            await asyncio.sleep(1)
        else:
            raise RuntimeError(f"Did not recover to {expected}.")

    response = await admin.get("/admin/events", params={"limit": 200, "client": client_id})
    response.raise_for_status()
    transitions = [e["to"] for e in reversed(response.json()["events"]) if e["client"] == client_id]
    check(transitions == ["MONITORED", "THROTTLED", "BLOCKED", "THROTTLED", "MONITORED", "NORMAL"],
          f"Unexpected transition history: {transitions}")
    print("Verified both gateways, shared bucket, every policy state, and recovery.", flush=True)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--judge", type=local_origin, default="http://127.0.0.1:8082")
    parser.add_argument("--operator", type=local_origin, default="http://127.0.0.1:8083")
    args = parser.parse_args()
    token = os.environ.get("ADMIN_TOKEN")
    if not token:
        parser.error("Set ADMIN_TOKEN in this terminal.")
    async with (
        httpx.AsyncClient(base_url=args.judge, trust_env=False) as public,
        httpx.AsyncClient(base_url=args.operator, headers={"X-Admin-Token": token}, trust_env=False) as admin,
    ):
        await verify(public, admin)


if __name__ == "__main__":
    asyncio.run(main())
