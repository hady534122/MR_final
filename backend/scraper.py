"""Scraper für mobile.de Händlerseite (home.mobile.de).
Nutzt echten Chromium-Browser über virtuelles Display (umgeht Bot-Schutz)."""
import asyncio
import re
import logging

from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

DEALER_URL = "https://home.mobile.de/KARIMPOURAUTOHANDEL"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"

_ATTR_KM = re.compile(r"([\d.]+)\s*km")
_ATTR_KW = re.compile(r"(\d+)\s*kW")
_ATTR_PS = re.compile(r"\((\d+)\s*PS\)")
_ATTR_EZ = re.compile(r"EZ\s*(\d{2}/\d{4})")
_FUELS = ["Benzin", "Diesel", "Elektro", "Hybrid", "Autogas", "Erdgas", "Wasserstoff"]


def _clean(t: str | None) -> str | None:
    if not t:
        return None
    return t.replace("\xa0", " ").strip()


def _best_img(img_tag) -> str | None:
    for attr in ("src", "srcset", "imagesrcset"):
        v = img_tag.get(attr) or ""
        found = re.findall(r"(https://img\.classistatic\.de/[^\s,\"']+)", v)
        if found:
            u = found[-1]
            return re.sub(r"\?rule=mo-\d+", "?rule=mo-1600", u)
    return None


def _card_root(node):
    el = node
    for _ in range(10):
        el = el.parent
        if el is None:
            break
        if (
            el.find(re.compile(r"^h[1-4]$"))
            and el.find("img")
            and el.find("a", href=re.compile(r"adId="))
        ):
            return el
    return None


def _parse_attrs(attr_text: str) -> dict:
    out = {
        "first_registration": None,
        "mileage_km": None,
        "power_kw": None,
        "power_ps": None,
        "fuel": None,
        "condition_flags": [],
    }
    if not attr_text:
        return out
    parts = [p.strip() for p in attr_text.split("•") if p.strip()]
    for p in parts:
        if _ATTR_EZ.search(p):
            out["first_registration"] = _ATTR_EZ.search(p).group(1)
        elif _ATTR_KM.search(p) and "kW" not in p:
            out["mileage_km"] = _ATTR_KM.search(p).group(1).replace(".", "")
        elif "kW" in p:
            if _ATTR_KW.search(p):
                out["power_kw"] = _ATTR_KW.search(p).group(1)
            if _ATTR_PS.search(p):
                out["power_ps"] = _ATTR_PS.search(p).group(1)
        elif any(f in p for f in _FUELS):
            out["fuel"] = p
        else:
            out["condition_flags"].append(p)
    return out


def _parse_price(price_text: str):
    if not price_text:
        return None, None
    digits = re.sub(r"[^\d]", "", price_text)
    return (int(digits) if digits else None), _clean(price_text)


def parse_dealer_html(html: str) -> tuple[list[dict], dict]:
    soup = BeautifulSoup(html, "html.parser")
    rl = soup.select_one('[data-testid="result-list"]') or soup
    prices = rl.select('[data-testid="main-price-label"]')

    cars = []
    seen = set()
    for pnode in prices:
        root = _card_root(pnode)
        if not root or id(root) in seen:
            continue
        seen.add(id(root))

        title_el = root.find(re.compile(r"^h[1-4]$"))
        title = _clean(title_el.get_text(" ", strip=True)) if title_el else None
        title = re.sub(r"^NEU", "", title).strip() if title else title

        fin = root.find("a", href=re.compile(r"adId="))
        adm = re.search(r"adId=(\d+)", fin["href"]) if fin else None
        ad_id = adm.group(1) if adm else None

        price_el = root.select_one('[data-testid="main-price-label"]')
        price_val, price_raw = _parse_price(
            price_el.get_text(" ", strip=True) if price_el else ""
        )

        attr_el = root.select_one('[data-testid="listing-details-attributes"]')
        attr_text = _clean(attr_el.get_text(" ", strip=True)) if attr_el else ""
        attrs = _parse_attrs(attr_text)

        rate_el = root.find("span", class_=re.compile("rate"))
        monthly = _clean(rate_el.get_text(" ", strip=True)) if rate_el else None

        img_tag = root.find("img")
        img = _best_img(img_tag) if img_tag else None

        is_new = "NEU" in (title_el.get_text(" ", strip=True) if title_el else "")

        if not ad_id or not title:
            continue

        cars.append(
            {
                "ad_id": ad_id,
                "title": title,
                "price": price_val,
                "price_raw": price_raw,
                "monthly_rate": monthly,
                "source_image_url": img,
                "is_new": is_new,
                **attrs,
            }
        )

    # Händler-Infos aus LD-JSON
    dealer = {}
    ld = soup.select_one('[data-testid="ldJsonScript"]')
    if ld:
        import json

        try:
            d = json.loads(ld.get_text())
            dealer = {
                "name": d.get("name"),
                "telephone": d.get("telephone"),
                "address": d.get("address"),
                "rating": (d.get("aggregateRating") or {}).get("ratingValue"),
                "review_count": (d.get("aggregateRating") or {}).get("reviewCount"),
            }
        except Exception:
            pass

    return cars, dealer


async def _fetch_html() -> str | None:
    from playwright.async_api import async_playwright
    from playwright_stealth import Stealth

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=False,
            args=[
                "--no-sandbox",
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
            ],
        )
        ctx = await browser.new_context(
            user_agent=UA, locale="de-DE", viewport={"width": 1366, "height": 900}
        )
        page = await ctx.new_page()
        await Stealth().apply_stealth_async(page)
        try:
            resp = await page.goto(
                DEALER_URL, wait_until="domcontentloaded", timeout=60000
            )
            if not resp or resp.status != 200:
                logger.warning("Scraper: unerwarteter Status %s", resp.status if resp else "None")
            await page.wait_for_timeout(6000)
            # Lazy-Load: nach unten scrollen
            for _ in range(6):
                await page.mouse.wheel(0, 3000)
                await page.wait_for_timeout(800)
            html = await page.content()
            return html
        finally:
            await browser.close()


def fetch_dealer_page() -> str | None:
    """Blockierender Aufruf (in Thread ausführen)."""
    from pyvirtualdisplay import Display

    disp = Display(visible=0, size=(1366, 900))
    disp.start()
    try:
        return asyncio.run(_fetch_html())
    finally:
        disp.stop()


def scrape() -> tuple[list[dict], dict]:
    html = fetch_dealer_page()
    if not html or "Access denied" in html[:2000]:
        raise RuntimeError("mobile.de-Seite konnte nicht geladen werden (blockiert)")
    return parse_dealer_html(html)
