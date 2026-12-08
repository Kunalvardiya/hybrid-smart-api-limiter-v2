"""Short-lived health observations from each gateway process."""

import asyncio
import json

import httpx
import redis.asyncio as redis


async def backend_health(client: httpx.AsyncClient) -> str:
    try:
        response = await client.get("/healthz", timeout=1.0)
    except httpx.HTTPError:
        return "unreachable"
    return "ok" if response.is_success else "degraded"


def gateway_health_key(gateway_id: str) -> str:
    return f"gateway:health:{gateway_id}"


async def publish_gateway_health(state) -> None:
    while True:
        backend = await backend_health(state.http)
        try:
            await state.admin_redis.set(
                gateway_health_key(state.settings.gateway_id),
                json.dumps({"status": "ok", "backend": backend, "telemetry": state.telemetry.stats()}),
                ex=8,
            )
        except (redis.RedisError, OSError):
            pass  # The heartbeat expires when this gateway cannot reach Redis.
        await asyncio.sleep(2)
