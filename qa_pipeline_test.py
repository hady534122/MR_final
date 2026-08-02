#!/usr/bin/env python3
"""QA: verarbeitet repraesentative Quellbilder durch die echte Pipeline in einen
separaten Ordner (Live-Katalog bleibt unberuehrt). Vorher/Nachher + Metadaten."""
import os, sys, io, json, time, requests
from pathlib import Path

QA_DIR = Path("/app/qa_out")
(QA_DIR / "cars").mkdir(parents=True, exist_ok=True)
os.environ["MEDIA_DIR"] = str(QA_DIR / "cars")

sys.path.insert(0, "/app/backend")
from dotenv import load_dotenv
load_dotenv("/app/backend/.env")
from pymongo import MongoClient
import image_processor as ip

db = MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]

sellers = {s["id"]: s for s in db.sellers.find()}

# Diverse Auswahl: 18 Bestwig-Autos quer durch den Bestand + 1 Karimpour
bestwig = list(db.cars.find({"seller_id": "bde15063"}))
karimpour = list(db.cars.find({"seller_id": "6cf4c819"}))
step = max(1, len(bestwig) // 18)
picked = bestwig[::step][:18] + karimpour

print(f"Bestwig gesamt={len(bestwig)}, ausgewaehlt={len(picked)-len(karimpour)}, +Karimpour={len(karimpour)}")

results = []
n = 0
for car in picked:
    ad = car["ad_id"]
    s = sellers.get(car["seller_id"], {})
    rp = s.get("replace_plate", False); rbt = s.get("remove_bg_text", False); stb = s.get("studio_bg", False)
    srcs = (car.get("source_images") or [])[:40]
    if not srcs:
        srcs = [m.get("source") for m in (car.get("media") or []) if m.get("source")]
    if not srcs:
        continue
    # Bild 0 (meist Front) + ein mittleres Bild (Heck/Innen) fuer Perspektivenvielfalt
    idxs = sorted(set([0, len(srcs)//2])) if len(srcs) > 2 else [0]
    for idx in idxs:
        url = srcs[idx]
        try:
            r = requests.get(url, timeout=30); r.raise_for_status(); raw = r.content
        except Exception as e:
            print(f"  [DL-FEHLER] {ad} idx{idx}: {e}"); continue
        # Original speichern
        (QA_DIR / f"{ad}_{idx}_ORIG.jpg").write_bytes(raw)
        t0 = time.time()
        try:
            out = ip.process_image(raw, f"{ad}_{idx}_OUT.jpg", scan=True,
                                   replace_plate=rp, remove_bg_text=rbt, studio_bg=stb)
        except Exception as e:
            print(f"  [PROC-FEHLER] {ad} idx{idx}: {e}"); continue
        dt = time.time() - t0
        n += 1
        rec = {"ad_id": ad, "seller": s.get("name"), "idx": idx, "sec": round(dt, 1),
               "blocked": out.get("blocked") if out else None,
               "reason": out.get("reason") if out else None,
               "plates_blurred": out.get("plates_blurred") if out else None,
               "plate_replaced": out.get("plate_replaced") if out else None,
               "text_removed": out.get("text_removed") if out else None,
               "title": (car.get("title") or "")[:40]}
        results.append(rec)
        print(f"  [{n}] {ad} idx{idx} {dt:5.1f}s blocked={rec['blocked']} "
              f"plate_repl={rec['plate_replaced']} text_rm={rec['text_removed']} plates={rec['plates_blurred']} | {rec['title']}")

(QA_DIR / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False))
print(f"\nFertig: {n} Bilder verarbeitet. Ergebnisse -> {QA_DIR}/results.json")
