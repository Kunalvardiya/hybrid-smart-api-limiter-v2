"""Controlled faults against the dedicated loopback phase3-resilience project."""
import asyncio
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import statistics
import sys
import time

import httpx

PROJECT = "phase3-resilience-v4"
PUBLIC = "http://127.0.0.1:18972"
OPERATOR = "http://127.0.0.1:18973"
CLIENTS = ("phase3-restricted", "phase3-legitimate")
RESTRICTED = "key:" + hashlib.sha256(CLIENTS[0].encode()).hexdigest()[:16]


async def docker(*args):
    proc = await asyncio.create_subprocess_exec(
        "docker", *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode:
        raise RuntimeError(stderr.decode().strip())
    return stdout.decode().strip()


async def run():
    for name in ("redis", "gateway", "gateway-b", "worker", "proxy"):
        service = f"{PROJECT}-{name}-1"
        project_label = await docker("inspect", "--format", '{{index .Config.Labels "com.docker.compose.project"}}', service)
        if project_label != PROJECT:
            raise RuntimeError("Unexpected Compose project; no fault was applied.")

    def container(service):
        return f"{PROJECT}-{service}-1"

    async def redis(*args):
        return await docker("exec", container("redis"), "sh", "-ec",
                            'export REDISCLI_AUTH="$REDIS_PASSWORD"; exec redis-cli --raw "$@"', "sh", *args)

    data = {"criteria": {
        "security": "zero restricted admissions before the scored release and zero denied responses with a receipt",
        "normal": "both replicas return 200 for an unrelated identity and 429 for the restricted identity",
        "gateway_restart": "subsequent probes cover both replicas with unchanged restriction within 15 s",
        "worker_stale": "after 5 s freshness expiry, 503 stale for restricted identity; unrelated probes stay 200",
        "redis_outage": "fail closed for both identities; restored enforcement without clearing Redis",
        "recovery": "restored Redis serves unrelated identities within 15 s; recorded transitions reach NORMAL within 135 s",
    }, "scenarios": {}, "transitions": []}
    redis_run = lambda info: next(line.split(":", 1)[1] for line in info.splitlines() if line.startswith("run_id:"))
    data["redis_run_id_before"] = redis_run(await redis("INFO", "server"))
    # Seed the controlled initial condition with the same policy schema the worker restores.
    now = (await redis("TIME")).splitlines()
    second = int(now[0])
    stamp = second * 1000 + int(now[1]) // 1000
    await redis("HSET", f"policy:{RESTRICTED}", "state", "BLOCKED", "state_since", str(second),
                "win", str(second - 1), "baseline", "4.0", "obs_count", "45", "status", "scored")
    await redis("HSET", "policy:enforced", RESTRICTED, f"BLOCKED:0:{stamp}")
    await docker("start", container("worker"))

    t0 = time.monotonic()
    async with httpx.AsyncClient(base_url=PUBLIC, timeout=4, trust_env=False) as web, httpx.AsyncClient(
        base_url=OPERATOR, headers={"X-Admin-Token": os.environ["ADMIN_TOKEN"]}, timeout=4, trust_env=False
    ) as admin:
        async def request(client):
            t = time.monotonic()
            resp = await web.get("/api/store/status", headers={"X-API-Key": client})
            return {"client": client, "t": round(time.monotonic() - t0, 3), "status": resp.status_code,
                    "policy": resp.headers.get("X-Policy-State"), "freshness": resp.headers.get("X-Policy-Freshness"),
                    "outcome": resp.headers.get("X-RateLimit-Outcome"), "gateway": resp.headers.get("X-Gateway-Instance"),
                    "receipt": resp.headers.get("X-Backend-Receipt"), "ms": 1000 * (time.monotonic()-t)}

        async def sample(label, seconds, concurrent=None):
            rows = data["scenarios"].setdefault(label, [])
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                rows.extend(await asyncio.gather(*(request(c) for c in CLIENTS), *(request(c) for c in CLIENTS)))
                await asyncio.sleep(.35)
            if concurrent:
                await concurrent

        async def restored(label, seconds=15):
            rows = data["scenarios"].setdefault(label, [])
            start = time.monotonic()
            while time.monotonic() - start < seconds:
                batch = [await request(c) for c in (CLIENTS[0], CLIENTS[0], CLIENTS[1], CLIENTS[1])]
                rows.extend(batch)
                if all(r["status"] == (429 if r["client"] == CLIENTS[0] else 200) for r in batch) and {
                    r["gateway"] for r in batch if r["client"] == CLIENTS[0]
                } == {"gateway-a","gateway-b"}:
                    return round(time.monotonic() - start, 3)
                await asyncio.sleep(.4)
            return None

        await sample("normal", 2)
        restart = asyncio.create_task(docker("restart", "-t", "1", container("gateway")))
        await sample("gateway_restart", 4, restart)
        data["gateway_restoration_probe_seconds"] = await restored("gateway_restored")
        await docker("stop", "-t", "1", container("worker"))
        await asyncio.sleep(6)
        await sample("worker_stale", 2)
        await docker("start", container("worker"))
        data["worker_restoration_probe_seconds"] = await restored("worker_restored")
        await docker("pause", container("redis"))
        try:
            await sample("redis_interruption", 4)
        finally:
            await docker("unpause", container("redis"))
        data["redis_restoration_probe_seconds"] = await restored("redis_restored")

        # Observe normal dwell-driven recovery of the original key without resetting Redis.
        data["recovery"] = []
        while time.monotonic() - t0 < 135:
            row = await request(CLIENTS[0])
            data["recovery"].append(row)
            if row["policy"] == "NORMAL" and row["status"] == 200:
                break
            await asyncio.sleep(3)
        r = await admin.get("/admin/events", params={"client": RESTRICTED, "limit": 30})
        data["transitions"] = list(reversed(r.raise_for_status().json()["events"]))
        r = await admin.get("/admin/overview")
        data["health_after"] = r.raise_for_status().json()["health"]

    data["redis_run_id_after"] = redis_run(await redis("INFO", "server"))
    data["summary"] = {}
    for label, rows in data["scenarios"].items():
        legit = [r for r in rows if r["client"] == CLIENTS[1]]
        restricted = [r for r in rows if r["client"] == CLIENTS[0]]
        data["summary"][label] = {
            "legitimate_200": sum(r["status"] == 200 for r in legit), "legitimate_attempts": len(legit),
            "restricted_admissions": sum(bool(r["receipt"]) for r in restricted),
            "restricted_attempts": len(restricted), "restricted_statuses": dict(Counter(r["status"] for r in restricted)),
            "median_latency_ms": round(statistics.median(r["ms"] for r in rows), 2),
            "no_receipt_violations": sum(r["status"] != 200 and bool(r["receipt"]) for r in rows),
            "http_5xx": dict(Counter(r["status"] for r in rows if r["status"] >= 500)),
            "restricted_gateways": sorted({r["gateway"] for r in restricted if r["gateway"]}),
            "stale_503": sum(r["status"] == 503 and r["freshness"] == "stale" for r in restricted),
        }
    s = data["summary"]
    data["pass"] = {
        "normal": s["normal"]["legitimate_200"] == s["normal"]["legitimate_attempts"] and
                  s["normal"]["restricted_statuses"] == {429: s["normal"]["restricted_attempts"]} and
                  s["normal"]["restricted_gateways"] == ["gateway-a", "gateway-b"],
        "gateway_restart": data["gateway_restoration_probe_seconds"] is not None,
        "worker_stale": s["worker_stale"]["stale_503"] == s["worker_stale"]["restricted_attempts"]
                        and s["worker_stale"]["legitimate_200"] == s["worker_stale"]["legitimate_attempts"]
                        and data["worker_restoration_probe_seconds"] is not None,
        "redis_outage": s["redis_interruption"]["legitimate_200"] == 0 and data["redis_restoration_probe_seconds"] is not None,
        "security": all(not row["restricted_admissions"] and not row["no_receipt_violations"] for row in s.values()),
        "recovery": [e["to"] for e in data["transitions"]] == ["THROTTLED","MONITORED","NORMAL"]
                    and data["recovery"][-1]["status"] == 200 and data["recovery"][-1]["policy"] == "NORMAL"
                    and data["redis_run_id_before"] == data["redis_run_id_after"],
    }
    with Path(sys.argv[1]).open("x") as output:
        json.dump(data, output, indent=2)
    print(json.dumps({"summary": s, "pass": data["pass"]}, indent=2), flush=True)
    return all(data["pass"].values())


if __name__ == "__main__":
    raise SystemExit(0 if asyncio.run(run()) else 1)
