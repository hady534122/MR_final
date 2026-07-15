"""Hilfs-Scraper (Playwright) — nur zum Auflösen der Verkäufer-ID (sid) aus einer
home.mobile.de-Händler-URL. Der eigentliche Datenabruf läuft über Apify."""
import asyncio
import re
import logging

logger = logging.getLogger(__name__)

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"


async def _fetch_html(url: str) -> str | None:
    from playwright.async_api import async_playwright
    from playwright_stealth import Stealth

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=False,
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled", "--disable-dev-shm-usage"],
        )
        ctx = await browser.new_context(user_agent=UA, locale="de-DE", viewport={"width": 1366, "height": 900})
        page = await ctx.new_page()
        await Stealth().apply_stealth_async(page)
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_timeout(5000)
            return await page.content()
        finally:
            await browser.close()


def _fetch(url: str) -> str | None:
    from pyvirtualdisplay import Display

    disp = Display(visible=0, size=(1366, 900))
    disp.start()
    try:
        return asyncio.run(_fetch_html(url))
    finally:
        disp.stop()


def resolve_sid(url: str) -> str | None:
    """Ermittelt die mobile.de-Verkäufer-ID aus einer beliebigen Verkäufer-URL.
    Akzeptiert sid / customerId / dealerId / sellerId direkt in der URL, eine reine
    Zahl, oder liest sie aus der Händler-Seite (home.mobile.de) aus."""
    u = url.strip()
    if u.isdigit():
        return u
    m = re.search(r"(?:sid|customerId|dealerId|sellerId)=(\d+)", u, re.I)
    if m:
        return m.group(1)
    html = _fetch(u)
    if not html:
        return None
    for pat in [r"sid=(\d+)",
                r'customerId["\'=:\s]+(\d{5,})',
                r'dealerId["\'=:\s]+(\d{5,})',
                r'"sellerId"\s*:\s*"?(\d+)']:
        m = re.search(pat, html, re.I)
        if m:
            return m.group(1)
    return None


def build_search_url(sid: str) -> str:
    # Kein dam-Filter (sonst werden Unfall-/Schadensfahrzeuge ausgeschlossen) -> alle Inserate des Verkäufers
    return f"https://suchen.mobile.de/fahrzeuge/search.html?isSearchRequest=true&sid={sid}"
