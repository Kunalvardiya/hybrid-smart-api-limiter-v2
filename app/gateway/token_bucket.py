"""Deterministic token-bucket limiter backed by Redis.

How it works (beginner version):
  * Every client owns a "bucket" that holds up to `capacity` tokens.
  * Tokens drip back in at `refill_per_sec` tokens per second.
  * Each request spends `cost` tokens. If the bucket has enough, the request is
    allowed; otherwise it is rejected and we tell the client how long to wait.

Why a Lua script: "read tokens -> compute -> write tokens" must happen as one
indivisible step. Redis runs a Lua script without interleaving other commands,
so two simultaneous requests can never spend the same token.

Time comes from the Redis server clock (TIME), so several gateway instances
share one clock and never disagree because of local clock drift.
"""
from dataclasses import dataclass

import redis.asyncio as redis

from app.common.keys import bucket_key
from app.policy.params import State
from app.policy.store import ENFORCED_HASH

# Optional second key enables authoritative policy enforcement in the same operation.
_LUA = """
local cap  = tonumber(ARGV[1])
local rate = tonumber(ARGV[2])
local cost = tonumber(ARGV[3])
local t = redis.call('TIME')
local redis_now = t[1] * 1000 + math.floor(t[2] / 1000)
local now = tonumber(ARGV[4]) or redis_now
local state = 'NORMAL'

if KEYS[2] then
  local raw = redis.call('HGET', KEYS[2], ARGV[5])
  if raw then
    local name, scale, updated = string.match(raw, '^([A-Z]+):([^:]+):(%d+)$')
    scale, updated = tonumber(scale), tonumber(updated)
    if updated and redis_now - updated > tonumber(ARGV[6]) and ARGV[8] == '1'
        and ((name == 'BLOCKED' and scale == 0)
          or (name == 'THROTTLED' and scale and scale > 0 and scale <= 1)) then
      return {0, 0, 5000, 0, 0, name, "0", 1}
    end
    if updated and redis_now - updated <= tonumber(ARGV[6]) then
      if name == 'BLOCKED' and scale == 0 then
        return {0, 0, 0, 0, 0, name, "0"}
      elseif name == 'THROTTLED' and scale and scale > 0 and scale <= 1 then
        state = name
        cap, rate = math.max(1, math.floor(cap * scale)), rate * scale
      elseif name == 'MONITORED' and scale == 1 then
        state = name
      end
    end
  end
end

local data   = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(data[1])
local ts     = tonumber(data[2])
if tokens == nil or ts == nil then
  tokens = cap
  ts = now
end

-- A backward clock step must never move the refill baseline backward.
now = math.max(now, ts)
local elapsed = now - ts
tokens = math.min(cap, tokens + elapsed * rate / 1000)

if ARGV[7] == 'peek' then
  return {0, math.floor(tokens), 0, 0, cap, state, tostring(rate)}
end

local allowed = 0
local retry_ms = 0
if tokens >= cost then
  tokens = tokens - cost
  allowed = 1
else
  retry_ms = math.ceil((cost - tokens) / rate * 1000)
end

redis.call('HSET', KEYS[1], 'tokens', tostring(tokens), 'ts', tostring(now))
-- Idle buckets expire; an expired bucket is equivalent to a full one.
redis.call('PEXPIRE', KEYS[1], math.ceil(cap / rate * 1000) * 2 + 1000)

local full_ms = math.ceil((cap - tokens) / rate * 1000)
return {allowed, math.floor(tokens), retry_ms, full_ms, cap, state, tostring(rate)}
"""


@dataclass(frozen=True)
class BucketResult:
    allowed: bool
    limit: int              # bucket capacity
    remaining: int          # whole tokens left after this request
    retry_after_s: int      # seconds to wait before retrying (0 if allowed)
    reset_s: int            # seconds until the bucket is full again
    state: State = State.NORMAL
    refill_per_sec: float = 0
    stale_restriction: bool = False


class TokenBucket:
    def __init__(self, client: redis.Redis, capacity: int, refill_per_sec: float,
                 *, policy_max_age_s: float | None = None, reject_stale_restrictions: bool = False):
        if capacity < 1:
            raise ValueError("capacity must be >= 1")
        if refill_per_sec <= 0:
            raise ValueError("refill_per_sec must be > 0")
        self._capacity = capacity
        self._rate = refill_per_sec
        self._policy_max_age_s = policy_max_age_s
        self._reject_stale_restrictions = reject_stale_restrictions
        self._script = client.register_script(_LUA)

    @property
    def capacity(self) -> int:
        return self._capacity

    async def consume(self, client_id: str, cost: int = 1, now_ms: int | None = None,
                      multiplier: float = 1.0) -> BucketResult:
        """Try to spend `cost` tokens. Raises redis.RedisError if Redis is unavailable.

        `multiplier` (0 < m <= 1) scales capacity and refill rate: this is how a
        THROTTLED client gets a smaller bucket. The effective capacity is never below 1.
        `now_ms` overrides the Redis clock; it exists so tests can control time.
        """
        if not 0 < multiplier <= 1:
            raise ValueError("multiplier must be in (0, 1]")
        return await self._evaluate(client_id, cost, now_ms, multiplier)

    async def snapshot(self, client_id: str) -> BucketResult:
        """Read the effective budget without spending tokens or creating a bucket."""
        return await self._evaluate(client_id, 1, None, 1, peek=True)

    async def _evaluate(self, client_id: str, cost: int, now_ms: int | None,
                        multiplier: float, *, peek: bool = False) -> BucketResult:
        keys = [bucket_key(client_id)]
        args = [max(1, int(self._capacity * multiplier)), self._rate * multiplier, cost,
                "" if now_ms is None else now_ms]
        if self._policy_max_age_s is not None:
            keys.append(ENFORCED_HASH)
        args.extend((client_id, int((self._policy_max_age_s or 0) * 1000),
                     "peek" if peek else "consume", int(self._reject_stale_restrictions)))
        allowed, remaining, retry_ms, full_ms, capacity, state, refill, *degraded = await self._script(keys=keys, args=args)
        return BucketResult(
            allowed=bool(allowed),
            limit=capacity,
            remaining=int(remaining),
            retry_after_s=-(-int(retry_ms) // 1000),   # ceil to whole seconds
            reset_s=-(-int(full_ms) // 1000),
            state=State[state], refill_per_sec=float(refill), stale_restriction=bool(degraded),
        )
