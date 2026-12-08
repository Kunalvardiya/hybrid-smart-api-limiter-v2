"""API gateway: identifies the client, applies the token bucket, forwards, records telemetry.

Request path for /api/*:
    identify client -> Redis checks policy and spends a token atomically
    -> forward to backend
    -> queue one telemetry event (in memory, non-blocking)
A background task publishes queued events to a Redis Stream (see telemetry.py).
Behavioural scoring/policy is added in later milestones.

Redis failure behaviour (RATE_LIMIT_FAIL_MODE):
    open   (default) - the request is forwarded without limiting and the
                       response carries "X-RateLimit-Status: bypassed".
    closed           - the request is rejected with 503 Service Unavailable.
Either way the failure is logged. Redis calls have a short timeout so a dead
Redis cannot stall the request path. Telemetry failures never affect requests;
they are counted and later reported to the stream as "gap" events.
"""
import asyncio
import hashlib
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import replace

import httpx
import redis.asyncio as redis_lib
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from app.admin.api import router as admin_router
from app.common.keys import TELEMETRY_STREAM
from app.common.redis_client import close_redis, create_redis, ping
from app.config import Settings, load_settings
from app.demo.routes import router as demo_router
from app.gateway.health import publish_gateway_health
from app.gateway.policy_cache import PolicyCache
from app.gateway.telemetry import TelemetryPublisher, build_event
from app.policy.params import State
from app.gateway.token_bucket import BucketResult, TokenBucket

log = logging.getLogger("uvicorn.error").getChild("shield")

# Headers that must not be copied between hops.
_HOP_BY_HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer",
               "upgrade", "proxy-authorization", "proxy-authenticate", "host",
               "content-length"}


def create_http_client(settings: Settings) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=settings.backend_url, timeout=10.0)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = load_settings()
    app.state.settings = settings
    app.state.redis = create_redis(settings)
    app.state.http = create_http_client(settings)
    # Monitoring reads can be large; they get their own small pool with a patient timeout so they can
    # neither starve nor be starved by the request path's strict 0.5 s limits.
    app.state.admin_redis = create_redis(replace(settings, redis_timeout_s=5.0, redis_max_connections=4))
    app.state.bucket = TokenBucket(app.state.redis, settings.bucket_capacity,
                                   settings.bucket_refill_per_sec, policy_max_age_s=settings.policy_max_age_s,
                                   reject_stale_restrictions=settings.reject_stale_restrictions)
    app.state.telemetry = TelemetryPublisher(
        app.state.redis, maxlen=settings.telemetry_maxlen,
        queue_size=settings.telemetry_queue_size, tick_s=settings.telemetry_tick_s)
    app.state.telemetry.start()
    app.state.policy = PolicyCache(app.state.redis, settings.policy_refresh_s,
                                   settings.policy_max_age_s)
    try:
        await app.state.policy.refresh()      # best effort: start with current policy if possible
    except (redis_lib.RedisError, OSError) as exc:
        log.warning("initial policy load failed: %s", exc)
    app.state.policy.start()
    health = asyncio.create_task(publish_gateway_health(app.state)) if settings.gateway_peers else None
    try:
        yield
    finally:
        if health:
            health.cancel()
            await asyncio.gather(health, return_exceptions=True)
        await app.state.policy.stop()
        await app.state.telemetry.stop()
        await app.state.http.aclose()
        await close_redis(app.state.admin_redis)
        await close_redis(app.state.redis)


app = FastAPI(title="Hybrid Smart API Limiter - Gateway", lifespan=lifespan)
app.include_router(demo_router)
app.include_router(admin_router)          # /dashboard and read-only /admin/* (needs ADMIN_TOKEN)


def identify_client(request: Request, settings: Settings) -> str:
    """Who is this client? The answer is the key for the bucket AND the telemetry.

    * X-API-Key present (and, if ALLOWED_API_KEYS is configured, recognised):
      "key:<first 16 hex of SHA-256>". The raw key is never stored or logged.
    * Otherwise the TCP source address: "ip:<addr>".
    The app uses the ASGI client address. The direct listener disables proxy
    headers; the private Compose gateway trusts the proxy-sanitized address.

    An unrecognised key falls back to the IP identity rather than creating a new
    identity, so rotating made-up keys does not hand out fresh token buckets.
    """
    api_key = request.headers.get("x-api-key")
    if api_key:
        digest = hashlib.sha256(api_key.encode()).hexdigest()
        allowed = settings.allowed_key_hashes
        if not allowed or digest in allowed:
            return "key:" + digest[:16]
    return "ip:" + (request.client.host if request.client else "unknown")


