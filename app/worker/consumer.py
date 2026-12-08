"""Redis Streams consumer: feeds telemetry to the engines and stores the results.

Delivery model: policy writes are monotonic and retryable. A delivered batch is
acknowledged after its policy outbox is flushed. In-memory rolling windows still
need a full observation span after a restart.

Redis output
  policy:{client}   hash    latest record: score, D, B, F, C, baseline, status, notes,
                            plus state, state_since, multiplier, state_reason
  policy:enforced   hash    client -> "STATE:multiplier:updated_ms" for non-NORMAL clients
                            (this is what the gateway reads)
  policy:events     stream  one entry per state change, with the reason
  risk:log          stream  capped history of score records for clients with traffic
  worker:heartbeat  hash    liveness + counters for the dashboard (expires after 30 s)
"""
import asyncio
import json
import logging
import time
from collections.abc import Callable

import redis.asyncio as redis

from app.common.keys import CONSUMER_GROUP, RISK_LOG_STREAM, TELEMETRY_STREAM, policy_key
from app.policy.engine import PolicyEngine
from app.policy.machine import Decision
from app.policy.params import PolicyParams, State
from app.policy.store import ENFORCED_HASH, POLICY_EVENTS_STREAM
from app.worker.engine import BehaviourEngine, ScoreRecord
from app.worker.params import ScoringParams

log = logging.getLogger("worker")
HEARTBEAT_KEY = "worker:heartbeat"

# One Redis command publishes the snapshot, enforcement decision and related history.
# The evaluated window guards both a lost-reply retry and a stale/replayed decision.
_WRITE_POLICY = """
local fields = cjson.decode(ARGV[2])
local previous = tonumber(redis.call('HGET', KEYS[1], 'win'))
if previous and previous >= tonumber(fields.win) then
  return 0
end
local function flat(mapping)
  local args = {}
  for key, value in pairs(mapping) do
    args[#args + 1], args[#args + 2] = key, value
  end
  return args
end
redis.call('HSET', KEYS[1], unpack(flat(fields)))
if fields.state == 'NORMAL' then
  redis.call('HDEL', KEYS[2], ARGV[1])
else
  local t = redis.call('TIME')
  local updated = t[1] * 1000 + math.floor(t[2] / 1000)
  redis.call('HSET', KEYS[2], ARGV[1], fields.state .. ':' .. fields.multiplier .. ':' .. updated)
end
for i = 3, 4 do
  if ARGV[i] ~= '' then
    redis.call('XADD', KEYS[i], 'MAXLEN', '~', ARGV[5], '*', unpack(flat(cjson.decode(ARGV[i]))))
  end
end
return 1
"""


