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


# Marken-Erkennung aus dem Titel (mobile.de liefert kein separates "Make"-Feld).
# Längere/mehrteilige Marken zuerst; Anzeige-Name normalisiert (Volkswagen->VW, Mercedes-Benz->Mercedes).
_MAKE_ALIASES = [
    ("mercedes-benz", "Mercedes"), ("mercedes benz", "Mercedes"), ("mercedes", "Mercedes"),
    ("volkswagen", "VW"), ("vw", "VW"),
    ("alfa romeo", "Alfa Romeo"), ("land rover", "Land Rover"), ("range rover", "Land Rover"),
    ("aston martin", "Aston Martin"), ("rolls-royce", "Rolls-Royce"),
    ("audi", "Audi"), ("bmw", "BMW"), ("opel", "Opel"), ("ford", "Ford"), ("porsche", "Porsche"),
    ("skoda", "Škoda"), ("škoda", "Škoda"), ("seat", "Seat"), ("cupra", "Cupra"), ("toyota", "Toyota"),
    ("renault", "Renault"), ("peugeot", "Peugeot"), ("citroen", "Citroën"), ("citroën", "Citroën"),
    ("fiat", "Fiat"), ("hyundai", "Hyundai"), ("kia", "Kia"), ("mazda", "Mazda"), ("nissan", "Nissan"),
    ("volvo", "Volvo"), ("mini", "Mini"), ("smart", "Smart"), ("jaguar", "Jaguar"), ("tesla", "Tesla"),
    ("dacia", "Dacia"), ("suzuki", "Suzuki"), ("honda", "Honda"), ("mitsubishi", "Mitsubishi"),
    ("jeep", "Jeep"), ("chevrolet", "Chevrolet"), ("chrysler", "Chrysler"), ("dodge", "Dodge"),
    ("lexus", "Lexus"), ("subaru", "Subaru"), ("maserati", "Maserati"), ("bentley", "Bentley"),
    ("lamborghini", "Lamborghini"), ("ferrari", "Ferrari"), ("abarth", "Abarth"), ("mg", "MG"), ("ds", "DS"),
]


def extract_make(title):
    """Marke aus dem Fahrzeugtitel ableiten (z. B. 'Volkswagen Golf ...' -> 'VW')."""
    t = (title or "").strip().lower()
    if not t:
        return None
    for prefix, disp in _MAKE_ALIASES:
        if t == prefix or t.startswith(prefix + " ") or t.startswith(prefix + "-"):
            return disp
    first = re.split(r"[\s\-]+", t)[0]
    return first[:1].upper() + first[1:] if first else None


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
        "make": extract_make(it.get("title")),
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


def check_token(token: str) -> dict:
    """Prüft ein Apify-Token: gültig? Plan/Nutzung? (für Admin-Anzeige)."""
    token = (token or "").strip()
    if not token:
        return {"ok": False, "error": "Token leer"}
    try:
        with httpx.Client(timeout=30) as c:
            r = c.get(f"https://api.apify.com/v2/users/me?token={token}")
            if r.status_code in (401, 403):
                return {"ok": False, "error": "Token ungültig (401/403)"}
            r.raise_for_status()
            d = (r.json() or {}).get("data", {}) or {}
            info = {"ok": True, "username": d.get("username"),
                    "plan": (d.get("plan") or {}).get("id") if isinstance(d.get("plan"), dict) else d.get("plan")}
            try:
                lr = c.get(f"https://api.apify.com/v2/users/me/limits?token={token}")
                if lr.status_code == 200:
                    ld = (lr.json() or {}).get("data", {}) or {}
                    cur = ld.get("current") or {}
                    lim = ld.get("limits") or {}
                    info["usage_usd"] = cur.get("monthlyUsageUsd")
                    info["limit_usd"] = lim.get("maxMonthlyUsageUsd")
            except Exception:
                pass
            return info
    except Exception as e:
        return {"ok": False, "error": str(e)}


