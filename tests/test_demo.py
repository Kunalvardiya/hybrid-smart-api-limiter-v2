"""The storefront uses the protected gateway, including its real Lua bucket."""

import hashlib

import fakeredis
import pytest

from app.common.keys import TELEMETRY_STREAM, bucket_key
from app.policy.params import State
from tests.test_gateway_policy import make_client, set_policy, wait_until

KEY = {"X-API-Key": "judge-test"}
CLIENT = "key:" + hashlib.sha256(b"judge-test").hexdigest()[:16]
STATUS = "/api/store/status"


def test_demo_shell_uses_local_assets_and_does_not_make_a_protected_request(monkeypatch):
    server = fakeredis.FakeServer()
    redis = fakeredis.FakeRedis(server=server)
    with make_client(monkeypatch, server) as client:
        page = client.get("/demo", headers=KEY)
        script = client.get("/demo/store.js", headers=KEY)
        style = client.get("/demo/store.css", headers=KEY)
        assert client.get("/dashboard").status_code == 200
    assert page.status_code == script.status_code == style.status_code == 200
    assert 'src="/demo/store.js"' in page.text
    assert 'href="/demo/store.css"' in page.text
    assert "default-src 'self'" in page.headers["Content-Security-Policy"]
    assert "/api/fail/" not in script.text and "/admin/" not in script.text
    assert not redis.exists(bucket_key(CLIENT))
    assert redis.xlen(TELEMETRY_STREAM) == 0


@pytest.mark.parametrize(("path", "check"), [
    ("/api/store/catalog", lambda data: len(data["products"]) == 8),
    ("/api/store/catalog?q=FLASK", lambda data: [p["id"] for p in data["products"]] == ["bottle"]),
    ("/api/store/catalog?q=unmatched", lambda data: data["products"] == []),
    ("/api/store/products/daypack", lambda data: data["name"] == "Daybreak Pack"),
    ("/api/store/profiles/maya", lambda data: data["name"] == "Maya Rao"),
    (STATUS, lambda data: data == {"status": "ok"}),
])
def test_each_store_operation_spends_a_token_and_emits_gateway_telemetry(monkeypatch, path, check):
    server = fakeredis.FakeServer()
    redis = fakeredis.FakeRedis(server=server, decode_responses=True)
    with make_client(monkeypatch, server) as client:
        response = client.get(path, headers=KEY)
        assert response.status_code == 200 and check(response.json())
        assert response.headers["X-Policy-State"] == "NORMAL"
        assert response.headers["X-RateLimit-Remaining"] == "7"
        assert redis.exists(bucket_key(CLIENT))
        assert wait_until(lambda: redis.xlen(TELEMETRY_STREAM) == 1)
    event = redis.xrange(TELEMETRY_STREAM)[0][1]
    assert event["client"] == CLIENT
    assert event["status"] == event["up_status"] == "200"
    assert event["outcome"] == "allowed"


@pytest.mark.parametrize(("blocked", "outcome", "policy"), [
    (False, "limited", "NORMAL"),
    (True, "blocked", "BLOCKED"),
])
def test_storefront_distinguishes_empty_bucket_from_policy_block(monkeypatch, blocked, outcome, policy):
    server = fakeredis.FakeServer()
    redis = fakeredis.FakeRedis(server=server, decode_responses=True)
    if blocked:
        set_policy(server, CLIENT, State.BLOCKED, 0)
    with make_client(monkeypatch, server, capacity=1) as client:
        if not blocked:
            assert client.get(STATUS, headers=KEY).status_code == 200
        response = client.get(STATUS, headers=KEY)
        assert response.status_code == 429
        assert response.headers["X-Policy-State"] == policy
        assert int(response.headers["Retry-After"]) >= 1
        assert response.headers.get("X-RateLimit-Remaining") == (None if blocked else "0")
        assert bool(redis.exists(bucket_key(CLIENT))) != blocked
        expected_events = 1 if blocked else 2
        assert wait_until(lambda: redis.xlen(TELEMETRY_STREAM) == expected_events)
    event = redis.xrange(TELEMETRY_STREAM)[-1][1]
    assert event["outcome"] == outcome and event["up_status"] == "0"


def test_multipage_storefront_and_deals_filter(monkeypatch):
    server = fakeredis.FakeServer()
    with make_client(monkeypatch, server) as client:
        for page in ("shop", "deals", "account", "bag", "security", "history", "help", "product/daypack"):
            assert client.get(f"/demo/{page}").status_code == 200
        assert client.get("/demo/missing").status_code == 404
        result = client.get("/api/store/catalog?deals=true&category=Carry", headers=KEY)
        assert [p["id"] for p in result.json()["products"]] == ["market-tote"]
        profile = client.get("/api/store/profiles/maya", headers=KEY)
        assert profile.json()["orders"][0]["status"] == "Delivered"


