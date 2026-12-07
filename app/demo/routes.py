"""Serve the local storefront shell and its assets from the gateway."""

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

router = APIRouter(include_in_schema=False)
STATIC = Path(__file__).parent / "static"


@router.get("/demo/store.css")
async def stylesheet():
    return FileResponse(STATIC / "store.css", media_type="text/css")


@router.get("/demo/store.js")
async def script():
    return FileResponse(STATIC / "store.js", media_type="text/javascript")


@router.get("/demo/daymark-editorial.jpg")
async def hero_image():
    return FileResponse(STATIC / "daymark-editorial.jpg", media_type="image/jpeg")


@router.get("/demo/products/{name}.jpg")
async def product_image(name: str):
    photo = STATIC / "products" / f"{name}.jpg"
    if not photo.is_file():
        raise HTTPException(404)
    return FileResponse(photo, media_type="image/jpeg")


PAGES = {"shop", "deals", "account", "bag", "checkout", "confirmation", "security", "history", "help"}


@router.get("/demo")
@router.get("/demo/product/{product}")
@router.get("/demo/{page}")
async def storefront(page: str = "", product: str = ""):
    if page and page not in PAGES:
        raise HTTPException(404)

    return FileResponse(STATIC / "index.html", headers={
        "Content-Security-Policy": "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        "X-Content-Type-Options": "nosniff",
    })
