"""Scraper über Apify (mobile.de). Liefert ALLE Bilder + volle Daten pro Fahrzeug."""
import os
import re
import logging
import httpx

logger = logging.getLogger(__name__)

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
    return re.sub(r"\?rule=mo-\d+(\.jpg)?", "?rule=mo-1600", u)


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
    flags = ["Neuwagen" if is_new else "Gebrauchtwagen"] if condition else []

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


def scrape(search_url: str, limit: int | None = None) -> tuple[list[dict], dict]:
    """Ruft Fahrzeuge einer Verkäufer-Such-URL über Apify ab.
    limit=None => alle; limit=N => nur N (Test-Import)."""
    token = os.environ.get("APIFY_TOKEN", "")
    actor = os.environ.get("APIFY_ACTOR", "3x1t~mobile-de-scraper-ppr")
    if not token:
        raise RuntimeError("APIFY_TOKEN fehlt in .env")
    max_items = limit if limit else int(os.environ.get("APIFY_MAX_ITEMS", "500"))
    payload = {
        "searchPageURLs": [search_url],
        "searchPageURLMaxItems": max_items,
        "automaticPaging": limit is None,
        "maxItems": max_items,
    }
    url = f"https://api.apify.com/v2/acts/{actor}/run-sync-get-dataset-items?token={token}"
    with httpx.Client(timeout=900) as client:
        r = client.post(url, json=payload)
        if r.status_code == 402:
            raise RuntimeError(
                "Apify-Guthaben aufgebraucht (402 Payment Required). Der mobile.de-Actor rechnet "
                "pro Ergebnis ab — bitte auf apify.com Guthaben aufladen bzw. das Abo prüfen. "
                "Danach funktioniert der Import wieder."
            )
        if r.status_code in (401, 403):
            raise RuntimeError("Apify-Token ungültig oder ohne Zugriff (401/403). Bitte APIFY_TOKEN prüfen.")
        r.raise_for_status()
        data = r.json()

    cars, dealer = [], {}
    for it in data:
        if not it.get("id"):
            continue
        cars.append(_map_item(it))
        if not dealer and it.get("dealerDetails"):
            dd = it["dealerDetails"]
            phones = dd.get("phones")
            dealer = {
                "name": dd.get("name"),
                "telephone": (phones[0] if isinstance(phones, list) and phones else dd.get("phone")),
                "address": dd.get("address"),
            }
    logger.info("Apify lieferte %d Fahrzeuge (limit=%s)", len(cars), limit)
    return cars, dealer
