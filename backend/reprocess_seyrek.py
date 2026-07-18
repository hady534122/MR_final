"""Eigenständiger Neu-Verarbeitungslauf für Seyrek-Autos. Überlebt Backend-Reloads
(läuft als separater Prozess). Aufruf: python reprocess_seyrek.py"""
import os, sys, time
os.environ.setdefault("EAST_MODEL_PATH", "/app/backend/assets/east.pb")
sys.path.insert(0, "/app/backend")
from concurrent.futures import ThreadPoolExecutor
from pymongo import MongoClient
import image_processor as imgproc

PIPELINE_VERSION = 9
MAX_IMAGES = 30
SEYREK_ID = "6613596d"

def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)

def main():
    c = MongoClient(os.environ["MONGO_URL"])
    db = c[os.environ["DB_NAME"]]
    sel = db.sellers.find_one({"id": SEYREK_ID}) or {}
    rp = sel.get("replace_plate", True)
    rbt = sel.get("remove_bg_text", True)
    cars = list(db.cars.find({"seller_id": SEYREK_ID}))
    total = len(cars)
    log(f"START reprocess seyrek: {total} cars (replace_plate={rp}, remove_bg_text={rbt})")
    ex = ThreadPoolExecutor(max_workers=2)
    for n, car in enumerate(cars, 1):
        ad_id = car["ad_id"]
        srcs = (car.get("source_images") or [])[:MAX_IMAGES]
        if not srcs:
            srcs = [m.get("source") for m in (car.get("media") or []) if m.get("source")]
        imgproc.delete_car_images(ad_id)
        results = list(ex.map(lambda t: imgproc.process_from_url(t[1], ad_id, t[0], True, rp, rbt),
                              list(enumerate(srcs))))
        media = []
        for url, m in zip(srcs, results):
            if m is None:
                continue
            if m.get("blocked"):
                media.append({"source": url, "path": None, "blocked": True, "auto": True,
                              "reason": m.get("reason"), "plates": 0})
            else:
                media.append({"source": url, "path": m["path"], "blocked": False, "auto": False,
                              "plates": m.get("plates_blurred", 0), "text_removed": m.get("text_removed", 0)})
        images = [m["path"] for m in media if not m.get("blocked") and m.get("path")]
        db.cars.update_one({"ad_id": ad_id}, {"$set": {
            "media": media, "images": images, "pipeline_version": PIPELINE_VERSION,
            "processed_image_url": images[0] if images else None}})
        log(f"{n}/{total} {ad_id} imgs={len(images)} blocked={sum(1 for m in media if m.get('blocked'))} :: {car.get('title','')[:34]}")
    ex.shutdown()
    log("DONE reprocess seyrek")

if __name__ == "__main__":
    main()