def test_checkout_routes_use_real_gateway_and_simulated_store(monkeypatch):
    from app.backend.main import app as backend

    server = fakeredis.FakeServer()
    monkeypatch.setattr(backend.state, "checkout_redis",
                        fakeredis.FakeAsyncRedis(server=server, decode_responses=True), raising=False)
    identity = {**KEY, "X-Checkout-Session": "judge-" + "a" * 32}
    other = {**KEY, "X-Checkout-Session": "judge-" + "b" * 32}
    payload = {
        "attempt_id": "01010101-0101-4101-8101-010101010101",
        "items": [{"id": "daypack", "quantity": 2}], "name": "Demo Customer",
        "email": "demo@example.test", "address": "Example Road", "city": "Pune",
        "postal_code": "411001", "payment_method": "upi", "payment_result": "failure",
    }
    with make_client(monkeypatch, server, capacity=20) as client:
        assert client.get("/demo/checkout").status_code == 200
        declined = client.post("/api/store/checkout", headers=identity, json=payload)
        assert declined.status_code == 402
        assert declined.headers["X-RateLimit-Consumed"] == "1"
        assert client.get("/api/store/orders", headers=identity).json()["orders"] == []
        payload["payment_result"] = "success"
        placed = client.post("/api/store/checkout", headers=identity, json=payload)
        assert placed.status_code == 201 and placed.headers["X-Backend-Receipt"]
        order = placed.json()
        assert order["total"] == 8400 and order["id"].startswith("DM-")
        assert client.post("/api/store/checkout", headers=identity, json=payload).json() == order
        mismatch = client.post("/api/store/checkout", headers=identity, json={
            **payload, "items": [{"id": "daypack", "quantity": 1}],
        })
        assert mismatch.status_code == 409
        assert client.get("/api/store/orders", headers=identity).json() == {"orders": [order]}
        assert client.get("/api/store/orders", headers=other).json() == {"orders": []}
        unsafe = client.post("/api/store/checkout", headers=identity, json={**payload, "card_pin": "private-demo-value"})
        assert unsafe.status_code == 422 and "private-demo-value" not in unsafe.text
        for number, method, payment_status in [(2, "card", "simulated_paid"), (3, "cod", "due_on_delivery")]:
            response = client.post("/api/store/checkout", headers=identity, json={
                **payload, "attempt_id": f"01010101-0101-4101-8101-01010101010{number}",
                "payment_method": method,
            })
            assert response.status_code == 201 and response.json()["payment_status"] == payment_status


def test_live_snapshot_leaves_bucket_and_scoring_stream_untouched(monkeypatch):
    server = fakeredis.FakeServer()
    redis = fakeredis.FakeRedis(server=server, decode_responses=True)
    url = "/api/store/limits/snapshot"
    with make_client(monkeypatch, server, capacity=1) as client:
        first = client.get(url, headers=KEY)
        assert first.json()["available"] == 1
        assert first.json()["token_cost"] == 1
        assert not redis.exists(bucket_key(CLIENT))
        assert client.get(STATUS, headers=KEY).headers["X-RateLimit-Consumed"] == "1"
        assert client.get(STATUS, headers=KEY).headers["X-RateLimit-Consumed"] == "0"
        assert wait_until(lambda: redis.xlen(TELEMETRY_STREAM) == 2)
        before = redis.hgetall(bucket_key(CLIENT))
        snapshot = client.get(url, headers=KEY).json()
        assert snapshot["available"] == 0
        assert snapshot["counts"] == dict(accepted=1, rejected=1, limited=1, throttled=0, blocked=0)
        assert before == redis.hgetall(bucket_key(CLIENT))
        assert redis.xlen(TELEMETRY_STREAM) == 2
        set_policy(server, CLIENT, State.BLOCKED, 0)
        blocked = client.get(url, headers=KEY).json()
        assert (blocked["policy"], blocked["available"]) == ("BLOCKED", 0)
        assert before == redis.hgetall(bucket_key(CLIENT))


def test_catalogue_photos_are_distinct_and_served_by_gateway(monkeypatch):
    with make_client(monkeypatch, fakeredis.FakeServer()) as client:
        products = client.get("/api/store/catalog", headers=KEY).json()["products"]
        photos = [client.get(product["image_url"]) for product in products]
        assert all(photo.status_code == 200 and photo.headers["content-type"] == "image/jpeg"
                   and photo.content.startswith(b"\xff\xd8") for photo in photos)
        assert len({hashlib.sha256(photo.content).digest() for photo in photos}) == len(products)
