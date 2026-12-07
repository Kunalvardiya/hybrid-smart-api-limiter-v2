import asyncio
import time

import fakeredis

from app.common.keys import bucket_key, policy_key
from app.gateway.token_bucket import TokenBucket
from app.policy.machine import Decision
from app.policy.params import State
from app.policy.store import ENFORCED_HASH, POLICY_EVENTS_STREAM, format_enforced
from app.worker.consumer import BehaviourWorker
from app.worker.engine import ScoreRecord


async def test_two_redis_connections_enforce_one_bucket_and_immediate_policy_changes():
    server = fakeredis.FakeServer()
    async with (
        fakeredis.FakeAsyncRedis(server=server, decode_responses=True) as r1,
        fakeredis.FakeAsyncRedis(server=server, decode_responses=True) as r2,
    ):
        a, b = (TokenBucket(r, 20, 10, policy_max_age_s=120) for r in (r1, r2))
        client = "key:abcdefghijklmnop"
        now = int(time.time() * 1000)
        results = await asyncio.gather(*[bucket.consume(client, now_ms=now) for bucket in (a, b) * 20])
        assert sum(result.allowed for result in results) == 20

        await r1.hset(ENFORCED_HASH, client, format_enforced(State.THROTTLED, .25, now))
        results = await asyncio.gather(a.consume(client, now_ms=now + 1000), b.consume(client, now_ms=now + 1000))
        assert all(result.state == State.THROTTLED and result.limit == 5 for result in results)
        assert sorted(result.remaining for result in results) == [0, 1]  # 2.5 tokens refilled

        await r2.hset(bucket_key(client), mapping={"tokens": 5, "ts": now + 1000})
        bucket_before = await r1.hgetall(bucket_key(client))
        await r2.hset(ENFORCED_HASH, client, format_enforced(State.BLOCKED, 0, now))
        blocked = await asyncio.gather(a.consume(client), b.consume(client))
        assert all(not result.allowed and result.state == State.BLOCKED for result in blocked)
        assert await r1.hgetall(bucket_key(client)) == bucket_before

        await r1.hdel(ENFORCED_HASH, client)
        assert (await b.consume(client)).state == State.NORMAL


async def test_policy_commit_discards_retried_and_older_evaluations():
    async with fakeredis.FakeAsyncRedis(decode_responses=True) as r:
        worker = BehaviourWorker(r)
        client = "ip:192.0.2.20"
        newer = ScoreRecord(client, 40, "scored", 75.0, 1., 1., 0., 1.)
        decision = Decision(State.BLOCKED, State.THROTTLED, 40, "concentrated burst")
        older = ScoreRecord(client, 39, "scored", 0.0, 0., 0., 0., 0.)
        stale = Decision(State.NORMAL, State.MONITORED, 39, "stale recovery")
        for pair in ((newer, decision), (newer, decision), (older, stale)):
            worker._outbox[client] = pair
            await worker.flush_outbox()

        assert await r.hget(policy_key(client), "state") == "BLOCKED"
        assert (await r.hget(ENFORCED_HASH, client)).startswith("BLOCKED:")
        assert [fields["to"] for _, fields in await r.xrange(POLICY_EVENTS_STREAM)] == ["BLOCKED"]
