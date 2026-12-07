"""Regression tests for the optional stale-restriction fail-closed guard."""
import fakeredis
import pytest

from app.policy.params import State
from tests.test_gateway_policy import CLIENT, KEY, make_client, set_policy


@pytest.mark.parametrize(("state", "scale"), [(State.BLOCKED, 0), (State.THROTTLED, .25)])
def test_stale_restriction_never_reaches_backend_and_recovers(monkeypatch, state, scale):
    server = fakeredis.FakeServer()
    monkeypatch.setenv("POLICY_REJECT_STALE_RESTRICTIONS", "1")
    set_policy(server, CLIENT, state, scale, age_ms=121_000)
    with make_client(monkeypatch, server) as client:
        denied = client.get("/api/store/status", headers=KEY)
        assert denied.status_code == 503
        assert denied.headers["X-Policy-Freshness"] == "stale"
        assert denied.headers["X-Upstream-Status"] == "0"
        assert "X-Backend-Receipt" not in denied.headers
        assert client.get("/api/store/limits/snapshot", headers=KEY).status_code == 503
        assert client.get("/api/store/status", headers={"X-API-Key": "unrelated"}).status_code == 200
        set_policy(server, CLIENT, state, scale)
        fresh = client.get("/api/store/status", headers=KEY)
        assert fresh.status_code == (429 if state == State.BLOCKED else 200)
        assert fresh.headers["X-Policy-State"] == state.name