class BehaviourWorker:
    def __init__(self, client: redis.Redis, params: ScoringParams | None = None,
                 policy_params: PolicyParams | None = None, *,
                 stream: str = TELEMETRY_STREAM, group: str = CONSUMER_GROUP,
                 consumer: str = "worker-1", batch: int = 500, log_maxlen: int = 50_000,
                 clock: Callable[[], float] = time.time):
        self.r = client
        self.engine = BehaviourEngine(params)
        self.policy = PolicyEngine(policy_params)
        self.engine.keep_alive = self.policy.pinned
        self.stream, self.group, self.consumer = stream, group, consumer
        self.batch, self.log_maxlen, self.clock = batch, log_maxlen, clock
        self._outbox: dict[str, tuple[ScoreRecord, Decision]] = {}
        self._events_outbox: list[tuple[ScoreRecord, Decision]] = []
        self._write_policy = client.register_script(_WRITE_POLICY)
        self._unhandled: list = []
        self._ack_pending: list[str] = []
        self._stop = asyncio.Event()
        self.processed = 0                 # telemetry events consumed since this worker started
        self._last_beat = 0.0

    async def setup(self) -> None:
        try:
            await self.r.xgroup_create(self.stream, self.group, id="0", mkstream=True)
        except redis.ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise
        await self._restore_enforced()
        # Re-read anything this consumer received but never acknowledged.
        await self._finish_batch()
        while await self._read("0", block=None):
            await self._finish_batch()

    async def _restore_enforced(self) -> None:
        """After a restart, resume enforcement for clients that were not NORMAL."""
        for client in await self.r.hkeys(ENFORCED_HASH):
            state_s, since, baseline, obs, win = await self.r.hmget(
                policy_key(client), "state", "state_since", "baseline", "obs_count", "win")
            try:
                self.policy.restore(client, State[state_s], int(since))
                self.engine.seed_client(client, float(baseline) if baseline else None, int(obs or 0),
                                        int(win) if win is not None else None)
            except (KeyError, TypeError, ValueError):
                log.warning("could not restore policy for %s; leaving it NORMAL", client)

    async def _read(self, start_id: str, block: int | None) -> int:
        resp = await self.r.xreadgroup(self.group, self.consumer, {self.stream: start_id},
                                       count=self.batch, block=block)
        if not resp:
            return 0
        entries = resp[0][1]
        if not entries:
            return 0
        self._unhandled = entries
        await self._ingest_batch()
        return len(entries)

    async def _ingest_batch(self) -> None:
        if self._unhandled:
            await self._handle(self._unhandled)
            self._ack_pending.extend(entry_id for entry_id, _ in self._unhandled)
            self._unhandled = []

    async def _finish_batch(self) -> None:
        await self._ingest_batch()
        await self.flush_outbox()
        if self._ack_pending:
            await self.r.xack(self.stream, self.group, *self._ack_pending)
            self._ack_pending.clear()

    async def _handle(self, entries: list) -> None:
        events = [fields for _id, fields in entries]
        wins = [int(e["win"]) for e in events
                if e.get("type") in ("req", "tick") and str(e.get("win", "")).isdigit()]
        if wins:
            self.engine.begin_observation(min(wins))
        await self._seed_new_clients(events)
        for e in events:
            self.engine.ingest(e)
        self.engine.advance(self._decide)

    def _decide(self, rec: ScoreRecord) -> None:
        decision = self.policy.apply(rec)
        self._outbox[rec.client] = (rec, decision)
        if decision.changed:
            self._events_outbox.append((rec, decision))

    async def _seed_new_clients(self, events: list[dict]) -> None:
        new = {e["client"] for e in events
               if e.get("type") == "req" and "client" in e and e["client"] not in self.engine.clients}
        if not new:
            return
        async with self.r.pipeline(transaction=False) as pipe:
            for c in new:
                pipe.hmget(policy_key(c), "baseline", "obs_count", "win")
            rows = await pipe.execute()
        for c, (baseline, obs, win) in zip(new, rows):
            try:
                self.engine.seed_client(c, float(baseline) if baseline else None, int(obs or 0),
                                        int(win) if win is not None else None)
            except ValueError:
                pass

    async def flush_outbox(self) -> None:
        if not self._outbox and not self._events_outbox:
            return
        records = {(rec.client, rec.win): (rec, decision) for rec, decision in self._events_outbox}
        records.update({(rec.client, rec.win): (rec, decision) for rec, decision in self._outbox.values()})
        async with self.r.pipeline(transaction=False) as pipe:
            for key in sorted(records):
                rec, decision = records[key]
                fields = rec.to_fields()
                fields.update(state=decision.state.name, state_since=str(decision.since_win),
                              multiplier=f"{self.policy.p.multiplier(decision.state):g}",
                              state_reason=decision.reason)
                event = ""
                if decision.changed:
                    fields["last_transition"] = f"{decision.previous.name}->{decision.state.name}: {decision.reason}"
                    event = json.dumps({
                        "client": rec.client, "from": decision.previous.name, "to": decision.state.name,
                        "win": str(rec.win), "reason": decision.reason,
                        **{f: fields.get(f, "") for f in ("score", "D", "B", "F", "C")},
                    })
                risk = json.dumps({"client": rec.client, **rec.to_fields()}) if (
                    rec.n_requests > 0 and rec.status != "incomplete"
                ) else ""
                await self._write_policy(
                    keys=[policy_key(rec.client), ENFORCED_HASH, POLICY_EVENTS_STREAM, RISK_LOG_STREAM],
                    args=[rec.client, json.dumps(fields), event, risk, self.log_maxlen], client=pipe,
                )
            written = await pipe.execute()
        for key, persisted in zip(sorted(records), written):
            rec, decision = records[key]
            if persisted and decision.changed:
                log.info("policy %s: %s -> %s (%s)", rec.client, decision.previous.name,
                         decision.state.name, decision.reason)
        self._outbox.clear()
        self._events_outbox.clear()

    async def heartbeat(self) -> None:
        """Tell dashboards the worker is alive. Best effort, at most once a second; expires after 30 s."""
        now = self.clock()
        if now - self._last_beat < 1.0:
            return
        self._last_beat = now
        e = self.engine
        try:
            async with self.r.pipeline(transaction=False) as pipe:
                pipe.hset(HEARTBEAT_KEY, mapping={
                    "ts_ms": int(now * 1000), "processed": self.processed,
                    "clients_tracked": len(e.clients), "closed_win": "" if e.closed is None else e.closed,
                    "late_events": e.late_events, "bad_events": e.bad_events,
                    "outbox": len(self._outbox)})
                pipe.pexpire(HEARTBEAT_KEY, 30_000)
                await pipe.execute()
        except (redis.RedisError, OSError):
            pass                                   # health reporting must never break processing

    async def process_once(self, block_ms: int | None = 1000) -> int:
        if self._unhandled or self._ack_pending:
            await self._finish_batch()
        n = await self._read(">", block_ms)
        self.processed += n
        await self._finish_batch()
        await self.heartbeat()
        return n

    async def run(self) -> None:
        while True:
            try:
                await self.setup()
                break
            except (redis.RedisError, OSError) as exc:
                log.warning("worker setup failed: %s", exc)
                await asyncio.sleep(1)
        log.info("behaviour worker started")
        while not self._stop.is_set():
            try:
                await self.process_once()
            except (redis.RedisError, OSError) as exc:
                log.warning("redis error in worker loop (will retry): %s", exc)
                await asyncio.sleep(1)

    def stop(self) -> None:
        self._stop.set()