def scrape(search_url: str, limit: int | None = None, tokens=None) -> tuple[list[dict], dict]:
    """Ruft Fahrzeuge einer Verkäufer-Such-URL über Apify ab.
    limit=None => alle; limit=N => nur N (Test-Import).
    tokens: Liste [{label, token}] — wird der Reihenfolge nach probiert; das erste Konto mit
    Guthaben/gültigem Zugriff wird genutzt. Ohne tokens => Fallback auf APIFY_TOKEN aus .env."""
    actor = os.environ.get("APIFY_ACTOR", "3x1t~mobile-de-scraper-ppr")
    token_list = list(tokens or [])
    if not token_list:
        env_tok = os.environ.get("APIFY_TOKEN", "")
        if env_tok:
            token_list = [{"label": "ENV", "token": env_tok}]
    if not token_list:
        raise RuntimeError("Kein Apify-Konto konfiguriert. Bitte im Admin unter Import ein Apify-Token hinzufuegen.")

    max_items = limit if limit else int(os.environ.get("APIFY_MAX_ITEMS", "500"))
    payload = {
        "searchPageURLs": [search_url],
        "searchPageURLMaxItems": max_items,
        "automaticPaging": limit is None,
        "maxItems": max_items,
    }
    errors = []
    data = None
    for tk in token_list:
        token = (tk.get("token") or "").strip()
        label = tk.get("label") or "?"
        if not token:
            continue
        url = f"https://api.apify.com/v2/acts/{actor}/run-sync-get-dataset-items?token={token}"
        try:
            with httpx.Client(timeout=900) as client:
                r = client.post(url, json=payload)
        except Exception as e:
            safe = str(e).replace(token, "***")
            errors.append(f"{label}: Netzwerkfehler ({safe})")
            logger.warning("Apify-Konto '%s' Netzwerkfehler: %s", label, safe)
            continue
        if r.status_code == 402:
            errors.append(f"{label}: Guthaben aufgebraucht (402)")
            logger.warning("Apify-Konto '%s' hat kein Guthaben (402) — nächstes Konto…", label)
            continue
        if r.status_code in (401, 403):
            errors.append(f"{label}: Token ungültig ({r.status_code})")
            logger.warning("Apify-Konto '%s' ungültig (%s) — nächstes Konto…", label, r.status_code)
            continue
        if r.status_code >= 400:
            errors.append(f"{label}: HTTP {r.status_code}")
            logger.warning("Apify-Konto '%s' HTTP %s — nächstes Konto…", label, r.status_code)
            continue
        data = r.json()
        logger.info("Apify-Konto '%s' genutzt — %s Rohergebnisse", label, len(data) if isinstance(data, list) else "?")
        break

    if data is None:
        raise RuntimeError(
            "Alle Apify-Konten fehlgeschlagen: " + "; ".join(errors) +
            ". Bitte im Admin ein Konto mit Guthaben hinzufügen (der mobile.de-Actor rechnet pro Ergebnis ab)."
        )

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



# ============================================================================
# Kleinanzeigen (kleinanzeigen.de) — Verkäufer-/Store-Profile via Apify-Actor
# beatanalytics~kleinanzeigen-seller-scraper. Läuft parallel zu mobile.de;
# das mobile.de-System oben bleibt unverändert.
# ============================================================================

KA_ACTOR = os.environ.get("KLEINANZEIGEN_ACTOR", "beatanalytics~kleinanzeigen-seller-scraper")


def extract_ka_user_id(url: str) -> str | None:
    """Kleinanzeigen-userId aus einer Profil-/Store-URL ziehen (für stabile Verkäufer-ID)."""
    if not url:
        return None
    m = re.search(r"userId=(\d+)", url)
    if m:
        return m.group(1)
    m = re.search(r"/pro/([^/?#]+)", url)      # Store-Slug
    if m:
        return m.group(1)
    m = re.search(r"/s-bestandsliste\.html.*?(\d{4,})", url)
    return m.group(1) if m else None


def _parse_ka_price(s):
    """Kleinanzeigen-Preis-String robust nach EUR-Betrag (float) parsen."""
    if s is None:
        return None
    txt = str(s).strip().replace("€", "").replace("\u00a0", "").replace(" ", "")
    if not txt or not re.search(r"\d", txt):
        return None
    if "," in txt:                              # deutsches Dezimalkomma: 15.900,00
        txt = txt.replace(".", "").replace(",", ".")
    elif re.match(r"^\d{1,3}(\.\d{3})+$", txt):  # reine Tausenderpunkte: 15.900
        txt = txt.replace(".", "")
    try:
        return float(txt)
    except ValueError:
        return None


def _ka_props_to_attrs(properties) -> dict:
    """Kleinanzeigen `properties` (Liste von Name/Wert) -> flaches Attribut-Dict."""
    attrs = {}
    for p in (properties or []):
        if isinstance(p, dict):
            name = p.get("name") or p.get("label") or p.get("key") or p.get("id")
            val = p.get("value")
            if val is None and "values" in p and isinstance(p["values"], list):
                val = ", ".join(str(v) for v in p["values"])
            if name:
                attrs[str(name).strip()] = val
    return attrs


def _ka_get(attrs: dict, *names):
    """Ersten vorhandenen Attributwert (case-insensitive) zu einem der Namen liefern."""
    low = {k.lower(): v for k, v in attrs.items()}
    for n in names:
        if n.lower() in low and low[n.lower()] not in (None, ""):
            return low[n.lower()]
    return None


