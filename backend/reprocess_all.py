"""Alle Bilder aller Fahrzeuge mit aktueller Pipeline neu verarbeiten (ohne Apify-Kosten)."""
import os
os.environ.setdefault("MAX_IMAGES_PER_CAR", "10")
from pymongo import MongoClient
import image_processor as ip

MAX = int(os.environ.get("MAX_IMAGES_PER_CAR", "10"))
db = MongoClient("mongodb://localhost:27017")["test_database"]

total_cars = db.cars.count_documents({})
done = 0
for c in db.cars.find({}):
    ad = c["ad_id"]
    src = (c.get("source_images") or [])[:MAX]
    if not src and c.get("source_image_url"):
        src = [c["source_image_url"]]
    ip.delete_car_images(ad)
    images = []
    for idx, url in enumerate(src):
        m = ip.process_from_url(url, ad, idx)
        if m:
            images.append(m["path"])
    db.cars.update_one({"ad_id": ad}, {"$set": {
        "images": images,
        "processed_image_url": images[0] if images else None,
    }})
    done += 1
    print(f"{done}/{total_cars} {ad} -> {len(images)} Bilder", flush=True)
print("FERTIG", flush=True)
