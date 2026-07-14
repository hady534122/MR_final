from fastapi import FastAPI, APIRouter, HTTPException, BackgroundTasks
from fastapi.staticfiles import StaticFiles
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel
import os
import asyncio
import logging
import uuid
from pathlib import Path
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

import apify_scraper as scraper_mod
import image_processor as imgproc

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

client = AsyncIOMotorClient(os.environ["MONGO_URL"])
db = client[os.environ["DB_NAME"]]

MEDIA_ROOT = ROOT_DIR / "media"
MEDIA_ROOT.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="MR Autohaus Germany")
api_router = APIRouter(prefix="/api")

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger("mrautohaus")

_executor = ThreadPoolExecutor(max_workers=1)
_sync_lock = asyncio.Lock()
MAX_IMAGES = int(os.environ.get("MAX_IMAGES_PER_CAR", "15"))


def _media(path):
    return f"/api/media/{path}" if path else None


async def get_settings():
    s = await db.meta.find_one({"_id": "settings"})
    if not s:
        s = {"_id": "settings", "markup_percent": 0.0, "round_to": 100}
        await db.meta.insert_one(s)
    return s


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
    if v is None:
        return None
    return f"{v:,.0f} €".replace(",", ".")


async def enrich(car, settings):
    override = car.get("price_override")
    disp = compute_display_price(car.get("price"), settings.get("markup_percent"), settings.get("round_to"), override)
    car["display_price"] = disp
    car["display_price_raw"] = fmt_price(disp)
    car["image"] = _media(car.get("processed_image_url"))
    car["gallery"] = [_media(i) for i in car.get("images", [])]
    return car


