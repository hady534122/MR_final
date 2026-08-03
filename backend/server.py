from fastapi import FastAPI, APIRouter, HTTPException, BackgroundTasks, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
import jwt
import secrets
import time
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel
import os
import asyncio
import logging
import uuid
import threading
from pathlib import Path
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

import apify_scraper as scraper_mod
import image_processor as imgproc
import scraper as sid_resolver
import ai_clean
import notifier

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

client = AsyncIOMotorClient(os.environ["MONGO_URL"])
db = client[os.environ["DB_NAME"]]

MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", "/app/media"))
MEDIA_ROOT.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="MR Autohaus Germany")
api_router = APIRouter(prefix="/api")

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger("mrautohaus")

_img_executor = ThreadPoolExecutor(max_workers=int(os.environ.get("IMG_WORKERS", "2")))
_quick_executor = ThreadPoolExecutor(max_workers=3)
_sync_lock = asyncio.Lock()
_cancel = asyncio.Event()  # manuelles Abbrechen von Import/Neubearbeitung
MAX_IMAGES = int(os.environ.get("MAX_IMAGES_PER_CAR", "40"))
# Bei Änderung der KI-Bildpipeline erhöhen -> erzwingt Neuverarbeitung beim nächsten Import
PIPELINE_VERSION = int(os.environ.get("PIPELINE_VERSION", "12"))

# ---- Admin-Passwortschutz (einfacher Login, ein Admin-Passwort) ----
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "CHANGE_ME_SET_ADMIN_PASSWORD_IN_ENV")
JWT_SECRET = os.environ.get("JWT_SECRET", "bitte-in-.env-ein-langes-zufaelliges-JWT_SECRET-setzen")
JWT_ALG = "HS256"


def _make_admin_token():
    payload = {"sub": "admin", "iat": int(time.time()), "exp": int(time.time()) + 60 * 60 * 24 * 30}
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG)


def _valid_admin_token(token: str) -> bool:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG]).get("sub") == "admin"
    except Exception:
        return False

DEFAULT_SELLER = {
    "name": "Karimpour Autohandel",
    "input_url": "https://home.mobile.de/KARIMPOURAUTOHANDEL",
    "sid": "35340088",
}


def _media(path):
    return f"/api/media/{path}" if path else None


def _media_v(m):
    """Medien-URL mit Cache-Buster (rev) — nach Retusche zeigt der Browser das neue Bild."""
    u = _media(m.get("path"))
    if u and m.get("rev"):
        u = f"{u}?v={m['rev']}"
    return u


async def get_settings():
    s = await db.meta.find_one({"_id": "settings"})
    if not s:
        s = {"_id": "settings", "markup_percent": 0.0, "round_to": 100}
        await db.meta.insert_one(s)
    return s


DEFAULT_SCHEDULE = {"hours": [10, 15, 21], "minute": 0}


async def get_schedule():
    s = await db.meta.find_one({"_id": "schedule"})
    if not s:
        s = {"_id": "schedule", **DEFAULT_SCHEDULE}
        await db.meta.insert_one(dict(s))
    return s


def apply_schedule(hours, minute=0):
    """Cron-Jobs für den Auto-Import neu setzen (Europe/Berlin)."""
    for job in list(scheduler.get_jobs()):
        if job.id.startswith("sync_"):
            scheduler.remove_job(job.id)
    for hour in hours:
        scheduler.add_job(run_all_sellers, CronTrigger(hour=int(hour), minute=int(minute), timezone="Europe/Berlin"),
                          args=["scheduled"], id=f"sync_{hour}", replace_existing=True)
    logger.info("Auto-Import-Zeiten gesetzt: %s:%02d Uhr", hours, minute)


async def sellers_map():
    m = {}
    async for s in db.sellers.find({}).limit(500):
        m[s["id"]] = s
    return m


def compute_display_price(base_price, markup, round_to, override):
    if override:
        return int(override)
    if not base_price:
        return None
    val = base_price * (1 + (markup or 0) / 100.0)
    if round_to and round_to > 0:
        val = round(val / round_to) * round_to
    return int(val)


def fmt_price(v):
    return None if v is None else f"{v:,.0f} €".replace(",", ".")


def enrich(car, smap, default_settings):
    seller = smap.get(car.get("seller_id"))
    markup = (seller or {}).get("markup_percent", default_settings.get("markup_percent"))
    round_to = (seller or {}).get("round_to", default_settings.get("round_to"))
    disp = compute_display_price(car.get("price"), markup, round_to, car.get("price_override"))
    car["display_price"] = disp
    car["display_price_raw"] = fmt_price(disp)
    media = car.get("media") or []
    car["image"] = _media(car.get("processed_image_url"))
    car["gallery"] = [_media_v(m) for m in media if not m.get("blocked") and m.get("path")]
    if not car["gallery"] and car.get("images"):
        car["gallery"] = [_media(p) for p in car["images"]]
    return car


