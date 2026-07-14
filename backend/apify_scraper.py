"""Scraper über Apify (mobile.de). Liefert ALLE Bilder + volle Daten pro Fahrzeug."""
import os
import re
import logging
import httpx

logger = logging.getLogger(__name__)

APIFY_TOKEN = os.environ.get("APIFY_TOKEN", "")
APIFY_ACTOR = os.environ.get("APIFY_ACTOR", "3x1t~mobile-de-scraper-ppr")
SELLER_URL = os.environ.get(
    "APIFY_SELLER_URL",
    "https://suchen.mobile.de/fahrzeuge/search.html?dam=false&isSearchRequest=true&sid=35340088",
)
MAX_ITEMS = int(os.environ.get("APIFY_MAX_ITEMS", "500"))

_FUEL_MAP = {
    "Petrol": "Benzin",
    "Diesel": "Diesel",
    "Electric": "Elektro",
    "Hybrid (Petrol/Electric)": "Hybrid (Benzin/Elektro)",
    "Hybrid (Diesel/Electric)": "Hybrid (Diesel/Elektro)",
    "LPG": "Autogas (LPG)",
    "CNG": "Erdgas (CNG)",
    "Hydrogen": "Wasserstoff",
    "Ethanol": "Ethanol",
}


def _fmt_price(amount):
    if amount is None:
        return None
    return f"{amount:,.0f} €".replace(",", ".")


def _parse_power(s):
    kw = ps = None
    if s:
        m = re.search(r"(\d+)\s*kW", s)
        if m:
            kw = m.group(1)
        m2 = re.search(r"\((\d+)\s*(?:PS|hp)\)", s)
        if m2:
            ps = m2.group(1)
    return kw, ps


def _clean_img(u):
    # Apify hängt teils ".jpg" an die Regel; wir laden mo-1600
    u = re.sub(r"\?rule=mo-\d+(\.jpg)?", "?rule=mo-1600", u)
    return u


def _map_item(it) -> dict:
    attrs = it.get("attributes") or {}
    price = ((it.get("price") or {}).get("total") or {})
    amount = price.get("amount")
    power_kw, power_ps = _parse_power(attrs.get("Power"))
    mileage = attrs.get("Mileage") or ""
    mileage_km = re.sub(r"[^\d]", "", mileage) or None
    fuel_en = attrs.get("Fuel")
    fuel = _FUEL_MAP.get(fuel_en, fuel_en)
    condition = attrs.get("Vehicle condition") or ""
    is_new = "New" in condition

    images = [_clean_img(u) for u in (it.get("images") or []) if isinstance(u, str)]

    # Zustands-Flags
    flags = []
    for key in ("Vehicle condition", "Accident-free", "HU"):
        v = attrs.get(key)
        if v and key == "Vehicle condition":
            flags.append("Neuwagen" if is_new else "Gebrauchtwagen")

    return {
        "ad_id": str(it.get("id")),
        "title": (it.get("title") or "").strip(),
        "price": amount,
        "price_raw": _fmt_price(amount),
        "monthly_rate": None,
        "source_image_url": images[0] if images else None,
        "source_images": images,
        "is_new": is_new,
        "first_registration": attrs.get("First Registration"),
        "mileage_km": mileage_km,
        "power_kw": power_kw,
        "power_ps": power_ps,
        "fuel": fuel,
        "category": attrs.get("Category"),
        "transmission": attrs.get("Transmission"),
        "condition_flags": flags,
        "attributes": attrs,
        "description": it.get("description"),
        "url": it.get("url"),
    }


def scrape() -> tuple[list[dict], dict]:
    token = os.environ.get("APIFY_TOKEN", "")
    actor = os.environ.get("APIFY_ACTOR", "3x1t~mobile-de-scraper-ppr")
    seller_url = os.environ.get("APIFY_SELLER_URL", SELLER_URL)
    max_items = int(os.environ.get("APIFY_MAX_ITEMS", "500"))
    if not token:
        raise RuntimeError("APIFY_TOKEN fehlt in .env")
    payload = {
        "searchPageURLs": [seller_url],
        "searchPageURLMaxItems": max_items,
        "automaticPaging": True,
        "maxItems": max_items,
    }
    url = (
        f"https://api.apify.com/v2/acts/{actor}/run-sync-get-dataset-items"
        f"?token={token}"
    )
    with httpx.Client(timeout=600) as client:
        r = client.post(url, json=payload)
        r.raise_for_status()
        data = r.json()

    cars = []
    dealer = {}
    for it in data:
        if not it.get("id"):
            continue
        cars.append(_map_item(it))
        if not dealer and it.get("dealerDetails"):
            dd = it["dealerDetails"]
            dealer = {
                "name": dd.get("name"),
                "telephone": (dd.get("phones") or [None])[0] if isinstance(dd.get("phones"), list) else dd.get("phone"),
                "address": dd.get("address"),
            }
    logger.info("Apify lieferte %d Fahrzeuge", len(cars))
    return cars, dealer