async def _progress(update: dict):
    update["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.meta.update_one({"_id": "sync_progress"}, {"$set": {"_id": "sync_progress", **update}}, upsert=True)


async def run_sync(trigger="manual"):
    if _sync_lock.locked():
        return {"status": "already_running"}
    async with _sync_lock:
        run_id = str(uuid.uuid4())[:8]
        started = datetime.now(timezone.utc)
        events = []

        def ev(kind, msg, **extra):
            e = {"time": datetime.now(timezone.utc).isoformat(), "kind": kind, "message": msg, **extra}
            events.append(e)
            logger.info("[%s] %s", kind, msg)
            return e

        ev("info", f"Import gestartet (Auslöser: {trigger})")
        await _progress({"running": True, "phase": "Seite wird geladen…", "current": 0, "total": 0,
                         "run_id": run_id, "trigger": trigger, "events": events, "started_at": started.isoformat()})

        result = {"status": "running"}
        try:
            loop = asyncio.get_event_loop()
            cars, dealer = await loop.run_in_executor(_executor, scraper_mod.scrape)
            ev("info", f"{len(cars)} Fahrzeuge auf mobile.de gefunden")
            settings = await get_settings()
            current_ids = set()
            added = updated = removed = plates_total = 0

            for i, car in enumerate(cars, 1):
                ad_id = car["ad_id"]
                current_ids.add(ad_id)
                await _progress({"running": True, "phase": f"Verarbeite: {car['title'][:40]}",
                                 "current": i, "total": len(cars), "run_id": run_id,
                                 "trigger": trigger, "events": events, "started_at": started.isoformat()})
                existing = await db.cars.find_one({"ad_id": ad_id})

                src_images = (car.get("source_images") or [])[:MAX_IMAGES]
                if not src_images and car.get("source_image_url"):
                    src_images = [car["source_image_url"]]

                prev_src = existing.get("source_images", []) if existing else []
                need_img = (not existing) or prev_src != src_images or not existing.get("images")

                if need_img and src_images:
                    imgproc.delete_car_images(ad_id)
                    images = []
                    car_plates = 0
                    for idx, url in enumerate(src_images):
                        await _progress({"running": True,
                                         "phase": f"Bild {idx + 1}/{len(src_images)}: {car['title'][:32]}",
                                         "current": i, "total": len(cars), "run_id": run_id,
                                         "trigger": trigger, "events": events, "started_at": started.isoformat()})
                        meta = await loop.run_in_executor(_executor, imgproc.process_from_url, url, ad_id, idx)
                        if meta:
                            images.append(meta["path"])
                            car_plates += meta.get("plates_blurred", 0)
                    processed = images[0] if images else None
                    plates_total += car_plates
                    if car_plates:
                        ev("plate", f"{car_plates} Kennzeichen verpixelt bei {car['title'][:32]}", ad_id=ad_id)
                    ev("info", f"{len(images)} Bilder bereinigt: {car['title'][:32]}", ad_id=ad_id)
                else:
                    processed = existing.get("processed_image_url")
                    images = existing.get("images", [])

                doc = {**car, "processed_image_url": processed, "images": images, "active": True,
                       "last_seen": started.isoformat(), "updated_at": started.isoformat()}
                if existing:
                    doc["first_seen"] = existing.get("first_seen", started.isoformat())
                    doc["hidden"] = existing.get("hidden", False)
                    doc["price_override"] = existing.get("price_override")
                    await db.cars.update_one({"ad_id": ad_id}, {"$set": doc})
                    updated += 1
                else:
                    doc["first_seen"] = started.isoformat()
                    doc["hidden"] = False
                    doc["price_override"] = None
                    await db.cars.insert_one(doc)
                    added += 1
                    ev("added", f"NEU hinzugefügt: {car['title'][:45]} — {car.get('price_raw')}", ad_id=ad_id)

            async for old in db.cars.find({"ad_id": {"$nin": list(current_ids)}}):
                imgproc.delete_car_images(old["ad_id"])
                await db.cars.delete_one({"ad_id": old["ad_id"]})
                removed += 1
                ev("removed", f"Entfernt (verkauft/weg): {old.get('title','?')[:45]}", ad_id=old["ad_id"])

            if dealer:
                await db.meta.update_one({"_id": "dealer"}, {"$set": {"_id": "dealer", **dealer}}, upsert=True)

            ev("success", f"Fertig: {added} neu, {updated} aktualisiert, {removed} entfernt, {plates_total} Kennzeichen verpixelt")
            result = {"status": "success", "total": len(cars), "added": added, "updated": updated,
                      "removed": removed, "plates_blurred": plates_total}
        except Exception as e:
            logger.exception("Sync-Fehler")
            ev("error", f"Fehler: {e}")
            result = {"status": "error", "error": str(e)}

        finished = datetime.now(timezone.utc)
        log_doc = {"run_id": run_id, "trigger": trigger, "started_at": started.isoformat(),
                   "finished_at": finished.isoformat(),
                   "duration_sec": round((finished - started).total_seconds(), 1),
                   "events": events, **result}
        await db.sync_logs.insert_one(dict(log_doc))
        await db.meta.replace_one({"_id": "last_sync"}, {"_id": "last_sync", **{k: v for k, v in log_doc.items() if k != "_id"}}, upsert=True)
        await _progress({"running": False, "phase": "Abgeschlossen", "current": result.get("total", 0),
                         "total": result.get("total", 0), "run_id": run_id, "trigger": trigger,
                         "events": events, "started_at": started.isoformat(), "result": result})
        return result


# ---------- Public ----------
@api_router.get("/")
async def root():
    return {"message": "MR Autohaus Germany API"}


@api_router.get("/cars")
async def get_cars(fuel: str | None = None, sort: str = "newest", include_hidden: bool = False):
    query = {"active": True}
    if not include_hidden:
        query["hidden"] = {"$ne": True}
    if fuel:
        query["fuel"] = fuel
    settings = await get_settings()
    cars = await db.cars.find(query, {"_id": 0}).to_list(5000)
    cars = [await enrich(c, settings) for c in cars]
    if sort in ("price_asc", "price_desc"):
        cars.sort(key=lambda x: x.get("display_price") or 0, reverse=(sort == "price_desc"))
    elif sort == "km_asc":
        cars.sort(key=lambda x: int(x.get("mileage_km") or 0))
    else:
        cars.sort(key=lambda x: x.get("first_seen") or "", reverse=True)
    return {"count": len(cars), "cars": cars}


@api_router.get("/cars/{ad_id}")
async def get_car(ad_id: str):
    car = await db.cars.find_one({"ad_id": ad_id}, {"_id": 0})
    if not car:
        raise HTTPException(404, "Fahrzeug nicht gefunden")
    return await enrich(car, await get_settings())


@api_router.get("/dealer")
async def get_dealer():
    d = await db.meta.find_one({"_id": "dealer"}, {"_id": 0})
    return d or {}


# ---------- Admin ----------
class CarUpdate(BaseModel):
    price_override: int | None = None
    hidden: bool | None = None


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
    return await enrich(car, await get_settings())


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


@api_router.get("/admin/cars")
async def admin_cars():
    settings = await get_settings()
    cars = await db.cars.find({}, {"_id": 0}).to_list(5000)
    cars = [await enrich(c, settings) for c in cars]
    cars.sort(key=lambda x: x.get("first_seen") or "", reverse=True)
    return {"count": len(cars), "cars": cars}


@api_router.get("/admin/logs")
async def get_logs(limit: int = 30):
    logs = await db.sync_logs.find({}, {"_id": 0}).sort("started_at", -1).to_list(limit)
    return {"logs": logs}


@api_router.get("/admin/progress")
async def get_progress():
    p = await db.meta.find_one({"_id": "sync_progress"}, {"_id": 0})
    return p or {"running": False}


@api_router.get("/sync/status")
async def sync_status():
    s = await db.meta.find_one({"_id": "last_sync"}, {"_id": 0, "events": 0})
    total = await db.cars.count_documents({"active": True})
    visible = await db.cars.count_documents({"active": True, "hidden": {"$ne": True}})
    return {"last_sync": s or {}, "active_cars": total, "visible_cars": visible, "running": _sync_lock.locked()}


@api_router.post("/sync")
async def trigger_sync(background_tasks: BackgroundTasks):
    if _sync_lock.locked():
        return {"status": "already_running"}
    background_tasks.add_task(run_sync, "manual")
    return {"status": "started"}


app.include_router(api_router)
app.mount("/api/media", StaticFiles(directory=str(MEDIA_ROOT)), name="media")

app.add_middleware(CORSMiddleware, allow_credentials=True,
                   allow_origins=os.environ.get("CORS_ORIGINS", "*").split(","),
                   allow_methods=["*"], allow_headers=["*"])

scheduler = AsyncIOScheduler(timezone="Europe/Berlin")


@app.on_event("startup")
async def startup():
    await db.cars.create_index("ad_id", unique=True)
    for hour in (10, 15, 21):
        scheduler.add_job(run_sync, CronTrigger(hour=hour, minute=0, timezone="Europe/Berlin"),
                          args=["scheduled"], id=f"sync_{hour}", replace_existing=True)
    scheduler.start()
    logger.info("Scheduler gestartet (10:00, 15:00, 21:00 Europe/Berlin)")
    if await db.cars.count_documents({}) == 0:
        asyncio.create_task(run_sync("startup"))


@app.on_event("shutdown")
async def shutdown():
    scheduler.shutdown(wait=False)
    client.close()