def rate_limit_headers(result: BucketResult) -> dict[str, str]:
    headers = {
        "X-RateLimit-Limit": str(result.limit),
        "X-RateLimit-Remaining": str(result.remaining),
        "X-RateLimit-Refill": str(result.refill_per_sec),
        "X-RateLimit-Consumed": "1" if result.allowed else "0",
        "X-RateLimit-Reset": str(result.reset_s),   # seconds until bucket is full
    }
    if not result.allowed:
        headers["Retry-After"] = str(max(1, result.retry_after_s))
    return headers


@app.get("/healthz")
async def healthz(request: Request):
    """Liveness plus Redis connectivity and telemetry counters."""
    redis_ok = await ping(request.app.state.redis)
    body = {"status": "ok" if redis_ok else "degraded", "redis": redis_ok,
            "telemetry": request.app.state.telemetry.stats(),
            "policy": request.app.state.policy.stats()}
    return JSONResponse(body, status_code=200 if redis_ok else 503)


@app.get("/api/store/limits/snapshot")
async def limiter_snapshot(request: Request):
    """Observe only the caller's policy and traffic, without producing scored traffic."""
    client = identify_client(request, request.app.state.settings)
    redis = request.app.state.admin_redis
    headers = {"Cache-Control": "no-store"}
    cap = 4_000
    seconds = 60
    try:
        bucket = await request.app.state.bucket.snapshot(client)
        now_s, now_us = await redis.time()
        now = now_s * 1000 + now_us // 1000
        entries = await redis.xrevrange(TELEMETRY_STREAM, min=str(now - seconds * 1000), count=cap + 1)
    except (redis_lib.RedisError, OSError):
        return JSONResponse({"error": "Live limiter data is unavailable."}, status_code=503, headers=headers)

    if bucket.stale_restriction:
        return JSONResponse({"error": "Restricted policy is stale; awaiting the worker."},
                            status_code=503, headers={**headers, "X-Policy-Freshness": "stale"})

    counts = dict(accepted=0, rejected=0, limited=0, throttled=0, blocked=0)
    for _, event in entries[:cap]:
        if event.get("type") != "req" or event.get("client") != client:
            continue
        outcome = event.get("outcome")
        counts["accepted"] += outcome == "allowed" or event.get("consumed") == "1"
        counts["rejected"] += outcome in {"rejected", "blocked", "limited"}
        counts["limited"] += outcome == "limited"
        counts["throttled"] += outcome == "limited" and event.get("policy") == "THROTTLED"
        counts["blocked"] += outcome == "blocked"
    return JSONResponse({
        "client": client, "gateway": request.app.state.settings.gateway_id, "timestamp": now,
        "policy": bucket.state.name, "capacity": bucket.limit, "available": bucket.remaining,
        "refill": bucket.refill_per_sec, "token_cost": 1, "seconds": seconds,
        "counts": counts, "truncated": len(entries) > cap,
        "gaps": any(event.get("type") == "gap" for _, event in entries[:cap]),
    }, headers=headers)