def _map_item_kleinanzeigen(it) -> dict:
    attrs = _ka_props_to_attrs(it.get("properties"))
    amount = _parse_ka_price(it.get("price"))
    power_kw, power_ps = _parse_power(_ka_get(attrs, "Leistung", "Power", "kW"))
    mileage = _ka_get(attrs, "Kilometerstand", "Mileage", "km") or ""
    mileage_km = re.sub(r"[^\d]", "", str(mileage)) or None
    fuel_de = _ka_get(attrs, "Kraftstoffart", "Kraftstoff", "Fuel")
    fuel = _FUEL_MAP.get(fuel_de, fuel_de)
    condition = _ka_get(attrs, "Fahrzeugzustand", "Zustand", "Vehicle condition") or ""
    is_new = "neu" in condition.lower() or "new" in condition.lower()
    make = _ka_get(attrs, "Marke", "Make") or extract_make(it.get("title"))
    images = []
    for u in (it.get("images") or []):
        if isinstance(u, str):
            images.append(u)
        elif isinstance(u, dict):
            v = u.get("url") or u.get("src") or u.get("large") or u.get("image")
            if v:
                images.append(v)
    flags = []
    if condition:
        flags = ["Neuwagen" if is_new else "Gebrauchtwagen"]

    return {
        "ad_id": str(it.get("id")),
        "title": (it.get("title") or "").strip(),
        "make": make,
        "price": amount,
        "price_raw": _fmt_price(amount),
        "monthly_rate": None,
        "source_image_url": images[0] if images else None,
        "source_images": images,
        "is_new": is_new,
        "first_registration": _ka_get(attrs, "Erstzulassung", "First Registration"),
        "mileage_km": mileage_km,
        "power_kw": power_kw,
        "power_ps": power_ps,
        "fuel": fuel,
        "category": _ka_get(attrs, "Art", "Fahrzeugtyp", "Category"),
        "transmission": _ka_get(attrs, "Getriebe", "Transmission"),
        "condition_flags": flags,
        "attributes": attrs,
        "description": it.get("description"),
        "url": it.get("url"),
    }


def scrape_kleinanzeigen(profile_urls, limit: int | None = None, tokens=None) -> tuple[list[dict], dict]:
    """Fahrzeuge eines Kleinanzeigen-Verkäufer-/Store-Profils über Apify abrufen.
    profile_urls: Liste von Profil-/Store-URLs. limit=None => alle Anzeigen; limit=N => nur N.
    tokens: Liste [{label, token}] (Reihenfolge = Priorität); Fallback auf APIFY_TOKEN."""
    urls = [u for u in (profile_urls or []) if u]
    if not urls:
        raise RuntimeError("Keine Kleinanzeigen-Profil-URL konfiguriert.")

    token_list = list(tokens or [])
    if not token_list:
        env_tok = os.environ.get("APIFY_TOKEN", "")
        if env_tok:
            token_list = [{"label": "ENV", "token": env_tok}]
    if not token_list:
        raise RuntimeError("Kein Apify-Konto konfiguriert. Bitte im Admin unter Import ein Apify-Token hinzufuegen.")

    payload = {"profileUrls": urls}
    if limit:
        payload["maxAdsPerSeller"] = int(limit)

    errors = []
    data = None
    for tk in token_list:
        token = (tk.get("token") or "").strip()
        label = tk.get("label") or "?"
        if not token:
            continue
        url = f"https://api.apify.com/v2/acts/{KA_ACTOR}/run-sync-get-dataset-items?token={token}"
        try:
            with httpx.Client(timeout=900) as client:
                r = client.post(url, json=payload)
        except Exception as e:
            safe = str(e).replace(token, "***")
            errors.append(f"{label}: Netzwerkfehler ({safe})")
            logger.warning("Kleinanzeigen-Konto '%s' Netzwerkfehler: %s", label, safe)
            continue
        if r.status_code == 402:
            errors.append(f"{label}: Guthaben aufgebraucht (402)")
            continue
        if r.status_code in (401, 403):
            errors.append(f"{label}: Token ungültig ({r.status_code})")
            continue
        if r.status_code >= 400:
            errors.append(f"{label}: HTTP {r.status_code}")
            continue
        data = r.json()
        logger.info("Kleinanzeigen-Konto '%s' genutzt — %s Rohergebnisse", label, len(data) if isinstance(data, list) else "?")
        break

    if data is None:
        raise RuntimeError(
            "Alle Apify-Konten fehlgeschlagen (Kleinanzeigen): " + "; ".join(errors) +
            ". Bitte im Admin ein Konto mit Guthaben hinzufügen."
        )

    cars, dealer = [], {}
    for it in data:
        if it.get("id") is None:          # Profil-only-Item (keine Anzeige) -> überspringen
            continue
        cars.append(_map_item_kleinanzeigen(it))
        if not dealer and isinstance(it.get("seller"), dict):
            sd = it["seller"]
            dealer = {
                "name": sd.get("name") or sd.get("title"),
                "telephone": sd.get("phone") or sd.get("telephone"),
                "address": sd.get("location") or sd.get("address"),
            }
    logger.info("Kleinanzeigen lieferte %d Fahrzeuge (limit=%s)", len(cars), limit)
    return cars, dealer
