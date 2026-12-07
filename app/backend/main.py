"""Demo protected API that sits behind the gateway.

The /api/fail/{code} endpoint lets tests and Locust produce 4xx/5xx
responses on demand, which feeds the failure-rate feature (F) later.
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException

from app.backend.catalog import router as catalog_router
from app.backend.checkout import router as checkout_router
from app.common.redis_client import close_redis, create_redis
from app.config import load_settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.checkout_redis = create_redis(load_settings())
    try:
        yield
    finally:
        await close_redis(app.state.checkout_redis)


app = FastAPI(title="Protected Demo API", lifespan=lifespan)
app.include_router(catalog_router)
app.include_router(checkout_router)
protected_requests = 0


@app.middleware("http")
async def tally_protected_requests(request, call_next):
    global protected_requests
    if not request.url.path.startswith("/api/"):
        return await call_next(request)
    protected_requests += 1
    receipt = protected_requests
    response = await call_next(request)
    response.headers["X-Backend-Receipt"] = str(receipt)
    return response


@app.get("/internal/metrics")
async def metrics():
    return {"protected_requests": protected_requests}



@app.get("/healthz")
async def healthz():
    return {"status": "ok"}


@app.get("/api/ping")
async def ping():
    return {"message": "pong"}


@app.get("/api/items/{item_id}")
async def get_item(item_id: int):
    return {"id": item_id, "name": f"item-{item_id}"}


@app.get("/api/users/{user_id}")
async def get_user(user_id: int):
    return {"id": user_id, "name": f"user-{user_id}"}


@app.get("/api/orders")
async def list_orders():
    return {"orders": []}


@app.get("/api/search")
async def search(q: str = ""):
    return {"query": q, "results": []}


@app.get("/api/fail/{code}")
async def fail(code: int):
    if not 400 <= code <= 599:
        raise HTTPException(status_code=400, detail="code must be 400-599")
    raise HTTPException(status_code=code, detail="intentional failure")
