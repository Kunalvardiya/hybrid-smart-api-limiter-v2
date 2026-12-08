"""Simulated checkout. Prices and order IDs are server-owned."""

import hashlib
import json
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from redis.exceptions import RedisError

from app.backend.catalog import PRODUCTS


class CheckoutRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request):
            try:
                return await handler(request)
            except RequestValidationError:
                # Validation responses must never echo customer fields or unexpected credentials.
                return JSONResponse({"detail": "Check the delivery fields, items and demo payment options."},
                                    status_code=422)
        return handle


router = APIRouter(prefix="/api/store", route_class=CheckoutRoute)
RequiredText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
STORE_ORDER = """
local prior = redis.call('HGET', KEYS[1], ARGV[1])
if prior then return prior end
if redis.call('HLEN', KEYS[1]) >= 100 then return '' end
redis.call('HSET', KEYS[1], ARGV[1], ARGV[2])
return ARGV[2]
"""


class CheckoutItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=32)
    quantity: int = Field(strict=True, ge=1, le=20)


class CheckoutInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attempt_id: UUID
    items: list[CheckoutItem] = Field(min_length=1, max_length=8)
    name: RequiredText
    email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")]
    address: RequiredText
    city: RequiredText
    postal_code: Annotated[str, StringConstraints(pattern=r"^[0-9]{6}$")]
    payment_method: Literal["upi", "card", "cod"]
    payment_result: Literal["success", "failure"]


def order_key(x_checkout_session: Annotated[str, Header(pattern=r"^judge-[0-9a-f]{32}$")]):
    return "orders:" + hashlib.sha256(x_checkout_session.encode()).hexdigest()


@router.post("/checkout", status_code=201)
async def checkout(payload: CheckoutInput, request: Request, key: Annotated[str, Depends(order_key)]):
    quantities = {item.id: item.quantity for item in payload.items}
    if len(quantities) != len(payload.items) or not quantities.keys() <= PRODUCTS.keys():
        raise HTTPException(422, "The bag contains invalid or duplicate items.")
    if payload.payment_method == "cod" and payload.payment_result == "failure":
        raise HTTPException(422, "Payment failure is available for simulated UPI and card.")
    # Keep retry identity without storing or hashing delivery details or any payment credentials.
    fingerprint = json.dumps([sorted(quantities.items()), payload.payment_method, payload.payment_result],
                             separators=(",", ":"))
    items = [{"id": sku, "name": PRODUCTS[sku]["name"], "quantity": quantity,
              "unit_price": PRODUCTS[sku]["price"]} for sku, quantity in quantities.items()]
    order = {
        "id": "DM-" + uuid4().hex[:16].upper(),
        "created_at": datetime.now(timezone.utc).isoformat(), "items": items,
        "total": sum(item["unit_price"] * item["quantity"] for item in items),
        "payment_method": payload.payment_method,
        "payment_status": "due_on_delivery" if payload.payment_method == "cod" else "simulated_paid",
    }
    try:
        redis = request.app.state.checkout_redis
        existing = await redis.hget(key, str(payload.attempt_id))
        if existing is None:
            if payload.payment_result == "failure":
                raise HTTPException(402, "Simulated payment declined. No order was placed.")
            existing = await redis.eval(STORE_ORDER, 1, key, str(payload.attempt_id),
                                        json.dumps({"fingerprint": fingerprint, "order": order}))
    except (RedisError, OSError):
        raise HTTPException(503, "Order storage is unavailable. Retry this order when it recovers.") from None
    if not existing:
        raise HTTPException(409, "This demo session has reached its order limit.")
    stored = json.loads(existing)
    if stored["fingerprint"] != fingerprint:
        raise HTTPException(409, "This attempt already placed a different order. Review your recent orders.")
    return stored["order"]


@router.get("/orders")
async def orders(request: Request, key: Annotated[str, Depends(order_key)]):
    try:
        rows = await request.app.state.checkout_redis.hvals(key)
    except (RedisError, OSError):
        raise HTTPException(503, "Order history is unavailable.") from None
    records = [json.loads(row)["order"] for row in rows]
    return {"orders": sorted(records, key=lambda record: record["created_at"], reverse=True)}
