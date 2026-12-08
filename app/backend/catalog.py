"""Fictional merchandise and profiles for the judge storefront."""

from fastapi import APIRouter, HTTPException, Query

router = APIRouter(prefix="/api/store")

PRODUCTS = {
    "daypack": dict(name="Daybreak Pack", category="Carry", price=4200, art="pack",
                    description="A compact everyday pack with a padded sleeve and an easy-access front pocket."),
    "bottle": dict(name="Stillwater Flask", category="Drinkware", price=1800, art="bottle",
                   description="A slim insulated flask with a screw top for coffee, tea or water on the move."),
    "notebook": dict(name="Field Notes Set", category="Stationery", price=950, art="notes",
                     description="Three pocket notebooks with grid pages for lists, sketches and field notes."),
    "cap": dict(name="Sunday Cap", category="Wear", price=1450, art="cap",
                description="A soft cotton cap with an adjustable strap and a gently curved brim."),
}
PRODUCTS.update({
    "market-tote": dict(name="Market Tote", category="Carry", price=1250, art="pack", description="Heavy canvas with a roomy gusset and an inside key pocket."),
    "trail-mug": dict(name="Trail Mug", category="Drinkware", price=990, art="bottle", description="A double-wall steel mug with a lid for early starts."),
    "studio-journal": dict(name="Studio Journal", category="Stationery", price=820, art="notes", description="A clothbound journal with heavyweight blank pages."),
    "ridge-cap": dict(name="Ridge Cap", category="Wear", price=1150, art="cap", description="A low-profile twill cap with a soft adjustable strap."),
})
OFFERS = {"market-tote": 1600, "trail-mug": 1290, "studio-journal": 1050}

PROFILES = {
    "maya": {"name": "Maya Rao", "city": "Pune", "interests": ["Weekend hikes", "Analog photography"]},
    "dev": {"name": "Dev Shah", "city": "Jaipur", "interests": ["Sketching", "Cycling"]},
}


@router.get("/catalog")
async def catalog(q: str = Query("", max_length=80), category: str = Query("", max_length=32), deals: bool = False):
    term = q.strip().casefold()
    return {"query": q, "categories": sorted({p["category"] for p in PRODUCTS.values()}), "products": [
        {"id": product_id, **product, "image_url": f"/demo/products/{product_id}.jpg", "original_price": OFFERS.get(product_id)}
        for product_id, product in PRODUCTS.items()
        if (not category or product["category"] == category) and (not deals or product_id in OFFERS)
        and term in " ".join((product["name"], product["category"], product["description"])).casefold()
    ]}


@router.get("/products/{product_id}")
async def product_detail(product_id: str):
    product = PRODUCTS.get(product_id)
    if product is None:
        raise HTTPException(404, "Product not found")
    return {"id": product_id, **product, "image_url": f"/demo/products/{product_id}.jpg", "original_price": OFFERS.get(product_id)}


@router.get("/profiles/{profile_id}")
async def profile_detail(profile_id: str):
    profile = PROFILES.get(profile_id)
    if profile is None:
        raise HTTPException(404, "Profile not found")
    return {"id": profile_id, **profile, "orders": [
        {"reference": "DM-1042", "product": "Field Notes Set", "status": "Delivered"}
    ] if profile_id == "maya" else []}


@router.get("/status")
async def service_status():
    return {"status": "ok"}