@app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def protected(path: str, request: Request):
    started = time.perf_counter()
    ts_ms = time.time_ns() // 1_000_000
    client_id = identify_client(request, request.app.state.settings)

    response, outcome, up_status = await handle(request, path, client_id)

    response.headers["X-Upstream-Status"] = str(up_status)
    response.headers["X-Decision-Timestamp"] = str(ts_ms)
    event = build_event(
        client=client_id, method=request.method, path=f"/api/{path}", ts_ms=ts_ms,
        status=response.status_code, up_status=up_status, outcome=outcome,
        gateway=request.app.state.settings.gateway_id,
        latency_ms=int((time.perf_counter() - started) * 1000))
    for field, header in {
        "policy": "X-Policy-State", "capacity": "X-RateLimit-Limit",
        "remaining": "X-RateLimit-Remaining", "refill": "X-RateLimit-Refill",
        "consumed": "X-RateLimit-Consumed",
        "backend_receipt": "X-Backend-Receipt",
    }.items():
        event[field] = response.headers.get(header, "")
    if not event["policy"] and outcome in {"allowed", "limited"}:
        event["policy"] = "NORMAL"
    request.app.state.telemetry.record(event)
    if path.startswith("store/") and outcome in {"limited", "blocked", "rejected"}:
        log.info("decision client=%s gateway=%s policy=%s status=%d outcome=%s upstream=%d remaining=%s",
                 client_id, event["gateway"], event["policy"], response.status_code, outcome,
                 up_status, event["remaining"])
    response.headers["X-Gateway-Instance"] = request.app.state.settings.gateway_id
    response.headers["X-RateLimit-Outcome"] = outcome
    response.headers["X-Client-Id"] = client_id
    if path.startswith("store/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def policy_headers(state: State, path: str) -> dict[str, str]:
    return {"X-Policy-State": state.name} if state != State.NORMAL or path.startswith("store/") else {}


def blocked_response(state: State, retry: int) -> tuple[Response, str, int]:
    return (JSONResponse({"error": "client blocked due to abusive behaviour", "retry_after_seconds": retry},
                         status_code=429, headers={"X-Policy-State": state.name, "Retry-After": str(retry),
                                                  "X-RateLimit-Consumed": "0"}),
            "blocked", 0)


async def handle(request: Request, path: str, client_id: str) -> tuple[Response, str, int]:
    """Returns (response, outcome, upstream_status). upstream_status is 0 if the backend never answered."""
    outcome = "allowed"
    settings = request.app.state.settings
    try:
        result = await request.app.state.bucket.consume(client_id)
    except (redis_lib.RedisError, OSError) as exc:
        log.error("Redis unavailable, fail mode=%s: %s", settings.fail_mode, exc)
        # A recent cache is only a fallback during a Redis outage.
        view = request.app.state.policy.get(client_id)
        if view.state == State.BLOCKED:
            return blocked_response(view.state, settings.blocked_retry_after_s)
        if settings.fail_mode == "closed":
            return (JSONResponse({"error": "rate limiter unavailable"}, status_code=503,
                                 headers={"Retry-After": "5", "X-RateLimit-Consumed": "0"}), "rejected", 0)
        extra_headers = {"X-RateLimit-Status": "bypassed", "X-RateLimit-Consumed": "0"}
        outcome = "bypassed"
    else:
        if result.stale_restriction:
            return (JSONResponse({"error": "Restricted policy is stale; awaiting the worker."},
                                 status_code=503, headers={"Retry-After": "5", "X-RateLimit-Consumed": "0",
                                                           "X-Policy-State": result.state.name,
                                                           "X-Policy-Freshness": "stale"}), "rejected", 0)
        if result.state == State.BLOCKED:
            return blocked_response(result.state, settings.blocked_retry_after_s)
        extra_headers = policy_headers(result.state, path)
        extra_headers.update(rate_limit_headers(result))
        if not result.allowed:
            return (JSONResponse(
                {"error": "rate limit exceeded",
                 "retry_after_seconds": max(1, result.retry_after_s)},
                status_code=429, headers=extra_headers), "limited", 0)

    response, up_status = await forward(request, path, extra_headers)
    if up_status == 0:
        outcome = "bad_gateway"
    return response, outcome, up_status


async def forward(request: Request, path: str, extra_headers: dict[str, str]) -> tuple[Response, int]:
    fwd_headers = {k: v for k, v in request.headers.items() if k.lower() not in _HOP_BY_HOP | {"x-api-key", "x-admin-token", "x-forwarded-for"}}
    try:
        upstream = await request.app.state.http.request(
            request.method, f"/api/{path}", params=request.query_params,
            content=await request.body(), headers=fwd_headers)
    except httpx.HTTPError as exc:
        log.warning("Backend request failed: %s", type(exc).__name__)
        return JSONResponse({"error": "bad gateway"}, status_code=502, headers=extra_headers), 0

    # httpx has already decoded gzip/deflate bodies, so the Content-Encoding header must not be repeated.
    headers = {k: v for k, v in upstream.headers.items()
               if k.lower() not in _HOP_BY_HOP and k.lower() != "content-encoding"}
    headers.update(extra_headers)
    return Response(content=upstream.content, status_code=upstream.status_code,
                    headers=headers), upstream.status_code