async def _progress(update: dict):
    update["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.meta.update_one({"_id": "sync_progress"}, {"$set": {"_id": "sync_progress", **update}}, upsert=True)


# ---------------- Import-Kern ----------------
async def run_seller_sync(seller: dict, limit=None, trigger="manual"):
    run_id = str(uuid.uuid4())[:8]
    started = datetime.now(timezone.utc)
    events = []
    vehicles_report = []

    def ev(kind, msg, **extra):
        events.append({"time": datetime.now(timezone.utc).isoformat(), "kind": kind, "message": msg, **extra})
        logger.info("[%s] %s", kind, msg)

    mode = "Test-Import" if limit else "Voll-Import"
    ev("info", f"{mode} gestartet — Verkäufer: {seller['name']}")
    await _progress({"running": True, "phase": "Apify lädt Fahrzeuge…", "current": 0, "total": 0,
                     "run_id": run_id, "trigger": trigger, "seller": seller["name"],
                     "events": events, "started_at": started.isoformat()})

    result = {"status": "running"}
    plates_total = blocked_total = added = updated = removed = 0
    try:
        loop = asyncio.get_event_loop()
        keys = await db.apify_keys.find({}).sort("order", 1).to_list(50)
        tokens = [{"label": k.get("label", "?"), "token": k["token"]} for k in keys if k.get("token")]
        if seller.get("platform") == "kleinanzeigen":
            profile_urls = seller.get("profile_urls") or ([seller["input_url"]] if seller.get("input_url") else [])
            cars, dealer = await loop.run_in_executor(_quick_executor, scraper_mod.scrape_kleinanzeigen, profile_urls, limit, tokens)
        else:
            search_url = sid_resolver.build_search_url(seller["sid"])
            cars, dealer = await loop.run_in_executor(_quick_executor, scraper_mod.scrape, search_url, limit, tokens)
        ev("info", f"{len(cars)} Fahrzeuge von Apify erhalten")

        current_ids = set()
        for i, car in enumerate(cars, 1):
            if _cancel.is_set():
                ev("info", "Manuell abgebrochen — Rest übersprungen.")
                break
            ad_id = car["ad_id"]
            current_ids.add(ad_id)
            existing = await db.cars.find_one({"ad_id": ad_id})
            src_images = (car.get("source_images") or [])[:MAX_IMAGES]

            prev_src = existing.get("source_images", []) if existing else []
            reuse = (existing and prev_src == src_images and existing.get("media")
                     and existing.get("pipeline_version") == PIPELINE_VERSION)

            if reuse:
                media = existing["media"]
                car_plates = sum(m.get("plates", 0) for m in media)
                car_blocked = sum(1 for m in media if m.get("blocked"))
            else:
                imgproc.delete_car_images(ad_id)
                await _progress({"running": True,
                                 "phase": f"Auto {i}/{len(cars)}: {car['title'][:34]} ({len(src_images)} Bilder)",
                                 "current": i, "total": len(cars), "run_id": run_id, "trigger": trigger,
                                 "seller": seller["name"], "events": events, "started_at": started.isoformat()})
                # Alle Bilder eines Fahrzeugs PARALLEL verarbeiten
                rp = seller.get("replace_plate", False)
                rbt = seller.get("remove_bg_text", False)
                stb = seller.get("studio_bg", False)
                tasks = [loop.run_in_executor(_img_executor, imgproc.process_from_url, url, ad_id, idx, True, rp, rbt, stb)
                         for idx, url in enumerate(src_images)]
                results = await asyncio.gather(*tasks) if tasks else []
                media = []
                car_plates = car_blocked = 0
                for url, m in zip(src_images, results):
                    if m is None:
                        continue
                    if m.get("blocked"):
                        media.append({"source": url, "path": None, "blocked": True, "auto": True,
                                      "reason": m.get("reason"), "plates": 0})
                        car_blocked += 1
                    else:
                        media.append({"source": url, "path": m["path"], "blocked": False, "auto": False,
                                      "plates": m.get("plates_blurred", 0), "text_removed": m.get("text_removed", 0)})
                        car_plates += m.get("plates_blurred", 0)
                if car_blocked:
                    ev("block", f"{car_blocked} Werbe-/Grafikbild(er) gesperrt bei {car['title'][:30]}", ad_id=ad_id)

            images = [m["path"] for m in media if not m.get("blocked") and m.get("path")]
            plates_total += car_plates
            blocked_total += car_blocked

            doc = {**car, "seller_id": seller["id"], "seller_name": seller["name"],
                   "media": media, "images": images, "pipeline_version": PIPELINE_VERSION,
                   "processed_image_url": images[0] if images else None,
                   "active": True, "last_seen": started.isoformat(), "updated_at": started.isoformat()}
            if existing:
                doc["first_seen"] = existing.get("first_seen", started.isoformat())
                doc["hidden"] = existing.get("hidden", False)
                doc["price_override"] = existing.get("price_override")
                await db.cars.update_one({"ad_id": ad_id}, {"$set": doc})
                updated += 1
                badge = "Aktualisiert"
            else:
                doc["first_seen"] = started.isoformat()
                doc["hidden"] = False
                doc["price_override"] = None
                await db.cars.insert_one(doc)
                added += 1
                badge = "NEU"
                ev("added", f"NEU: {car['title'][:45]} — {car.get('price_raw')}", ad_id=ad_id)
            vehicles_report.append({"badge": badge, "title": car["title"], "price": car.get("price_raw"),
                                    "images": len(images), "blocked": car_blocked, "plates": car_plates})

        # Entfernte Fahrzeuge NUR löschen, wenn der Scrape erfolgreich Fahrzeuge lieferte
        # (leeres Ergebnis = Apify-Fehler/Limit -> NIEMALS alle Autos löschen) und nicht abgebrochen.
        if limit is None and not _cancel.is_set() and len(cars) > 0:
            async for old in db.cars.find({"seller_id": seller["id"], "ad_id": {"$nin": list(current_ids)}}):
                imgproc.delete_car_images(old["ad_id"])
                await db.cars.delete_one({"ad_id": old["ad_id"]})
                removed += 1
                ev("removed", f"Entfernt (verkauft/weg): {old.get('title','?')[:45]}", ad_id=old["ad_id"])
                vehicles_report.append({"badge": "Gelöscht", "title": old.get("title", "?"),
                                        "price": old.get("price_raw"), "images": 0, "blocked": 0, "plates": 0})

        if dealer:
            await db.meta.update_one({"_id": "dealer"}, {"$set": {"_id": "dealer", **dealer}}, upsert=True)

        ev("success", f"Fertig: {added} neu, {updated} aktual., {removed} entfernt, "
                      f"{plates_total} Kennzeichen, {blocked_total} Bilder gesperrt")
        result = {"status": "success", "total": len(cars), "added": added, "updated": updated,
                  "removed": removed, "plates_blurred": plates_total, "blocked_images": blocked_total}
    except Exception as e:
        logger.exception("Import-Fehler")
        ev("error", f"Fehler: {e}")
        result = {"status": "error", "error": str(e)}

    finished = datetime.now(timezone.utc)
    result.update({"trigger": trigger, "mode": mode, "seller_id": seller["id"], "seller_name": seller["name"],
                   "started_at": started.isoformat(), "finished_at": finished.isoformat(),
                   "duration_sec": round((finished - started).total_seconds(), 1)})
    log_doc = {"run_id": run_id, "events": events, **result}
    await db.sync_logs.insert_one(dict(log_doc))
    await db.meta.replace_one({"_id": "last_sync"}, {"_id": "last_sync", **result}, upsert=True)
    await db.sellers.update_one({"id": seller["id"]}, {"$set": {"last_sync": result}})
    await _progress({"running": False, "phase": "Abgeschlossen", "current": result.get("total", 0),
                     "total": result.get("total", 0), "run_id": run_id, "trigger": trigger,
                     "seller": seller["name"], "events": events, "started_at": started.isoformat(), "result": result})

    # Benachrichtigung
    await maybe_notify(seller["name"], result, vehicles_report)
    return result


async def maybe_notify(seller_name, result, vehicles):
    smtp = await db.meta.find_one({"_id": "smtp"})
    if not smtp or not smtp.get("enabled"):
        return
    subject = f"MR Autohaus Import [{result.get('status','?').upper()}] – {seller_name}: {result.get('added',0)} neu, {result.get('removed',0)} entfernt"
    html = notifier.build_import_html(seller_name, result, vehicles)
    loop = asyncio.get_event_loop()
    res = await loop.run_in_executor(_quick_executor, notifier.send_email, smtp, subject, html)
    await db.notifications.insert_one({
        "time": datetime.now(timezone.utc).isoformat(), "seller": seller_name,
        "subject": subject, "ok": res.get("ok"), "error": res.get("error"),
        "recipients": res.get("recipients"),
    })


async def run_all_sellers(trigger="scheduled"):
    if _sync_lock.locked():
        return {"status": "already_running"}
    async with _sync_lock:
        _cancel.clear()
        res = []
        async for s in db.sellers.find({"active": {"$ne": False}}):
            if _cancel.is_set():
                break
            res.append(await run_seller_sync(s, None, trigger))
        return {"status": "done", "sellers": len(res)}


async def run_single(seller_id, limit, trigger):
    if _sync_lock.locked():
        return {"status": "already_running"}
    async with _sync_lock:
        _cancel.clear()
        s = await db.sellers.find_one({"id": seller_id})
        if not s:
            return {"status": "error", "error": "Verkäufer nicht gefunden"}
        return await run_seller_sync(s, limit, trigger)


async def run_reprocess(trigger="reprocess", car_query=None):
    """Bearbeitet die Bilder vorhandener Fahrzeuge mit der aktuellen KI-Pipeline neu
    (aus den gespeicherten Quell-URLs) — ohne erneuten Apify-Abruf.
    car_query filtert die Fahrzeuge (z. B. {} = alle, {"seller_id": ...}, {"ad_id": ...})."""
    if _sync_lock.locked():
        return {"status": "already_running"}
    async with _sync_lock:
        _cancel.clear()
        run_id = str(uuid.uuid4())[:8]
        started = datetime.now(timezone.utc)
        cars = await db.cars.find(car_query or {}).to_list(5000)
        total = len(cars)
        smap = await sellers_map()
        loop = asyncio.get_event_loop()
        await _progress({"running": True, "phase": "Bilder werden neu bearbeitet…", "current": 0,
                         "total": total, "run_id": run_id, "trigger": trigger, "events": [],
                         "started_at": started.isoformat()})
        done = 0
        cancelled = False
        for car in cars:
            if _cancel.is_set():
                cancelled = True
                break
            ad_id = car["ad_id"]
            src_images = (car.get("source_images") or [])[:MAX_IMAGES]
            if not src_images:
                src_images = [m.get("source") for m in (car.get("media") or []) if m.get("source")]
            imgproc.delete_car_images(ad_id)
            rp = (smap.get(car.get("seller_id")) or {}).get("replace_plate", False)
            rbt = (smap.get(car.get("seller_id")) or {}).get("remove_bg_text", False)
            stb = (smap.get(car.get("seller_id")) or {}).get("studio_bg", False)
            tasks = [loop.run_in_executor(_img_executor, imgproc.process_from_url, url, ad_id, idx, True, rp, rbt, stb)
                     for idx, url in enumerate(src_images)]
            results = await asyncio.gather(*tasks) if tasks else []
            media = []
            for url, m in zip(src_images, results):
                if m is None:
                    continue
                if m.get("blocked"):
                    media.append({"source": url, "path": None, "blocked": True, "auto": True,
                                  "reason": m.get("reason"), "plates": 0})
                else:
                    media.append({"source": url, "path": m["path"], "blocked": False, "auto": False,
                                  "plates": m.get("plates_blurred", 0), "text_removed": m.get("text_removed", 0)})
            images = [m["path"] for m in media if not m.get("blocked") and m.get("path")]
            await db.cars.update_one({"ad_id": ad_id}, {"$set": {
                "media": media, "images": images, "pipeline_version": PIPELINE_VERSION,
                "processed_image_url": images[0] if images else None}})
            done += 1
            await _progress({"running": True, "phase": f"Neu bearbeitet {done}/{total}: {car.get('title','')[:34]}",
                             "current": done, "total": total, "run_id": run_id, "trigger": trigger,
                             "events": [], "started_at": started.isoformat()})
        await _progress({"running": False, "phase": "Neu-Bearbeitung abgebrochen" if cancelled else "Neu-Bearbeitung abgeschlossen",
                         "current": done, "total": total, "run_id": run_id, "trigger": trigger, "events": [],
                         "started_at": started.isoformat()})
        return {"status": "cancelled" if cancelled else "done", "reprocessed": done}


# ---------------- Public ----------------
@api_router.get("/")
async def root():
    return {"message": "MR Autohaus Germany API"}


@api_router.get("/cars")
async def get_cars(fuel: str | None = None, make: str | None = None, sort: str = "newest", seller_id: str | None = None):
    # Öffentlich nur Fahrzeuge MIT mindestens einem echten (nicht gesperrten) Bild zeigen.
    query = {"active": True, "hidden": {"$ne": True}, "images.0": {"$exists": True}}
    if fuel:
        query["fuel"] = fuel
    if make:
        query["make"] = make
    if seller_id:
        query["seller_id"] = seller_id
    smap = await sellers_map()
    settings = await get_settings()
    cars = await db.cars.find(query, {"_id": 0}).to_list(5000)
    cars = [enrich(c, smap, settings) for c in cars]
    if sort in ("price_asc", "price_desc"):
        cars.sort(key=lambda x: x.get("display_price") or 0, reverse=(sort == "price_desc"))
    elif sort == "km_asc":
        cars.sort(key=lambda x: int(x.get("mileage_km") or 0))
    else:
        cars.sort(key=lambda x: x.get("first_seen") or "", reverse=True)
    return {"count": len(cars), "cars": cars}


@api_router.get("/makes")
async def get_makes():
    """Verfügbare Marken (für den öffentlichen Marken-Filter), alphabetisch sortiert."""
    makes = await db.cars.distinct("make", {"active": True, "hidden": {"$ne": True}, "images.0": {"$exists": True}})
    makes = sorted([m for m in makes if m])
    return {"makes": makes}


@api_router.get("/cars/{ad_id}")
async def get_car(ad_id: str):
    car = await db.cars.find_one({"ad_id": ad_id}, {"_id": 0})
    if not car:
        raise HTTPException(404, "Fahrzeug nicht gefunden")
    return enrich(car, await sellers_map(), await get_settings())


@api_router.get("/dealer")
async def get_dealer():
    d = await db.meta.find_one({"_id": "dealer"}, {"_id": 0})
    return d or {}


# ---------------- Admin-Login (einfacher Passwortschutz) ----------------
# Brute-Force-Schutz: per-IP In-Memory-Zähler (Single-Instance). 10 Fehlversuche -> 15 Min Sperre.
import time as _time
_LOGIN_FAILS: dict = {}
_LOGIN_MAX = int(os.environ.get("LOGIN_MAX_ATTEMPTS", "10"))
_LOGIN_LOCK = int(os.environ.get("LOGIN_LOCKOUT_SECONDS", "900"))


def _client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "?"


def _login_check(ip: str):
    rec = _LOGIN_FAILS.get(ip)
    if rec and rec["count"] >= _LOGIN_MAX and (_time.time() - rec["ts"]) < _LOGIN_LOCK:
        wait = int(_LOGIN_LOCK - (_time.time() - rec["ts"]))
        raise HTTPException(status_code=429, detail=f"Zu viele Fehlversuche. Bitte in {wait//60 + 1} Min erneut versuchen.")


def _login_fail(ip: str):
    rec = _LOGIN_FAILS.get(ip)
    if not rec or (_time.time() - rec["ts"]) >= _LOGIN_LOCK:
        _LOGIN_FAILS[ip] = {"count": 1, "ts": _time.time()}
    else:
        rec["count"] += 1
        rec["ts"] = _time.time()


def _login_reset(ip: str):
    _LOGIN_FAILS.pop(ip, None)


class AdminLogin(BaseModel):
    password: str


@api_router.post("/admin/login")
async def admin_login(payload: AdminLogin, request: Request):
    ip = _client_ip(request)
    _login_check(ip)
    if not secrets.compare_digest((payload.password or "").strip(), ADMIN_PASSWORD):
        _login_fail(ip)
        raise HTTPException(status_code=401, detail="Falsches Passwort")
    _login_reset(ip)
    return {"token": _make_admin_token()}


@api_router.get("/admin/me")
async def admin_me(request: Request):
    auth = request.headers.get("Authorization", "")
    token = auth[7:] if auth.startswith("Bearer ") else ""
    return {"authenticated": _valid_admin_token(token)}


# ---------------- Sellers ----------------
class SellerIn(BaseModel):
    name: str
    url: str
    platform: str = "mobile_de"
    markup_percent: float = 0.0
    round_to: int = 100
    replace_plate: bool = True
    remove_bg_text: bool = False
    studio_bg: bool = False


class SellerUpdate(BaseModel):
    name: str | None = None
    markup_percent: float | None = None
    round_to: int | None = None
    active: bool | None = None
    replace_plate: bool | None = None
    remove_bg_text: bool | None = None
    studio_bg: bool | None = None


@api_router.get("/admin/sellers")
async def list_sellers():
    sellers = await db.sellers.find({}, {"_id": 0}).to_list(200)
    for s in sellers:
        s["car_count"] = await db.cars.count_documents({"seller_id": s["id"]})
    return {"sellers": sellers}


@api_router.post("/admin/sellers")
async def add_seller(payload: SellerIn):
    loop = asyncio.get_event_loop()
    platform = payload.platform if payload.platform in ("mobile_de", "kleinanzeigen") else "mobile_de"
    base = {
        "id": str(uuid.uuid4())[:8], "name": payload.name, "input_url": payload.url,
        "platform": platform,
        "markup_percent": payload.markup_percent, "round_to": payload.round_to,
        "replace_plate": payload.replace_plate,
        "remove_bg_text": payload.remove_bg_text,
        "studio_bg": payload.studio_bg,
        "active": True, "created_at": datetime.now(timezone.utc).isoformat(),
    }
    if platform == "kleinanzeigen":
        user_id = scraper_mod.extract_ka_user_id(payload.url)
        if not user_id:
            raise HTTPException(400, "Kleinanzeigen-userId konnte aus der URL nicht ermittelt werden. "
                                     "Bitte eine Profil-URL mit '...userId=...' oder eine '/pro/...'-Store-URL verwenden.")
        seller = {**base, "sid": str(user_id), "profile_urls": [payload.url], "search_url": None}
    else:
        sid = await loop.run_in_executor(_quick_executor, sid_resolver.resolve_sid, payload.url)
        if not sid:
            raise HTTPException(400, "Verkäufer-ID (sid) konnte aus der URL nicht ermittelt werden. Bitte mobile.de-Händler-URL prüfen.")
        seller = {**base, "sid": sid, "search_url": sid_resolver.build_search_url(sid)}
    await db.sellers.insert_one(dict(seller))
    seller.pop("_id", None)
    return seller


@api_router.put("/admin/sellers/{seller_id}")
async def update_seller(seller_id: str, payload: SellerUpdate):
    upd = {k: v for k, v in payload.model_dump().items() if v is not None}
    if upd:
        await db.sellers.update_one({"id": seller_id}, {"$set": upd})
    s = await db.sellers.find_one({"id": seller_id}, {"_id": 0})
    if not s:
        raise HTTPException(404, "Verkäufer nicht gefunden")
    return s


@api_router.delete("/admin/sellers/{seller_id}")
async def delete_seller(seller_id: str):
    async for c in db.cars.find({"seller_id": seller_id}):
        imgproc.delete_car_images(c["ad_id"])
    await db.cars.delete_many({"seller_id": seller_id})
    await db.sellers.delete_one({"id": seller_id})
    return {"status": "deleted"}


@api_router.post("/admin/sellers/{seller_id}/sync")
async def sync_seller(seller_id: str, background_tasks: BackgroundTasks, limit: int | None = None):
    if _sync_lock.locked():
        return {"status": "already_running"}
    background_tasks.add_task(run_single, seller_id, limit, "manual")
    return {"status": "started", "limit": limit}


# ---------------- Cars admin ----------------
class CarUpdate(BaseModel):
    price_override: int | None = None
    hidden: bool | None = None


@api_router.get("/admin/cars")
async def admin_cars(seller_id: str | None = None):
    q = {}
    if seller_id:
        q["seller_id"] = seller_id
    smap = await sellers_map()
    settings = await get_settings()
    cars = await db.cars.find(q, {"_id": 0}).to_list(5000)
    out = []
    for c in cars:
        e = enrich(c, smap, settings)
        e["media_public"] = [{"idx": i, "url": _media_v(m), "blocked": m.get("blocked", False),
                              "auto": m.get("auto", False), "reason": m.get("reason"),
                              "source": m.get("source")} for i, m in enumerate(c.get("media") or [])]
        e["no_photos"] = not any((not m.get("blocked")) and m.get("path") for m in (c.get("media") or []))
        out.append(e)
    out.sort(key=lambda x: x.get("first_seen") or "", reverse=True)
    no_photos_count = sum(1 for x in out if x.get("no_photos"))
    return {"count": len(out), "cars": out, "no_photos_count": no_photos_count}


@api_router.patch("/admin/cars/{ad_id}")
async def update_car(ad_id: str, payload: CarUpdate):
    car = await db.cars.find_one({"ad_id": ad_id})
    if not car:
        raise HTTPException(404, "Fahrzeug nicht gefunden")
    upd = {}
    if payload.price_override is not None:
        upd["price_override"] = payload.price_override or None
    if payload.hidden is not None:
        upd["hidden"] = payload.hidden
    if upd:
        await db.cars.update_one({"ad_id": ad_id}, {"$set": upd})
    car = await db.cars.find_one({"ad_id": ad_id}, {"_id": 0})
    return enrich(car, await sellers_map(), await get_settings())


class ImageBlock(BaseModel):
    blocked: bool


@api_router.patch("/admin/cars/{ad_id}/images/{idx}")
async def toggle_image(ad_id: str, idx: int, payload: ImageBlock):
    car = await db.cars.find_one({"ad_id": ad_id})
    if not car:
        raise HTTPException(404, "Fahrzeug nicht gefunden")
    media = car.get("media") or []
    if idx < 0 or idx >= len(media):
        raise HTTPException(404, "Bild nicht gefunden")
    m = media[idx]
    if payload.blocked:
        m["blocked"] = True
        m["auto"] = False
    else:
        m["blocked"] = False
        m["auto"] = False
        if not m.get("path") and m.get("source"):
            loop = asyncio.get_event_loop()
            seller = (await sellers_map()).get(car.get("seller_id")) or {}
            res = await loop.run_in_executor(_img_executor, imgproc.process_from_url, m["source"], ad_id, idx,
                                             False, seller.get("replace_plate", False), seller.get("remove_bg_text", False),
                                             seller.get("studio_bg", False))
            if res and not res.get("blocked"):
                m["path"] = res["path"]
                m["plates"] = res.get("plates_blurred", 0)
    images = [x["path"] for x in media if not x.get("blocked") and x.get("path")]
    await db.cars.update_one({"ad_id": ad_id}, {"$set": {
        "media": media, "images": images, "processed_image_url": images[0] if images else None}})
    car = await db.cars.find_one({"ad_id": ad_id}, {"_id": 0})
    e = enrich(car, await sellers_map(), await get_settings())
    e["media_public"] = [{"idx": i, "url": _media_v(x), "blocked": x.get("blocked", False),
                          "auto": x.get("auto", False), "reason": x.get("reason")} for i, x in enumerate(media)]
    return e


class RetouchIn(BaseModel):
    boxes: list[list[float]]


@api_router.post("/admin/cars/{ad_id}/images/{idx}/retouch")
async def retouch_car_image(ad_id: str, idx: int, payload: RetouchIn):
    car = await db.cars.find_one({"ad_id": ad_id})
    if not car:
        raise HTTPException(404, "Fahrzeug nicht gefunden")
    media = car.get("media") or []
    if idx < 0 or idx >= len(media):
        raise HTTPException(404, "Bild nicht gefunden")
    m = media[idx]
    if m.get("blocked") or not m.get("path"):
        raise HTTPException(400, "Bild ist gesperrt oder nicht bearbeitbar")
    boxes = [b for b in (payload.boxes or []) if len(b) == 4]
    if not boxes:
        raise HTTPException(400, "Keine Bereiche zum Entfernen angegeben")
    loop = asyncio.get_event_loop()
    res = await loop.run_in_executor(_img_executor, imgproc.retouch_image, ad_id, idx, boxes)
    if not res:
        raise HTTPException(500, "Retusche fehlgeschlagen")
    m["rev"] = int(m.get("rev", 0)) + 1
    await db.cars.update_one({"ad_id": ad_id}, {"$set": {"media": media}})
    car = await db.cars.find_one({"ad_id": ad_id}, {"_id": 0})
    e = enrich(car, await sellers_map(), await get_settings())
    e["media_public"] = [{"idx": i, "url": _media_v(x), "blocked": x.get("blocked", False),
                          "auto": x.get("auto", False), "reason": x.get("reason"),
                          "source": x.get("source")} for i, x in enumerate(car.get("media") or [])]
    return e


# ---------------- Settings / SMTP ----------------
class SettingsUpdate(BaseModel):
    markup_percent: float | None = None
    round_to: int | None = None


@api_router.get("/admin/settings")
async def read_settings():
    s = await get_settings()
    s.pop("_id", None)
    return s


@api_router.put("/admin/settings")
async def write_settings(payload: SettingsUpdate):
    upd = {k: v for k, v in payload.model_dump().items() if v is not None}
    if upd:
        await db.meta.update_one({"_id": "settings"}, {"$set": upd}, upsert=True)
    s = await get_settings()
    s.pop("_id", None)
    return s


class ScheduleIn(BaseModel):
    hours: list[int]
    minute: int | None = 0


@api_router.get("/admin/schedule")
async def read_schedule():
    s = await get_schedule()
    s.pop("_id", None)
    return s


@api_router.put("/admin/schedule")
async def write_schedule(payload: ScheduleIn):
    hours = sorted({int(h) for h in payload.hours if 0 <= int(h) <= 23})
    minute = max(0, min(59, int(payload.minute or 0)))
    if not hours:
        raise HTTPException(400, "Mindestens eine Uhrzeit angeben")
    await db.meta.update_one({"_id": "schedule"},
                             {"$set": {"_id": "schedule", "hours": hours, "minute": minute}}, upsert=True)
    apply_schedule(hours, minute)
    return {"hours": hours, "minute": minute}


class SmtpIn(BaseModel):
    host: str | None = None
    port: int | None = None
    username: str | None = None
    password: str | None = None
    from_email: str | None = None
    to_emails: str | None = None
    use_tls: bool | None = None
    enabled: bool | None = None


@api_router.get("/admin/smtp")
async def read_smtp():
    s = await db.meta.find_one({"_id": "smtp"}, {"_id": 0})
    if s:
        s["password"] = "••••••" if s.get("password") else ""
    return s or {"host": "", "port": 587, "username": "", "from_email": "", "to_emails": "", "use_tls": True, "enabled": False}


@api_router.put("/admin/smtp")
async def write_smtp(payload: SmtpIn):
    upd = {k: v for k, v in payload.model_dump().items() if v is not None}
    if upd.get("password") in ("", "••••••"):
        upd.pop("password", None)
    await db.meta.update_one({"_id": "smtp"}, {"$set": {"_id": "smtp", **upd}}, upsert=True)
    return {"status": "saved"}


@api_router.post("/admin/smtp/test")
async def test_smtp():
    smtp = await db.meta.find_one({"_id": "smtp"})
    if not smtp:
        raise HTTPException(400, "Keine SMTP-Konfiguration")
    loop = asyncio.get_event_loop()
    res = await loop.run_in_executor(_quick_executor, notifier.send_email, smtp,
                                     "MR Autohaus – SMTP Test",
                                     "<p>Dies ist eine Test-Benachrichtigung von MR Autohaus. SMTP funktioniert! ✅</p>")
    await db.notifications.insert_one({"time": datetime.now(timezone.utc).isoformat(), "seller": "TEST",
                                       "subject": "SMTP Test", "ok": res.get("ok"), "error": res.get("error")})
    return res


@api_router.get("/admin/notifications")
async def get_notifications(limit: int = 20):
    n = await db.notifications.find({}, {"_id": 0}).sort("time", -1).to_list(limit)
    return {"notifications": n}


# ---------------- Logs / status ----------------
@api_router.get("/admin/logs")
async def get_logs(limit: int = 30):
    logs = await db.sync_logs.find({}, {"_id": 0}).sort("started_at", -1).to_list(limit)
    return {"logs": logs}


@api_router.get("/admin/progress")
async def get_progress():
    p = await db.meta.find_one({"_id": "sync_progress"}, {"_id": 0})
    running = _sync_lock.locked()
    if not p:
        return {"running": running}
    p["running"] = running
    return p


@api_router.get("/sync/status")
async def sync_status():
    s = await db.meta.find_one({"_id": "last_sync"}, {"_id": 0, "events": 0})
    total = await db.cars.count_documents({"active": True})
    visible = await db.cars.count_documents({"active": True, "hidden": {"$ne": True}})
    sellers = await db.sellers.count_documents({})
    return {"last_sync": s or {}, "active_cars": total, "visible_cars": visible,
            "sellers": sellers, "running": _sync_lock.locked()}


@api_router.post("/sync")
async def trigger_sync(background_tasks: BackgroundTasks):
    if _sync_lock.locked():
        return {"status": "already_running"}
    background_tasks.add_task(run_all_sellers, "manual")
    return {"status": "started"}


@api_router.post("/admin/reprocess")
async def reprocess_all(background_tasks: BackgroundTasks):
    if _sync_lock.locked():
        return {"status": "already_running"}
    background_tasks.add_task(run_reprocess, "reprocess")
    return {"status": "started"}


@api_router.post("/admin/sellers/{seller_id}/reprocess")
async def reprocess_seller(seller_id: str, background_tasks: BackgroundTasks):
    """KI-Neubearbeitung ALLER Fahrzeuge EINES Verkäufers (ohne Apify)."""
    if _sync_lock.locked():
        return {"status": "already_running"}
    if not await db.cars.count_documents({"seller_id": seller_id}):
        return {"status": "no_cars"}
    background_tasks.add_task(run_reprocess, "reprocess", {"seller_id": seller_id})
    return {"status": "started"}


@api_router.post("/admin/cars/{ad_id}/reprocess")
async def reprocess_car(ad_id: str, background_tasks: BackgroundTasks):
    """KI-Neubearbeitung EINES einzelnen Fahrzeugs (ohne Apify)."""
    if _sync_lock.locked():
        return {"status": "already_running"}
    if not await db.cars.count_documents({"ad_id": ad_id}):
        raise HTTPException(status_code=404, detail="Fahrzeug nicht gefunden")
    background_tasks.add_task(run_reprocess, "reprocess", {"ad_id": ad_id})
    return {"status": "started"}


@api_router.delete("/admin/cars/{ad_id}")
async def delete_car(ad_id: str):
    """Löscht EIN einzelnes Fahrzeug (inkl. Bilder)."""
    if not await db.cars.count_documents({"ad_id": ad_id}):
        raise HTTPException(status_code=404, detail="Fahrzeug nicht gefunden")
    imgproc.delete_car_images(ad_id)
    await db.cars.delete_one({"ad_id": ad_id})
    return {"status": "deleted", "ad_id": ad_id}


@api_router.post("/admin/sellers/{seller_id}/cars/delete")
async def delete_seller_cars(seller_id: str):
    """Löscht ALLE Fahrzeuge eines Verkäufers (Verkäufer selbst bleibt bestehen)."""
    n = await db.cars.count_documents({"seller_id": seller_id})
    async for c in db.cars.find({"seller_id": seller_id}):
        imgproc.delete_car_images(c["ad_id"])
    await db.cars.delete_many({"seller_id": seller_id})
    return {"status": "deleted", "deleted": n}


@api_router.post("/admin/stop")
async def stop_run():
    """Bricht einen laufenden Import / eine laufende KI-Neubearbeitung manuell ab."""
    if not _sync_lock.locked():
        return {"status": "idle"}
    _cancel.set()
    return {"status": "stopping"}


# ---------------- Apify-Konten (mehrere Keys mit Reihenfolge) ----------------
class ApifyKeyIn(BaseModel):
    label: str = ""
    token: str


@api_router.get("/admin/apify-keys")
async def list_apify_keys():
    keys = await db.apify_keys.find({}).sort("order", 1).to_list(50)
    out = []
    for k in keys:
        t = k.get("token", "")
        out.append({"id": k["id"], "label": k.get("label", ""), "order": k.get("order", 0),
                    "token_masked": (t[:11] + "…" + t[-4:]) if len(t) > 16 else "****"})
    return {"keys": out, "env_fallback": bool(os.environ.get("APIFY_TOKEN"))}


@api_router.post("/admin/apify-keys")
async def add_apify_key(k: ApifyKeyIn):
    tok = (k.token or "").strip()
    if not tok:
        raise HTTPException(status_code=400, detail="Token fehlt")
    if await db.apify_keys.find_one({"token": tok}):
        return {"status": "exists"}
    n = await db.apify_keys.count_documents({})
    doc = {"id": str(uuid.uuid4())[:8], "label": (k.label or "").strip() or f"Konto {n + 1}",
           "token": tok, "order": n, "added_at": datetime.now(timezone.utc).isoformat()}
    await db.apify_keys.insert_one(doc)
    return {"status": "added", "id": doc["id"]}


@api_router.delete("/admin/apify-keys/{key_id}")
async def delete_apify_key(key_id: str):
    await db.apify_keys.delete_one({"id": key_id})
    # Reihenfolge neu vergeben
    for i, k in enumerate(await db.apify_keys.find({}).sort("order", 1).to_list(50)):
        await db.apify_keys.update_one({"id": k["id"]}, {"$set": {"order": i}})
    return {"status": "deleted"}


@api_router.post("/admin/apify-keys/{key_id}/move")
async def move_apify_key(key_id: str, dir: str = "up"):
    keys = await db.apify_keys.find({}).sort("order", 1).to_list(50)
    idx = next((i for i, k in enumerate(keys) if k["id"] == key_id), None)
    if idx is None:
        raise HTTPException(status_code=404, detail="Konto nicht gefunden")
    j = idx - 1 if dir == "up" else idx + 1
    if 0 <= j < len(keys):
        keys[idx], keys[j] = keys[j], keys[idx]
        for i, k in enumerate(keys):
            await db.apify_keys.update_one({"id": k["id"]}, {"$set": {"order": i}})
    return {"status": "moved"}


@api_router.post("/admin/apify-keys/{key_id}/test")
async def test_apify_key(key_id: str):
    k = await db.apify_keys.find_one({"id": key_id})
    if not k:
        raise HTTPException(status_code=404, detail="Konto nicht gefunden")
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(_quick_executor, scraper_mod.check_token, k["token"])


@api_router.post("/admin/reset")
async def reset_all():
    async for c in db.cars.find({}):
        imgproc.delete_car_images(c["ad_id"])
    await db.cars.delete_many({})
    return {"status": "reset"}


app.include_router(api_router)
app.mount("/api/media", StaticFiles(directory=str(MEDIA_ROOT)), name="media")


# ---- Schutz: alle /api/admin/* Endpunkte brauchen ein gültiges Admin-Token ----
# Ausgenommen: Login, Me-Check und CORS-Preflight (OPTIONS).
_ADMIN_OPEN = ("/api/admin/login", "/api/admin/me")


@app.middleware("http")
async def admin_guard(request: Request, call_next):
    path = request.url.path
    protected = path.startswith("/api/admin") or path.startswith("/api/sync")
    if protected and not path.startswith(_ADMIN_OPEN) and request.method != "OPTIONS":
        auth = request.headers.get("Authorization", "")
        token = auth[7:] if auth.startswith("Bearer ") else ""
        if not _valid_admin_token(token):
            return JSONResponse(status_code=401, content={"detail": "Nicht angemeldet"})
    return await call_next(request)


# CORS: bei Wildcard "*" KEINE credentials (Browser-/Sicherheitsvorgabe). Für Cookie-Auth
# eine explizite Origin-Liste via CORS_ORIGINS setzen.
_cors_origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(CORSMiddleware, allow_credentials=("*" not in _cors_origins),
                   allow_origins=_cors_origins,
                   allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def _security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
    return resp

scheduler = AsyncIOScheduler(timezone="Europe/Berlin")


@app.on_event("startup")
async def startup():
    await db.cars.create_index("ad_id", unique=True)
    await db.cars.create_index("seller_id")
    # Alten/abgebrochenen Import-Status zurücksetzen
    await db.meta.update_one({"_id": "sync_progress"}, {"$set": {"running": False, "phase": "Bereit"}}, upsert=True)
    # Vorhandenes .env-Token einmalig als erstes verwaltbares Apify-Konto übernehmen
    if await db.apify_keys.count_documents({}) == 0 and os.environ.get("APIFY_TOKEN"):
        await db.apify_keys.insert_one({
            "id": str(uuid.uuid4())[:8], "label": "Konto 1", "token": os.environ["APIFY_TOKEN"].strip(),
            "order": 0, "added_at": datetime.now(timezone.utc).isoformat()})
        logger.info("Apify-Token aus .env als Konto 1 übernommen")
    if await db.sellers.count_documents({}) == 0:
        await db.sellers.insert_one({
            "id": str(uuid.uuid4())[:8], "name": DEFAULT_SELLER["name"],
            "input_url": DEFAULT_SELLER["input_url"], "sid": DEFAULT_SELLER["sid"],
            "search_url": sid_resolver.build_search_url(DEFAULT_SELLER["sid"]),
            "platform": "mobile_de",
            "markup_percent": 0.0, "round_to": 100, "active": True,
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        logger.info("Standard-Verkäufer angelegt")
    # Migration: Bestands-Verkäufer ohne 'platform' auf mobile_de setzen (idempotent)
    _mig = await db.sellers.update_many({"platform": {"$exists": False}}, {"$set": {"platform": "mobile_de"}})
    if _mig.modified_count:
        logger.info("Migration: %d Verkäufer auf platform=mobile_de gesetzt", _mig.modified_count)
    sched = await get_schedule()
    scheduler.start()
    apply_schedule(sched.get("hours", DEFAULT_SCHEDULE["hours"]), sched.get("minute", 0))
    logger.info("Scheduler gestartet")
    # EAST- + LaMa-Modell im Hintergrund vorwärmen (lädt sie herunter, falls sie fehlen — z. B. in Produktion)
    threading.Thread(target=ai_clean.ensure_east_model, daemon=True).start()
    threading.Thread(target=ai_clean.ensure_lama_model, daemon=True).start()
    # ISNet-Freistellung + MobileNetV2-Klassifikator (Studio-Modus) vorwärmen
    import car_segment
    threading.Thread(target=car_segment.ensure_model, daemon=True).start()
    threading.Thread(target=car_segment.ensure_mnet_model, daemon=True).start()
    # OCR-Recognition (Fremdmarken-Check) vorwärmen
    def _warm_rec():
        try:
            import ppocr_rec, numpy as _np
            ppocr_rec.recognize([_np.zeros((32, 96, 3), dtype=_np.uint8)])
        except Exception:
            pass
    threading.Thread(target=_warm_rec, daemon=True).start()


@app.on_event("shutdown")
async def shutdown():
    scheduler.shutdown(wait=False)
    client.close()
